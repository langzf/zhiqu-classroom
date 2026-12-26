"""Authenticated adapters for read-only pilot intents."""
import asyncio
import re
from datetime import datetime, timezone
from time import monotonic

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert

from agent_runtime.catalog import catalog_query, directory_answer
from agent_runtime.progress import ProgressAnswer, is_progress_question, run_progress, run_read_only, unsupported_progress_scope
from application.services.review_coach import review_answer, review_enabled
from application.services.practice_review import submission_answer
from application.services.content_service import ContentService
from application.services.learning_core_service import LearningCoreService
from application.services.tool_probe import tool_readiness
from config import get_settings
from infrastructure.persistence.models.agent import AgentRun
from shared.exceptions import ConflictError
from shared.logging import generate_trace_id, report_trace_event, trace_id_var


def pilot_intent(content, student_id):
    settings = get_settings()
    if not settings.agent_progress_enabled or not student_id:
        return None
    if student_id not in {s.strip() for s in settings.agent_progress_allowlist.split(",") if s.strip()}:
        return None
    if is_progress_question(content):
        return "my_progress"
    if catalog_query(content):
        return "search_kp"
    if unsupported_progress_scope(content):
        return "unsupported_progress_scope"
    return None


async def execute_pilot(db, student_id, conversation_id, content, tool, resolved, model, *, subject=None,
                        practice_scope=None):
    started = monotonic()
    trace_id = trace_id_var.get()
    if not re.fullmatch("[A-Za-z0-9_-]{1,128}", trace_id):
        trace_id = generate_trace_id()
    run_id = await db.scalar(
        insert(AgentRun).values(conversation_id=conversation_id, subject_id=student_id,
                                trace_id=trace_id, tool=tool)
        .on_conflict_do_nothing().returning(AgentRun.id)
    )
    if run_id is None:
        raise ConflictError("当前会话仍在处理上一条请求")
    await db.commit()
    try:
        ready = tool in ("my_progress", "search_kp") and (await tool_readiness(db, resolved))["ready"]
        await db.commit()

        async def counts():
            data = await LearningCoreService(db).personal_task_counts(student_id)
            await db.commit()
            return data

        async def directory():
            rows = await ContentService(db).student_directory(student_id, catalog_query(content))
            await db.commit()
            count = len(rows or [])
            return {"matches": count}, str(count), directory_answer(rows)

        if tool in ("practice_submissions", "my_practice"):
            async with asyncio.timeout(3):
                result = await submission_answer(db, student_id, practice_scope, verified=tool == "my_practice")
        elif tool == "review_plan" and review_enabled(student_id):
            async with asyncio.timeout(3):
                answer = await review_answer(db, student_id, subject)
            result = ProgressAnswer(answer, "local_task_records", 0)
        elif tool == "my_progress":
            result = await run_progress(model, counts, enabled=ready)
        elif tool == "search_kp":
            definition = {
                "name": "search_kp",
                "description": "Search the student's available textbook directory for the bound keyword.",
                "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
            }
            result = await run_read_only(model, definition, directory, enabled=ready)
        else:
            raise ValueError("Unknown pilot tool")
    except (asyncio.CancelledError, Exception) as exc:
        await db.rollback()
        await finish_run(db, run_id, started, "cancelled" if isinstance(exc, asyncio.CancelledError)
                         else "failed", type(exc).__name__, 0)
        await db.commit()
        report_trace_event(level="error", message="agent_tool_failed",
                           meta={"runId": run_id, "tool": tool, "exceptionType": type(exc).__name__})
        raise

    # Completion and chat messages are committed together by the caller.
    await finish_run(db, run_id, started, "completed", result.outcome, result.turns)
    return result


async def finish_run(db, run_id, started, status, outcome, turns):
    now = datetime.now(timezone.utc)
    changed = await db.scalar(
        update(AgentRun).where(AgentRun.id == run_id, AgentRun.status == "running")
        .values(status=status, outcome=outcome[:80], turns=turns,
                duration_ms=round((monotonic() - started) * 1000), finished_at=now,
                delivery="pending" if get_settings().trace_enabled else "disabled", retry_at=now)
        .returning(AgentRun.id)
    )
    if changed is None:
        raise ConflictError("该次查询已结束，请重新发起")
