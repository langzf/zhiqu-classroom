"""Protocol-specific transport for one complete tool turn. Never execute partial calls."""
from dataclasses import dataclass, field
from typing import Any

from infrastructure.external.llm_client import ModelCallError
from shared.logging import span_id_var, trace_id_var


@dataclass
class ToolCall:
    call_id: str
    name: str
    arguments: str


@dataclass
class ToolTurn:
    text: str
    calls: list[ToolCall]
    replay: list[dict] = field(repr=False)

    def continuation(self, outputs: dict[str, str], *, responses: bool) -> list[dict]:
        if set(outputs) != {c.call_id for c in self.calls}:
            raise ValueError("Missing or unexpected tool result")
        items = list(self.replay)
        for c in self.calls:
            if responses:
                items.append(dict(type="function_call_output", call_id=c.call_id, output=outputs[c.call_id]))
            else:
                items.append(dict(role="tool", tool_call_id=c.call_id, content=outputs[c.call_id]))
        return items


async def _responses(client, payload):
    result = await client.responses.create(**payload)
    if payload["stream"]:
        async with result as stream:
            async for event in stream:
                if event.type == "response.completed":
                    result = event.response
                    break
                if event.type in ("error", "response.failed", "response.incomplete"):
                    raise ModelCallError("interrupted")
            else:
                raise ModelCallError("interrupted")
    if result.status != "completed":
        raise ModelCallError("interrupted")
    # The completed output is authoritative, including opaque reasoning items.
    calls, replay = [], []
    for item in result.output:
        if item.type == "function_call":
            if getattr(item, "status", None) not in (None, "completed"):
                raise ModelCallError("interrupted")
            calls.append(ToolCall(item.call_id, item.name, item.arguments))
        elif item.type not in ("message", "reasoning"):
            raise ModelCallError("protocol")
        replay.append(item.model_dump(mode="json", exclude_none=True))
    return ToolTurn(result.output_text, calls, replay)


async def _completions(client, payload):
    result = await client.chat.completions.create(**payload)
    parts, calls = [], {}
    finish = None
    if payload["stream"]:
        async with result as stream:
            async for chunk in stream:
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                if finish:
                    raise ModelCallError("protocol")
                finish = choice.finish_reason
                parts.append(choice.delta.content or "")
                for delta in choice.delta.tool_calls or []:
                    call = calls.setdefault(delta.index, ToolCall("", "", ""))
                    if delta.id:
                        if call.call_id and call.call_id != delta.id:
                            raise ModelCallError("protocol")
                        call.call_id = delta.id
                    if delta.function:
                        call.name += delta.function.name or ""
                        call.arguments += delta.function.arguments or ""
    else:
        choice = result.choices[0]
        finish = choice.finish_reason
        parts.append(choice.message.content or "")
        for i, call in enumerate(choice.message.tool_calls or []):
            calls[i] = ToolCall(call.id, call.function.name, call.function.arguments)
    if finish != ("tool_calls" if calls else "stop"):
        raise ModelCallError("interrupted")
    ordered = [calls[i] for i in sorted(calls)]
    message = dict(role="assistant", content="".join(parts) or None)
    if ordered:
        message["tool_calls"] = [
            dict(id=c.call_id, type="function", function=dict(name=c.name, arguments=c.arguments))
            for c in ordered
        ]
    return ToolTurn("".join(parts), ordered, [message])


async def tool_turn(client, *, model: str, responses: bool, stream: bool,
                    items: list[dict], functions: list[dict]) -> ToolTurn:
    payload: dict[str, Any] = {"model": model, "stream": stream}
    payload["extra_headers"] = {
        key: value for key, value in (
            ("x-trace-id", trace_id_var.get()), ("x-parent-span-id", span_id_var.get()),
        ) if value
    }
    if responses:
        payload.update(input=items, store=False)
        if functions:
            payload["tools"] = [dict(type="function", **fn) for fn in functions]
        turn = await _responses(client, payload)
    else:
        payload.update(messages=items)
        if functions:
            payload["tools"] = [dict(type="function", function=fn) for fn in functions]
        turn = await _completions(client, payload)
    if not turn.calls and not turn.text.strip():
        raise ModelCallError("empty")
    if not turn.calls:
        return turn
    if not functions or len({c.call_id for c in turn.calls}) != len(turn.calls):
        raise ModelCallError("protocol")
    for call in turn.calls:
        if not call.call_id or not call.name or not isinstance(call.arguments, str):
            raise ModelCallError("protocol")
    return turn
