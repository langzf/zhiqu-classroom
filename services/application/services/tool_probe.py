"""A synthetic two-round challenge. No access to the business tool registry."""
import asyncio
import json
import secrets
from time import monotonic
from datetime import datetime, timedelta, timezone
from typing import Literal, get_args

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from infrastructure.persistence.models.model_config import ModelToolCheck

from infrastructure.external.llm_client import LLMClient, ModelCallError, classify_error
from shared.logging import report_trace_event

ProbeCase = Literal["single", "parallel", "error"]
DEMO = {
    "name": "lookup_demo",
    "description": "Return a random verification code for the requested item.",
    "parameters": {
        "type": "object", "properties": {"item": {"type": "string", "enum": ["A", "B"]}},
        "required": ["item"], "additionalProperties": False,
    },
}


async def _challenge(client, case: ProbeCase):
    names = ["A", "B"] if case == "parallel" else ["A"]
    prompt = (
        "Call lookup_demo exactly once for each item in this list in the same turn: "
        + ", ".join(names)
        + ". Then reply with ONLY the returned codes in item order, separated by a single space. "
          "For any tool error use its error_code instead. No punctuation."
    )
    items = [{"role": "user", "content": prompt}]
    first = await client.tool_turn(items, [DEMO])
    if len(first.calls) != len(names):
        raise ModelCallError("protocol")
    codes, outputs = {}, {}
    for call in reversed(first.calls):
        try:
            args = json.loads(call.arguments)
        except (ValueError, TypeError):
            raise ModelCallError("protocol") from None
        if call.name != DEMO["name"] or args not in [{"item": n} for n in names]:
            raise ModelCallError("protocol")
        item = args["item"]
        if item in codes:
            raise ModelCallError("protocol")
        codes[item] = secrets.token_hex(6)
        key = "error_code" if case == "error" else "code"
        outputs[call.call_id] = json.dumps({"ok": case != "error", key: codes[item]})
    items = items + first.continuation(outputs, responses=client.api_protocol == "responses")
    final = await client.tool_turn(items, [])
    if final.text.split() != [codes[n] for n in names]:
        raise ModelCallError("tool_result")


async def record_check(db, config, result, started_at: datetime):
    stmt = insert(ModelToolCheck).values(
        config_id=str(config.config_id), revision=config.config_revision, scenario=result["case"],
        checked_at=started_at, passed=result["passed"], detail=result,
    )
    await db.execute(stmt.on_conflict_do_update(
        index_elements=["config_id", "revision", "scenario"],
        set_={k: stmt.excluded[k] for k in ("checked_at", "passed", "detail")},
        where=ModelToolCheck.checked_at <= stmt.excluded.checked_at,
    ))


async def tool_readiness(db, config):
    rows = (await db.scalars(select(ModelToolCheck).where(
        ModelToolCheck.config_id == str(config.config_id),
        ModelToolCheck.revision == config.config_revision,
    ))).all()
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    checks = {r.scenario: {**r.detail, "checked_at": r.checked_at,
                            "valid": r.passed and r.checked_at >= cutoff} for r in rows}
    return {"ready": all(checks.get(k, {}).get("valid") for k in get_args(ProbeCase)),
            "checks": checks}


async def probe_model(config, case: ProbeCase) -> dict:
    started = monotonic()
    client = LLMClient.from_config(config)
    result = {"case": case, "model": config.model_name, "api_protocol": config.api_protocol,
              "stream": config.stream_enabled, "passed": False}
    try:
        async with asyncio.timeout(min(85, 2 * config.timeout_seconds)):
            await _challenge(client, case)
        result["passed"] = True
    except Exception as exc:
        failure = ModelCallError("timeout") if isinstance(exc, TimeoutError) else classify_error(exc)
        result.update(category=failure.category, reason=str(failure))
    finally:
        await client.close()
    result["duration_ms"] = round((monotonic() - started) * 1000)
    report_trace_event(level="info" if result["passed"] else "error",
                       message="model_tool_probe", meta=result)
    return result
