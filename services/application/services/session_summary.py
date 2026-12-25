"""Optional semantic grouping over closed-vocabulary learning evidence only."""
import asyncio
import json

from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import select, update

from agent_runtime.memory_rules import STATES, TOPICS
from application.services.model_config_service import ModelConfigService
from config import get_settings
from infrastructure.external.llm_client import LLMClient
from infrastructure.persistence.database import async_session_factory
from infrastructure.persistence.models import Conversation, ConversationSummary, MemorySettings
from shared.exceptions import NotFoundError
from shared.logging import report_trace_event

_jobs = {}
_INSTRUCTIONS = (
    '根据主题和学生自述状态，按先修关系与复习优先级整理。只返回 JSON，例如 '
    '{"groups":[[1,0],[2]]}。每组为相关主题的编号，基础在前；未解决的问题优先。'
    '不得遗漏或重复编号，不得添加其他字段。'
)


class Grouping(BaseModel):
    model_config = ConfigDict(extra="forbid")
    groups: list[list[StrictInt]] = Field(min_length=1, max_length=12)


def verified_groups(data, size):
    parsed = Grouping.model_validate(data)
    ids = [i for group in parsed.groups for i in group]
    if not all(parsed.groups) or sorted(ids) != list(range(size)):
        raise ValueError("invalid evidence references")
    return parsed.groups


def evidence(topics, subject, covered):
    checked = []
    for item in topics:
        topic, state, turn = item["topic"], item["state"], item["turn"]
        if (topic not in TOPICS[subject].split() or state not in STATES or
                type(turn) is not int or not 0 < turn <= covered):
            raise ValueError("invalid source")
        checked.append({"id": len(checked), "topic": topic, "state": STATES[state]})
    return checked


def valid_scope(student_id, cid, subject, epoch):
    return select(Conversation.id).join(
        MemorySettings, MemorySettings.student_id == Conversation.student_id
    ).where(
        Conversation.id == cid, Conversation.student_id == student_id,
        Conversation.status == "active", Conversation.deleted_at.is_(None),
        Conversation.context["subject"].astext == subject, MemorySettings.enabled.is_(True),
        MemorySettings.epoch == epoch,
    )


async def generate(student_id, cid, subject, epoch):
    from application.services.student_memory import available

    cfg = get_settings()
    if not cfg.agent_summary_enabled or not available(student_id):
        return "disabled"
    scope = valid_scope(student_id, cid, subject, epoch)
    async with async_session_factory() as db:
        config = await ModelConfigService(db, cfg).resolve_model("session_summary")
        row = await db.scalar(select(ConversationSummary).where(
            ConversationSummary.conversation_id.in_(scope), ConversationSummary.memory_epoch == epoch,
            ConversationSummary.focus.is_(None),
        ))
        if not row or len(row.topics) < 2:
            return "stale"
        revision, covered = row.revision, row.covered_turn_seq
        data = evidence(row.topics, subject, covered)
    # No database connection, conversation text, identity or raw turn IDs in the model call.
    model = LLMClient.from_config(config.model_copy(update={"max_retries": 0}))
    try:
        result = await model.chat(json.dumps(data, ensure_ascii=False), system_prompt=_INSTRUCTIONS,
                                  temperature=0, max_tokens=256)
    finally:
        await model.close()
    if result.finish_reason != "stop" or len(result.content) > 2048:
        raise ValueError("incomplete grouping")
    groups = verified_groups(json.loads(result.content), len(data))
    if not cfg.agent_summary_enabled or not available(student_id):
        return "disabled"
    async with async_session_factory.begin() as db:
        current = await ModelConfigService(db, cfg).resolve_model("session_summary")
        if current.config_revision != config.config_revision:
            return "stale"
        changed = await db.execute(update(ConversationSummary).where(
            ConversationSummary.conversation_id.in_(scope), ConversationSummary.memory_epoch == epoch,
            ConversationSummary.revision == revision,
            ConversationSummary.covered_turn_seq == covered,
            ConversationSummary.focus.is_(None),
        ).values(focus={"groups": groups}).execution_options(synchronize_session=False))
        return "stored" if changed.rowcount else "stale"


async def _run(*args):
    try:
        async with asyncio.timeout(12):
            status = await generate(*args)
    except NotFoundError:
        status = "unbound"
    except Exception as exc:
        report_trace_event(level="warn", message="session_summary_skipped",
                           meta={"exceptionType": type(exc).__name__})
        return
    report_trace_event(level="info", message="session_summary_finished", meta={"status": status})


def schedule(student_id, cid, subject, epoch):
    if cid in _jobs or len(_jobs) >= 2:
        return
    task = asyncio.create_task(_run(student_id, cid, subject, epoch))
    _jobs[cid] = task
    task.add_done_callback(lambda _: _jobs.pop(cid, None))


async def shutdown():
    tasks = list(_jobs.values())
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
