"""Token budgeting for authenticated subject conversations, not tool continuations."""
import asyncio
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha1
import os
from pathlib import Path

from shared.logging import report_trace_event


class ContextTooLarge(Exception):
    pass


@lru_cache(maxsize=2)
def _encoder(name):
    if name not in ("cl100k_base", "o200k_base") or not os.getenv("TIKTOKEN_CACHE_DIR"):
        return None
    try:
        url = f"https://openaipublic.blob.core.windows.net/encodings/{name}.tiktoken"
        if not (Path(os.environ["TIKTOKEN_CACHE_DIR"]) / sha1(url.encode()).hexdigest()).is_file():
            return None
        import tiktoken
        return tiktoken.get_encoding(name)
    except Exception as exc:
        report_trace_event(level="warn", message="tutor_encoder_fallback",
                           meta={"exceptionType": type(exc).__name__})
        return None


@dataclass(frozen=True)
class Plan:
    history: list
    before: int | None
    pressure: int
    used: int
    limit: int
    encoder: object

    def cost(self, text):
        return 8 + _count(self.encoder, text)


def _count(encoder, text):
    return len(encoder.encode_ordinary(text)) if encoder else len(text.encode("utf-8"))


def plan(history, prompt, content, output, params, compact=False):
    window = params.get("context_window")
    if type(window) is not int or not 1024 <= window <= 2_000_000:
        window = 16384
    name = params.get("tokenizer")
    encoder = _encoder(name) if isinstance(name, str) else None
    limit = window * 9 // 10 - (output or 2048)
    # Conservative framing allowance, including Responses instructions and final user.
    base = 32 + _count(encoder, prompt or "") + _count(encoder, content)
    if base > limit or (output is not None and output <= 0):
        raise ContextTooLarge()
    if len(history) % 2:
        raise ValueError("unpaired context")
    pairs = []
    for i in range(len(history) - 2, -1, -2):
        q, a = history[i:i+2]
        if q.role != "user" or a.role != "assistant" or q.turn_seq != a.turn_seq:
            raise ValueError("unpaired context")
        pairs.append(16 + _count(encoder, q.content) + _count(encoder, a.content))
    pressure = (base + sum(pairs)) * 100 // limit
    target = limit
    if pressure >= 85:
        target = limit * 7 // 10
    if compact:
        target = min(target, limit // 2, base + sum(pairs) // 2)
    used, keep = base, 0
    for cost in pairs:
        if keep >= 2 and used + cost > target:
            break
        if used + cost > limit:
            raise ContextTooLarge()
        used += cost
        keep += 1
    selected = history[-2 * keep:] if keep else []
    return Plan(selected, selected[0].turn_seq if selected else None, pressure, used, limit, encoder)


class TurnContext:
    """Rebuild the window and re-authorize memory on every upstream attempt."""

    def __init__(self, params, read):
        self.params = params
        self.read = read

    async def prepare(self, history, prompt, content, output, compact):
        result = await asyncio.to_thread(plan, history or [], prompt, content, output, self.params, compact)
        memory = None if compact else await self.read(result.before, result.pressure >= 70)
        cost = result.cost(memory) if memory else 0
        if compact or result.used + cost > result.limit:
            memory, cost = None, 0
        report_trace_event(level="info", message="tutor_context_budget", meta={
            "inputEstimate": result.used + cost, "inputLimit": result.limit,
            "pairs": len(result.history) // 2, "pressurePct": result.pressure, "compact": compact,
            "counter": result.encoder.name if result.encoder else "utf8_bytes",
        })
        return result.history, memory
