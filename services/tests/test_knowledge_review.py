import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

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


@pytest.mark.asyncio
async def test_legacy_paused_cover_pages_resume_without_model_calls(api, monkeypatch):
    client, llm, url, ids = await setup(api, monkeypatch)
    db = api[1]
    pages = ["义 务 教 育 教 科 书\n一年级 上册", "义务教育教科书 一年级 上册 出版社 编著",
             "义务教育教科书 数学 出版社 责任编辑", "目 录\n数一数 1"]
    entries = {}
    for i, key in enumerate(ids):
        chapter = await db.get(Chapter, UUID(key))
        chapter.title = f"第 {i+1} 页"
        chapter.content_text = pages[i]
        entries[key] = {"state": "failed" if i < 3 else "pending"}
    book = await db.get(Textbook, chapter.textbook_id)
    review.save(book, {"state": "paused", "entries": entries, "errors": 3})
    await db.flush()
    assert not await review.process_one()
    await client.post(url + "?retry=true", json=ids)
    for _ in ids:
        assert await review.process_one()
    result = (await client.get(url)).json()["data"]
    assert result["state"] == "done"
    assert all(e["state"] == "skipped" for e in result["entries"].values())
    assert (await client.post(url + "?retry=true", json=ids)).json()["data"] == result
    llm.chat.assert_not_awaited()
    assert not review.non_teaching_page("第 1 页", "5以内的加法")
    assert not review.non_teaching_page("第一章", "目录\n教学内容")


@pytest.mark.asyncio
async def test_no_candidates_does_not_pause_or_run_second_pass(api, monkeypatch):
    client, llm, url, ids = await setup(api, monkeypatch)
    await client.post(url, json=ids)
    llm.chat.side_effect = [reply(), reply(), reply(), reply(DRAFT), reply(FINAL)]
    for _ in ids:
        assert await review.process_one()
    result = (await client.get(url)).json()["data"]
    assert result["state"] == "done"
    assert sorted(e["state"] for e in result["entries"].values()) == ["approved", "empty", "empty", "empty"]
    assert llm.chat.await_count == 5


@pytest.mark.asyncio
async def test_bad_responses_are_failures_with_bounded_diagnostics(api, monkeypatch):
    client, llm, url, ids = await setup(api, monkeypatch)
    trace = Mock()
    monkeypatch.setattr(review, "event", trace)
    await client.post(url, json=ids)
    llm.chat.side_effect = [SimpleNamespace(content="private malformed response"),
                            SimpleNamespace(content="{}"), reply(DRAFT), reply({"index": 0})]
    for _ in range(3):
        assert await review.process_one()
    result = (await client.get(url)).json()["data"]
    assert result["state"] == "paused"
    failed = [e for e in result["entries"].values() if e["state"] == "failed"]
    assert len(failed) == 3 and all("格式" in e["reason"] for e in failed)
    logs = [call.kwargs for call in trace.call_args_list if call.args[0] == "knowledge_review_failed"]
    assert [(x["stage"], x["responseType"]) for x in logs] == [
        ("extract", "invalid_json"), ("extract", "dict"), ("review", "list")]
    assert "private" not in str(logs) and "认识山水" not in str(logs)


@pytest.mark.asyncio
async def test_scanned_pdf_review_saves_page_and_reuses_first_pass_images(api, monkeypatch):
    client, llm, url, ids = await setup(api, monkeypatch)
    db = api[1]
    chapter = await db.get(Chapter, UUID(ids[0]))
    chapter.content_text = ""
    book = await db.get(Textbook, chapter.textbook_id)
    book.source_file_url = f"textbooks/{book.id}/source.pdf"
    await db.flush()
    monkeypatch.setattr(review, "resolve", AsyncMock(return_value=SimpleNamespace(
        config_revision="v1", capabilities=["vision"])))

    async def read(ref, pages=None):
        return range(1, 8) if pages is None else {n: ("", bytes([n])) for n in pages}

    monkeypatch.setattr(review.vision, "read", read)
    llm.chat.side_effect = [reply(), reply(dict(DRAFT, page=7)), reply(dict(
        FINAL, page=7, evidence_type="visual", evidence="右侧插图中有山和水"))]
    await client.post(url, json=ids[:1])
    assert await review.process_one()
    points = (await client.get(f"admin/content/chapters/{ids[0]}/knowledge-points")).json()["data"]
    assert len(points) == 1 and points[0]["tags"]["source_page"] == 7
    assert points[0]["tags"]["evidence_type"] == "visual"
    assert llm.chat.await_args_list[1].kwargs["images"] == llm.chat.await_args_list[2].kwargs["images"]
    assert (await client.post(url + "?retry=true", json=ids[:1])).json()["data"]["state"] == "done"
    assert not await review.process_one()


