import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pymupdf
import pytest

from application.services import knowledge_review as review, textbook_vision as vision
from application.services.exercise_service import ExerciseService
from infrastructure.external.textbook_parser import parse_document
from infrastructure.persistence.models import Chapter, Textbook

CONFIG = SimpleNamespace(capabilities=["vision"], config_revision="v1")
DRAFT = {"title": "数图形", "description": "数正方形", "difficulty": 1, "page": 1}
FINAL = dict(DRAFT, index=0, evidence_type="visual", evidence="左上方有一个蓝色正方形")


def result(*items):
    return SimpleNamespace(content=json.dumps(items), model_name="test")


@pytest.fixture
def pdf(tmp_path, monkeypatch):
    path = tmp_path / "demo.pdf"
    with pymupdf.open() as doc:
        for i in range(7):
            page = doc.new_page()
            page.draw_rect((10, 10, 60, 60), fill=(0, 0, 1))
            if i:
                page.insert_text((10, 100), f"example {i}")
        doc.save(path)
    monkeypatch.setattr(vision, "_original", lambda key: (tmp_path, path))
    return path


def reference(**fields):
    book = uuid4()
    return vision.Source(book, uuid4(), f"textbooks/{book}/source.pdf", "第 1 页", 0,
                         fields.get("text", ""), fields.get("span"), 7)


@pytest.mark.asyncio
async def test_legacy_pages_and_batch_review(pdf):
    ref = reference()
    assert list(await vision.read(ref)) == [1]
    with pytest.raises(vision.PageError):
        await vision.read(reference(text="mismatch"))
    with pytest.raises(vision.PageError):
        await vision.read(ref, [2])
    llm = AsyncMock()
    llm.chat.side_effect = [result(DRAFT), result(FINAL), result()]
    renew = AsyncMock()
    points, had_drafts = await review.chapter_points(
        llm, {"text": "", "chapter": "test"}, reference(span=[1, 7]), {}, review=True, renew=renew)
    assert renew.await_count == llm.chat.await_count == 3
    assert had_drafts and len(points) == 1 and points[0].tags["source_page"] == 1
    first, second, third = [call.kwargs for call in llm.chat.await_args_list]
    assert first["images"] == second["images"] and len(first["images"]) == 6
    assert json.loads(third["user_content"])["pages"] == [7]
    assert len(third["images"]) == 1
    assert all(image.startswith(b"\xff\xd8\xff") for image in first["images"])


@pytest.mark.asyncio
async def test_invalid_evidence_never_published(pdf):
    for invalid in (dict(FINAL, page=2), dict(FINAL, evidence_type="text")):
        llm = AsyncMock()
        llm.chat.side_effect = [result(DRAFT), result(invalid)]
        points, _ = await review.chapter_points(llm, {}, reference(span=[1, 2]), {}, review=True)
        assert points == []
    llm.chat.side_effect = [result(dict(DRAFT, page=9))]
    with pytest.raises(ValueError, match="page"):
        await review.chapter_points(llm, {}, reference(), {}, review=True)


@pytest.mark.asyncio
async def test_authorized_original_and_exercise_reference(api, pdf):
    client, db, actor, _, admin = api
    ref = reference()
    book = Textbook(id=ref.book_id, title="数学", grade_range="grade_1", subject="math",
                    source_file_url=ref.key, parse_status="completed", metadata_={"page_count": 7})
    chapter = Chapter(id=ref.chapter_id, title=ref.title, textbook=book, content_text="", sort_order=0)
    db.add_all([book, chapter])
    await db.flush()
    url = f"admin/content/chapters/{chapter.id}/pages/"
    assert (await client.get(url + "1")).status_code == 403
    actor.sub, actor.role = admin, "admin"
    assert (await client.get(url + "2")).status_code == 422
    response = await client.get(url + "1")
    assert response.headers["content-type"] == "image/jpeg"
    assert "no-store" in response.headers["cache-control"]
    row = SimpleNamespace(id=uuid4(), chapter_id=chapter.id, tags={"source_page": 1}, title="数图形",
                          chapter=chapter.title, book=book.title, subject=book.subject,
                          description="数一数", grade_range=book.grade_range)
    assert await vision.exercise_pages(db, None, [row]) == ({}, [])
    images, pages = await vision.exercise_pages(db, CONFIG, [row, row])
    assert images == {1: response.content} and pages == [1, 1]
    llm = AsyncMock()
    llm.chat.return_value = result(dict(slot=0, question="数一数", exercise_type="fill_blank",
                                        answer=1, explanation="一个"))
    output = await ExerciseService.generate_slots(llm, [row], None, 1, {}, images=images, pages=[1])
    assert llm.chat.await_args.kwargs["images"] == (response.content,)
    assert output[0].content_json["reference_page"] == 1
    row.tags = {"source_page": 3}
    with pytest.raises(vision.PageError):
        await vision.exercise_pages(db, CONFIG, [row])


def test_scanned_document_physical_page_spans():
    with pymupdf.open() as doc:
        doc.new_page().draw_circle((80, 80), 10)
        doc.new_page().draw_circle((80, 80), 30)
        _, sections = parse_document(doc.tobytes(), "pdf", allow_scans=True)
        assert [s.page_span for s in sections] == [(1, 1), (2, 2)]
