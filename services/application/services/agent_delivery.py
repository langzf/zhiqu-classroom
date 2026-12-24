"""Use the terminal run row as an outbox. A lease is never a delivery receipt."""
import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta, timezone

import httpx
import structlog
from sqlalchemy import select, update

from config import get_settings
from infrastructure.persistence.database import async_session_factory
from infrastructure.persistence.models.agent import AgentRun
from shared.logging import generate_span_id

log = structlog.get_logger(__name__)


def _accepted(response: httpx.Response) -> bool:
    # Trace POST /v1/logs/batch returns 201 {ok: true, count: logs.length}.
    if response.status_code != 201:
        return False
    receipt = response.json()
    return (
        isinstance(receipt, dict)
        and receipt.get("ok") is True
        and type(receipt.get("count")) is int
        and receipt["count"] == 1
    )


def _retry_delay(exc, attempt):
    delay = 5 * 2 ** min(attempt, 10)
    if isinstance(exc, httpx.HTTPStatusError):
        response = exc.response
        hint = response.headers.get("retry-after")
        if not hint:
            with suppress(ValueError):
                body = response.json()
                if isinstance(body, dict):
                    hint = body.get("retry_after")
        with suppress(TypeError, ValueError, OverflowError):
            delay = max(delay, int(hint))
    return min(3600, delay)


async def deliver_one(db, client, settings):
    now = datetime.now(timezone.utc)
    # A crash between claiming a run and committing its reply must not block the conversation.
    await db.execute(update(AgentRun).where(
        AgentRun.status == "running", AgentRun.created_at < now - timedelta(minutes=5),
    ).values(status="timed_out", outcome="worker_interrupted", finished_at=now,
             delivery="pending" if settings.trace_enabled else "disabled", retry_at=now))
    if not settings.trace_enabled:
        await db.commit()
        return False
    row = await db.scalar(
        select(AgentRun).where(AgentRun.delivery == "pending", AgentRun.retry_at <= now)
        .order_by(AgentRun.retry_at).limit(1).with_for_update(skip_locked=True)
    )
    if row is None:
        await db.commit()
        return False
    row.attempts += 1
    row.retry_at = now + timedelta(seconds=30)
    run_id, attempt = row.id, row.attempts
    payload = {
        "service": settings.trace_service_name, "source": "backend",
        "level": "error" if row.status != "completed" else "info" if row.outcome == "verified" else "warn",
        "message": "agent_run_" + row.status, "traceId": row.trace_id, "spanId": generate_span_id(),
        "timestamp": row.finished_at.isoformat(),
        "meta": {"projectKey": settings.trace_project_key, "eventId": run_id, "runId": run_id,
                 "tool": row.tool, "durationMs": row.duration_ms, "turns": row.turns, "outcome": row.outcome},
    }
    await db.commit()
    try:
        response = await client.post(
            settings.trace_platform_url.rstrip("/") + "/v1/logs/batch",
            headers={"x-trace-id": payload["traceId"], "x-parent-span-id": payload["spanId"],
                     "accept": "application/json", "user-agent": "zhiqu-classroom-trace/1.0"},
            json={"source": "backend", "logs": [payload]},
        )
        response.raise_for_status()
        if not _accepted(response):
            raise ValueError("Trace rejected batch")
        delivery, retry_at = "accepted", None
    except (httpx.HTTPError, ValueError) as exc:
        delivery = "pending" if attempt < 12 else "dead"
        retry_at = datetime.now(timezone.utc) + timedelta(seconds=_retry_delay(exc, attempt)) if delivery == "pending" else None
        log.warning("agent_trace_retry", run_id=run_id, attempt=attempt,
                    status=getattr(getattr(exc, "response", None), "status_code", None), delivery=delivery)
    await db.execute(update(AgentRun).where(
        AgentRun.id == run_id, AgentRun.attempts == attempt, AgentRun.delivery == "pending",
    ).values(delivery=delivery, retry_at=retry_at))
    await db.commit()
    return True


async def _drain(settings):
    async with httpx.AsyncClient(timeout=4) as client:
        while True:
            try:
                async with async_session_factory() as db:
                    if await deliver_one(db, client, settings):
                        continue
            except Exception as exc:
                log.error("agent_delivery_worker_failed", exception_type=type(exc).__name__)
            await asyncio.sleep(5)


@asynccontextmanager
async def agent_lifespan(app):
    settings = get_settings()
    if not settings.agent_progress_enabled:
        yield
        return
    task = asyncio.create_task(_drain(settings))
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
