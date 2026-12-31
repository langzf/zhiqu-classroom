import json
from collections import Counter
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select

from application.services import exercise_batch as batch
from infrastructure.persistence.models import Chapter, GeneratedResource, KnowledgePoint, Textbook
from interfaces.schemas.content import ExerciseBatchRequest
from shared.exceptions import ConflictError, ValidationError


def request(**kwargs):
    return ExerciseBatchRequest(**(dict(request_id=uuid4(), scope="book", unit="total",
                                         count=5, expected_total=5, difficulty=3, exercise_type="choice") | kwargs))


def test_assignment_and_limits():
    chapters = [uuid4() for _ in range(55)]
    rows = [SimpleNamespace(id=uuid4(), chapter_id=c) for i, c in enumerate(chapters)
            for _ in range(5 if i < 45 else 4)]
    lookup = {str(row.id): row.chapter_id for row in rows}
    assert len(lookup) == 265
    total = request()
    ids = batch.plan(rows, total)
    assert ids == batch.plan(rows, total)
    assert len(set(lookup[k] for k in ids)) == 5
    per = request(unit="chapter", count=2, expected_total=110)
    assert Counter(lookup[k] for k in batch.plan(rows, per)) == {k: 2 for k in chapters}
    per = request(unit="point", count=1, expected_total=265)
    assert set(batch.plan(rows, per)) == set(lookup)
    selected = request(scope="chapter", ids=[chapters[0], chapters[-1]], unit="point", count=2, expected_total=18)
    assert len(batch.plan(rows, selected)) == 18
    selected = request(scope="point", ids=[rows[0].id, rows[-1].id, rows[0].id], unit="point", count=3, expected_total=6)
    assert Counter(batch.plan(rows, selected)) == {str(rows[0].id): 3, str(rows[-1].id): 3}
    with pytest.raises(ValidationError):
        batch.plan(rows, request(scope="chapter", ids=[uuid4()]))
    with pytest.raises(ValidationError):
        batch.plan(rows, request(scope="point"))
    with pytest.raises(ConflictError):
        batch.plan(rows, request(unit="point", count=10))
    with pytest.raises(ConflictError):
        batch.plan(rows, request(expected_total=10))


@pytest.mark.asyncio
async def test_batch_attribution_failure_retry_and_replay(api, monkeypatch):
    client, db, actor, _, admin = api
    book = Textbook(id=uuid4(), title="数学", grade_range="grade_1", subject="math",
                    source_file_url="test.pdf", parse_status="completed")
    db.add(book)
    chapter = Chapter(id=uuid4(), title="基础", textbook_id=book.id)
    db.add(chapter)
    db.add_all([KnowledgePoint(chapter_id=chapter.id, title=f"知识点{i}") for i in range(107)])
    await db.flush()
    path = f"admin/content/textbooks/{book.id}/exercise-batch"
    root = f"admin/content/textbooks/{book.id}/exercise-topics"
    assert (await client.get(root)).status_code == 403
    actor.sub, actor.role = admin, "admin"
    topics = (await client.get(root)).json()["data"]
    assert len(topics) == 107
    assert (await client.get("admin/content/exercise-books")).json()["data"][0]["id"] == str(book.id)

    @asynccontextmanager
    async def begin():
        async with db.begin_nested():
            yield db

    monkeypatch.setattr(batch, "async_session_factory", SimpleNamespace(begin=begin))
    model = AsyncMock()
    monkeypatch.setattr(batch, "get_llm_client", lambda: model)

    async def generate(user_content, **kwargs):
        slots = json.loads(user_content)["slots"]
        items = [dict(slot=s["slot"], question=s["point"], options=["A", "B"], answer="A",
                      explanation="解析", knowledge_point_id=str(uuid4())) for s in reversed(slots)]
        if model.chat.await_count == 3:
            # The request shuffles points. Duplicate a question actually committed in batch one.
            first = json.loads(model.chat.await_args_list[0].kwargs["user_content"])
            items[0]["question"] = first["slots"][0]["point"]
        if model.chat.await_count == 2:
            items[0]["slot"] = 900
        return SimpleNamespace(content=json.dumps(items), model_name="demo")

    model.chat.side_effect = generate
    body = request(scope="point", ids=[t["id"] for t in topics[-7:]], count=1,
                   unit="point", expected_total=7).model_dump(mode="json")
    assert (await client.post(path, json={**body, "ids": [str(uuid4())]})).status_code == 422
    for _ in range(2):
        assert (await client.post(path, json=body)).json()["data"]["total"] == 7
    assert (await client.post(path, json=request().model_dump(mode="json"))).status_code == 409
    assert await batch.process_one()
    assert await batch.process_one()
    state = (await client.get(path)).json()["data"]
    assert state["state"] == "failed" and state["saved"] == 5
    assert not await batch.process_one()
    assert (await client.post(path + "/" + state["id"] + "/retry")).status_code == 200
    assert await batch.process_one()
    assert (await client.get(path)).json()["data"]["saved"] == 5
    assert (await client.post(path + "/" + state["id"] + "/retry")).status_code == 200
    assert await batch.process_one()
    assert not await batch.process_one()
    assert (await client.post(path, json=body)).json()["data"]["state"] == "done"
    assert not await batch.process_one()
    rows = (await db.scalars(select(GeneratedResource))).all()
    assert len(rows) == 7 and model.chat.await_count == 4
    assert {str(r.knowledge_point_id): r.title for r in rows} == {t["id"]: t["title"] for t in topics[-7:]}
    assert all(r.content_json["chapter"] == "基础" for r in rows)


