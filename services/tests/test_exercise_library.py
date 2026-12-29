"""Exercise library: live curriculum labels, facets and pagination."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from infrastructure.persistence.models import Chapter, GeneratedResource, KnowledgePoint, Textbook

URL = "admin/content/exercises"


@pytest.mark.asyncio
async def test_library_facets_and_filters(api):
    client, db, actor, _, admin = api
    assert (await client.get(URL)).status_code == 403
    actor.role, actor.sub = "admin", admin
    book = Textbook(id=uuid4(), title="一年级语文", subject="chinese", grade_range="grade_1",
                    source_file_url="demo.pdf", parse_status="completed")
    db.add(book)
    await db.flush()
    chapter = Chapter(id=uuid4(), textbook_id=book.id, title="秋天", sort_order=1, content_text="demo")
    db.add(chapter)
    await db.flush()
    point = KnowledgePoint(id=uuid4(), chapter_id=chapter.id, title="生字", difficulty=2)
    db.add(point)
    await db.flush()

    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    batch = str(uuid4())
    for i, kind in enumerate(("choice", "true_false", "choice", "fill_blank")):
        db.add(GeneratedResource(
            knowledge_point_id=point.id, resource_type="exercise", title=f"Q{i}",
            created_at=start + timedelta(hours=i),
            content_json={"exercise_type": kind, "question": "100%" if i == 0 else f"Q{i}",
                          "answer": False, "difficulty": 3 if i != 3 else 4,
                          "batch_id": batch if i != 3 else str(uuid4())},
        ))
    await db.flush()

    async def get(**params):
        response = await client.get(URL, params={"textbook_id": str(book.id), **params})
        assert response.status_code == 200
        return response.json()["data"]

    page = await get(page_size=1, page=2, order="oldest", chapter_id=str(chapter.id),
                     knowledge_point_id=str(point.id), exercise_type="choice", difficulty=3,
                     query="生字", batch_id=batch)
    assert page["type_counts"] == {"choice": 2, "true_false": 1}
    assert page["total"] == 2
    row, = page["items"]
    assert (row["title"], row["book"], row["chapter"], row["knowledge_point"]) == (
        "Q2", book.title, chapter.title, point.title)
    assert row["grade_range"] == book.grade_range and row["subject"] == book.subject
    assert (await get(query="%"))["total"] == 1
    assert (await get(difficulty=4))["total"] == 1
    assert (await get(batch_id=batch))["total"] == 3
    assert (await get(chapter_id=str(uuid4())))["total"] == 0
    window = await get(since="2026-01-01T08:00:00+08:00", until="2026-01-01T02:00:00Z")
    assert [r["title"] for r in window["items"]] == ["Q1", "Q0"]
    assert window["items"][0]["content_json"]["answer"] is False
    book.deleted_at = start
    await db.flush()
    assert (await get())["type_counts"] == {}


@pytest.mark.asyncio
async def test_library_rejects_invalid_filters(api):
    client, _, actor, _, admin = api
    actor.role, actor.sub = "admin", admin
    for params in ({"difficulty": 6}, {"order": "bad"}, {"since": "2026-01-01T01:00:00"},
                   {"since": "2026-02-01T00:00:00Z", "until": "2026-01-01T00:00:00Z"}):
        assert (await client.get(URL, params=params)).status_code == 422
