import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from application.services import knowledge_review as review
from infrastructure.persistence.models import Chapter, Textbook


async def setup(api, monkeypatch):
    client, db, actor, _, admin = api
    book = Textbook(id=uuid4(), title="测试教材", subject="chinese", grade_range="grade_1",
                    source_file_url="test.pdf", parse_status="completed")
    db.add(book)
    ids = [uuid4() for _ in range(4)]
    db.add_all([Chapter(id=key, title=f"第{i}课", textbook_id=book.id, content_text="认识山水和日月", sort_order=i)
                for i, key in enumerate(ids)])
    await db.flush()

    @asynccontextmanager
    async def begin():
        async with db.begin_nested():
            yield db

    monkeypatch.setattr(review, "async_session_factory", SimpleNamespace(begin=begin))
    monkeypatch.setattr(review, "resolve", AsyncMock(return_value=SimpleNamespace(config_revision="v1")))
    llm = AsyncMock()
    monkeypatch.setattr(review.LLMClient, "from_config", lambda config: llm)
    url = f"admin/content/textbooks/{book.id}/knowledge-review"
    assert (await client.post(url, json=list(map(str, ids)))).status_code == 403
    actor.sub, actor.role = admin, "admin"
    return client, llm, url, list(map(str, ids))


def reply(*items):
    return SimpleNamespace(content=json.dumps(items, ensure_ascii=False))


DRAFT = {"title": "识字", "description": "认字", "difficulty": 2}
FINAL = {**DRAFT, "title": "认识山水", "evidence": "山水", "index": 0}
POINTS = "admin/content/knowledge-points"


@pytest.mark.asyncio
async def test_idempotent_review_and_correction(api, monkeypatch):
    client, llm, url, ids = await setup(api, monkeypatch)
    manual, auto, unsupported, omitted = ids
    saved = (await client.post(POINTS, json={**DRAFT, "chapter_id": manual})).json()["data"]
    assert (await client.post(url, json=[str(uuid4())])).status_code == 400
    for _ in range(2):
        job = (await client.post(url, json=ids[:3])).json()["data"]
        assert job["state"] == "queued"
        assert job["entries"][manual]["state"] == "existing"
        assert job["entries"][omitted]["state"] == "idle"

    async def chat(user_content, **kwargs):
        data = json.loads(user_content)
        assert data["chapter"] in ("第1课", "第2课")
        if "candidates" not in data:
            return reply(DRAFT, DRAFT)
        if data["chapter"] == "第2课":
            return reply({**FINAL, "evidence": "不在原文"})
        return reply(FINAL, {**FINAL, "index": 1})

    llm.chat.side_effect = chat
    assert await review.process_one()
    assert await review.process_one()
    assert not await review.process_one()
    state = (await client.get(url)).json()["data"]
    assert state["entries"][auto] == {"state": "approved", "count": 1}
    assert state["entries"][unsupported]["state"] == "manual"
    assert state["state"] == "done"

    async def points(key):
        return (await client.get(f"admin/content/chapters/{key}/knowledge-points")).json()["data"]

    assert (await points(manual)) == [saved]
    assert not await points(unsupported)
    point, = await points(auto)
    assert point["title"] == FINAL["title"]
    corrected = (await client.patch(POINTS + "/" + point["id"], json=DRAFT)).json()["data"]
    assert corrected["id"] == point["id"] and corrected["title"] == DRAFT["title"]
    for retry in ("true", "false"):
        assert (await client.post(url + "?retry=" + retry, json=ids[:3])).status_code == 200
        assert not await review.process_one()
    assert (await points(auto)) == [corrected]
    assert llm.chat.await_count == 4


@pytest.mark.asyncio
async def test_manual_save_during_generation_wins(api, monkeypatch):
    client, llm, url, ids = await setup(api, monkeypatch)
    await client.post(url, json=ids[:1])
    async with review.async_session_factory.begin() as db:
        book, chapter, attempt, _, revision = await review._claim(db)
    llm.chat.side_effect = [reply(DRAFT), reply(FINAL)]
    outcome, points = await review._review(book, chapter, revision)
    await client.post(POINTS, json={**DRAFT, "chapter_id": ids[0]})
    async with review.async_session_factory.begin() as db:
        await review._finish(db, book, chapter, attempt, outcome, points)
    assert (await client.get(url)).json()["data"]["entries"][ids[0]]["state"] == "existing"
    rows = (await client.get(f"admin/content/chapters/{ids[0]}/knowledge-points")).json()["data"]
    assert [p["title"] for p in rows] == ["识字"]


@pytest.mark.asyncio
async def test_pause_and_retry_without_resending_processed_chapters(api, monkeypatch):
    client, llm, url, ids = await setup(api, monkeypatch)
    await client.post(url, json=ids)
    llm.chat.side_effect = TimeoutError()
    for _ in range(3):
        assert await review.process_one()
    assert not await review.process_one()
    assert (await client.get(url)).json()["data"]["state"] == "paused"
    await client.post(POINTS, json={**DRAFT, "chapter_id": ids[0]})
    llm.chat.side_effect = [reply(DRAFT), reply(FINAL)] * 3
    await client.post(url + "?retry=true", json=ids)
    for _ in range(3):
        assert await review.process_one()
    assert not await review.process_one()
    assert llm.chat.await_count == 9
    assert (await client.get(url)).json()["data"]["state"] == "done"


@pytest.mark.asyncio
async def test_restart_reclaims_with_new_attempt(api, monkeypatch):
    client, _, url, ids = await setup(api, monkeypatch)
    await client.post(url, json=ids[:2])
    async with review.async_session_factory.begin() as db:
        book, chapter, old, _, _ = await review._claim(db)
    async with review.async_session_factory.begin() as db:
        assert not await review._claim(db)
        row = await db.get(Textbook, book)
        row.updated_at = datetime.now(timezone.utc) - timedelta(minutes=6)
    async with review.async_session_factory.begin() as db:
        _, claimed, new, _, _ = await review._claim(db)
        assert claimed == chapter and new != old
    async with review.async_session_factory.begin() as db:
        result = await review._finish(db, book, chapter, old, "approved", [review.PointDraft(**DRAFT)])
        assert result == "superseded"
        assert await review._finish(db, book, chapter, new, "manual", []) == "manual"
    assert (await client.get(f"admin/content/chapters/{chapter}/knowledge-points")).json()["data"] == []