@pytest.mark.asyncio
async def test_type_selection_and_retry(api, monkeypatch):
    client, db, actor, _, admin = api
    actor.sub, actor.role = admin, "admin"
    book = Textbook(id=uuid4(), title="语文", subject="chinese", grade_range="grade_1",
                    source_file_url="test.pdf", parse_status="completed")
    chapter = Chapter(title="识字", textbook=book)
    db.add(KnowledgePoint(chapter=chapter, title="字形", description="分辨近似字"))
    await db.flush()
    path = f"admin/content/textbooks/{book.id}/exercise-batch"

    @asynccontextmanager
    async def begin():
        async with db.begin_nested():
            yield db

    monkeypatch.setattr(batch, "async_session_factory", SimpleNamespace(begin=begin))
    llm = AsyncMock()
    monkeypatch.setattr(batch, "get_llm_client", lambda: llm)
    body = request(count=2, expected_total=2).model_dump(mode="json")
    assert (await client.post(path, json={**body, "exercise_types": ["choice"]})).status_code == 422
    del body["exercise_type"]
    for bad in [[], ["unknown"], ["choice", "choice"]]:
        assert (await client.post(path, json={**body, "exercise_types": bad})).status_code == 422

    def result(kind):
        items = [dict(slot=1, question="判断", exercise_type="true_false", answer=False, explanation="错误原因"),
                 dict(slot=0, question="填空____", exercise_type=kind, answer="字", explanation="解释")]
        return SimpleNamespace(content=json.dumps(items), model_name="demo")

    llm.chat.side_effect = [result("fill_blank"), result("short_answer"), result("fill_blank")]
    auto = (await client.post(path, json=body)).json()["data"]
    assert auto["exercise_type"] == "auto"
    assert await batch.process_one()
    prompt = json.loads(llm.chat.await_args.kwargs["user_content"])
    assert len(prompt["允许题型"]) == 4 and prompt["学科"] == "chinese"
    assert prompt["slots"][0]["description"] == "分辨近似字"
    assert (await client.get(path)).json()["data"]["type_counts"] == {"fill_blank": 1, "true_false": 1}
    rows = (await client.get("admin/content/exercises?exercise_type=true_false")).json()["data"]
    assert rows["total"] == 1 and rows["items"][0]["content_json"]["answer"] is False

    allowed = ["fill_blank", "true_false"]
    body.update(request_id=str(uuid4()), exercise_types=allowed)
    assert (await client.post(path, json=body)).json()["data"]["exercise_types"] == allowed
    assert await batch.process_one()
    failed = (await client.get(path)).json()["data"]
    assert failed["state"] == "failed" and failed["saved"] == 0 and not failed["type_counts"]
    assert (await client.post(path + "/" + failed["id"] + "/retry")).status_code == 200
    assert await batch.process_one()
    assert list(json.loads(llm.chat.await_args.kwargs["user_content"])["允许题型"]) == allowed
    done = (await client.get(path)).json()["data"]
    assert done["state"] == "done" and done["type_counts"] == {"fill_blank": 1, "true_false": 1}


def test_previous_job_summary():
    old = dict(id="legacy", state="failed", total=10, saved=5, exercise_type="choice", difficulty=3)
    job = batch.summary(SimpleNamespace(metadata_={batch.KEY: old}))
    assert job["exercise_types"] == ["choice"] and job["type_counts"] == {"choice": 5}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,answer", [("fill_blank", []), ("true_false", "也许"), ("short_answer", {})])
async def test_invalid_non_choice_answers(kind, answer):
    row = SimpleNamespace(chapter="识字", title="字形", description="认识字形", book="语文",
                          grade_range="grade_1", subject="chinese")
    model = AsyncMock()
    item = dict(slot=0, exercise_type=kind, question="题目", explanation="说明", answer=answer)
    model.chat.return_value = SimpleNamespace(content=json.dumps([item]), model_name="demo")
    with pytest.raises(ValueError):
        await batch.ExerciseService.generate_slots(model, [row], None, 3, {})