@pytest.mark.asyncio
async def test_pause_during_extract_resume_cancel_and_stale_actions(api, monkeypatch):
    client, llm, url, ids = await setup(api, monkeypatch)
    job = (await client.post(url, json=ids[:3])).json()["data"]
    original = {"job_id": job["job_id"]}
    llm.chat.side_effect = [reply(DRAFT), reply(FINAL)]
    assert await review.process_one()

    async def pause(**kwargs):
        paused = (await client.post(url + "/pause", json=original)).json()["data"]
        assert paused["pause_reason"] == "manual"
        return reply(DRAFT)

    llm.chat.side_effect = pause
    assert await review.process_one()
    assert not await review.process_one()
    assert llm.chat.await_count == 3
    paused = (await client.get(url)).json()["data"]
    assert paused["state"] == "paused"
    assert sorted(e["state"] for e in paused["entries"].values()) == ["approved", "idle", "pending", "pending"]
    resumed = (await client.post(url + "/resume", json=original)).json()["data"]
    assert resumed["state"] == "queued"
    assert (await client.post(url + "/cancel", json=original)).status_code == 409
    async with review.async_session_factory.begin() as db:
        book, chapter, attempt, _, _ = await review._claim(db)
    cancelled = (await client.post(url + "/cancel", json={"job_id": resumed["job_id"]})).json()["data"]
    assert cancelled["state"] == "cancelled"
    assert sorted(e["state"] for e in cancelled["entries"].values()) == ["approved", "idle", "idle", "idle"]
    async with review.async_session_factory.begin() as db:
        assert await review._finish(db, book, chapter, attempt, "approved", [review.PointDraft(**DRAFT)]) == "superseded"
    assert not await review.process_one()
    assert (await client.get(f"admin/content/chapters/{chapter}/knowledge-points")).json()["data"] == []


@pytest.mark.asyncio
async def test_resume_after_three_failures(api, monkeypatch):
    client, llm, url, ids = await setup(api, monkeypatch)
    await client.post(url, json=ids)
    llm.chat.side_effect = TimeoutError()
    for _ in range(3):
        assert await review.process_one()
    job = (await client.get(url)).json()["data"]
    assert job["pause_reason"] == "errors"
    await client.post(POINTS, json={**DRAFT, "chapter_id": ids[0]})
    resumed = (await client.post(url + "/resume", json={"job_id": job["job_id"]})).json()["data"]
    assert sorted(e["state"] for e in resumed["entries"].values()) == ["existing", "pending", "pending", "pending"]
    llm.chat.side_effect = [reply()] * 3
    for _ in range(3):
        assert await review.process_one()
    assert (await client.get(url)).json()["data"]["state"] == "done"


@pytest.mark.asyncio
async def test_controls_do_not_requeue_or_clear_unselected_failures(api, monkeypatch):
    client, llm, url, ids = await setup(api, monkeypatch)
    llm.chat.side_effect = TimeoutError()
    await client.post(url, json=ids[:1])
    assert await review.process_one()
    await client.post(url, json=ids[1:])
    job = (await client.get(url)).json()["data"]
    paused = (await client.post(url + "/pause", json={"job_id": job["job_id"]})).json()["data"]
    assert (await client.post(url + "?retry=true", json=ids)).json()["data"] == paused
    resumed = (await client.post(url + "/resume", json={"job_id": job["job_id"]})).json()["data"]
    assert resumed["entries"][ids[0]]["state"] == "failed"
    cancelled = (await client.post(url + "/cancel", json={"job_id": resumed["job_id"]})).json()["data"]
    assert cancelled["entries"][ids[0]]["state"] == "failed"
    assert not await review.process_one()
