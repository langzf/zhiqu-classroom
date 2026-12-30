"""
infrastructure.external.llm_client — 统一 LLM 调用层
════════════════════════════════════
基于 openai SDK（兼容 DeepSeek / 其他 OpenAI-compatible 接口）

职责：
  1. 单例 AsyncOpenAI 客户端管理
  2. chat completion（非流式 / 流式）
  3. embedding 向量化
  4. token 用量统计 & 结构化返回
  5. 错误处理 & 自动重试

使用方式：
  from infrastructure.external.llm_client import get_llm_client

  client = get_llm_client()
  reply = await client.chat("你好")
  chunks = client.chat_stream("你好")  # async generator
  vector = await client.embed("知识点文本")
"""

from __future__ import annotations

import asyncio
import base64
import time
from dataclasses import dataclass
from typing import AsyncIterator, Awaitable, Callable, Optional

import structlog
from openai import AsyncOpenAI, APIConnectionError, APIStatusError, APITimeoutError, RateLimitError

from agent_runtime.context_budget import ContextTooLarge, TurnContext
from config import get_settings
from shared.logging import report_trace_event, span_id_var, trace_id_var

logger = structlog.get_logger()
MemoryReader = Callable[[], Awaitable[str | None]] | TurnContext


class ModelCallError(Exception):
    messages = {
        "model": "模型不存在或当前分组无可用渠道，请核对模型名称大小写和分组",
        "protocol": "渠道不支持该接口，请检查调用协议和供应商地址",
        "auth": "模型鉴权失败，请检查密钥及权限",
        "quota": "模型额度不足，请检查余额和配额",
        "rate": "模型请求受限，请稍后重试",
        "timeout": "模型请求超时",
        "connection": "无法连接模型服务",
        "parameters": "模型请求参数不受支持，请检查模型配置",
        "context": "当前问题和最近对话过长，请缩短问题或新建对话",
        "interrupted": "模型输出中断或未完成",
        "empty": "模型没有返回可用文本",
        "tool_result": "模型未正确返回工具提供的校验值",
        "upstream": "模型服务异常，请查看调用日志",
    }

    def __init__(self, category, status=None):
        self.category = category
        self.status = status
        self.retryable = category in {"connection", "timeout", "rate"} or (
            category == "upstream" and status in (500, 502, 503, 504)
        )
        super().__init__(self.messages[category] + (f"（HTTP {status}）" if status else ""))


def classify_error(exc) -> ModelCallError:
    if isinstance(exc, ModelCallError):
        return exc
    status = getattr(exc, "status_code", None)
    detail = f"{getattr(exc, 'code', '')} {exc}".lower()
    if "model_not_found" in detail or "no available channel" in detail:
        category = "model"
    elif "convert_request_failed" in detail or "endpoint not supported" in detail:
        category = "protocol"
    elif status == 402 or any(k in detail for k in ("quota", "insufficient_balance", "余额不足")):
        category = "quota"
    elif status in (401, 403):
        category = "auth"
    elif status == 429:
        category = "rate"
    elif isinstance(exc, APITimeoutError) or status in (408, 504):
        category = "timeout"
    elif isinstance(exc, APIConnectionError):
        category = "connection"
    elif status == 404:
        category = "protocol"
    elif status in (None, 400, 413, 422) and any(key in detail for key in (
            "context_length_exceeded", "maximum context length", "context window exceeded", "context_window_exceeded")):
        category = "context"
    elif status in (400, 422):
        category = "parameters"
    elif getattr(exc, "type", "") == "response.incomplete":
        category = "interrupted"
    else:
        category = "upstream"
    return ModelCallError(category, status)

# ── 数据结构 ─────────────────────────────────────────


@dataclass
class ChatMessage:
    """单条对话消息"""
    role: str  # system / user / assistant
    content: str
    turn_seq: int | None = None  # Local history boundary only; not sent to the gateway.


@dataclass
class ChatResult:
    """LLM 回复结果"""
    content: str
    model_name: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    finish_reason: str = "stop"


@dataclass
class StreamChunk:
    """流式输出的单个片段"""
    delta: str  # 增量文本
    finish_reason: Optional[str] = None
    usage: tuple[int, int, int] | None = None


@dataclass
class EmbeddingResult:
    """向量化结果"""
    vector: list[float]
    model_name: str
    token_count: int = 0


# ── LLM Client ───────────────────────────────────────


class LLMClient:
    """
    统一 LLM 调用客户端

    封装 openai SDK 的 AsyncOpenAI，支持：
    - DeepSeek API（OpenAI 兼容）
    - 任何 OpenAI-compatible 端点

    MVP 阶段为全局单例；后续可按模型/用途拆分实例。
    """

    def __init__(
        self,
        api_key: str,
        base_url: str,
        default_model: str = "deepseek-chat",
        embedding_model: str = "text-embedding-v3",
        timeout: float = 60.0,
        max_retries: int = 2,
        api_protocol: str = "chat_completions",
        stream_enabled: bool = True,
        vision: bool = False,
    ) -> None:
        import httpx

        # 强制 IPv4 以避免 IPv6 连接被拒的问题（Windows + 部分云 API 端点）
        transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0")
        if api_protocol not in ("chat_completions", "responses"):
            raise ValueError("Unsupported API protocol")
        self.api_protocol = api_protocol
        self.stream_enabled = stream_enabled
        self.vision = vision
        self.max_retries = max_retries
        http_client = httpx.AsyncClient(transport=transport, timeout=timeout)

        self._client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout,
            max_retries=max_retries,
            http_client=http_client,
        )
        self.default_model = default_model
        # Chat retries are classified here. Keep the SDK's retry policy for embeddings.
        self._chat_client = self._client.with_options(max_retries=0)
        self.embedding_model = embedding_model

        logger.info(
            "llm_client_initialized",
            protocol=api_protocol,
            default_model=default_model,
            embedding_model=embedding_model,
        )

    @classmethod
    def from_config(cls, config):
        return cls(
            api_key=config.api_key, base_url=config.base_url, default_model=config.model_name,
            api_protocol=config.api_protocol, stream_enabled=config.stream_enabled,
            timeout=config.timeout_seconds, max_retries=config.max_retries,
            vision='vision' in getattr(config, 'capabilities', ()),
        )

    async def close(self):
        await self._client.close()

    async def tool_turn(self, items: list[dict], functions: list[dict]):
        from infrastructure.external.tool_turn import tool_turn

        return await tool_turn(
            self._chat_client, model=self.default_model,
            responses=self.api_protocol == "responses", stream=self.stream_enabled,
            items=items, functions=functions,
        )

    @staticmethod
    def _image_parts(text, images, responses):
        if len(images) > 8 or sum(len(data) for data in images) > 12 * 1024 * 1024:
            raise ValueError("Image input exceeds request budget")
        parts = [{"type": "input_text" if responses else "text", "text": text}]
        for data in images:
            if not data.startswith(b"\xff\xd8\xff"):
                raise ValueError("Expected a JPEG image")
            url = "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
            parts.append({"type": "input_image", "image_url": url, "detail": "high"} if responses else
                         {"type": "image_url", "image_url": {"url": url, "detail": "high"}})
        return parts

    async def chat(
        self, user_content: str, *, system_prompt=None, history=None, model=None,
        temperature: float = 0.7, max_tokens: int | None = 2048,
        memory_reader: MemoryReader | None = None, images: tuple[bytes, ...] = (),
    ) -> ChatResult:
        # Some Responses gateways only accept streaming, even for synchronous callers.
        result = ChatResult(content="", model_name=model or self.default_model)
        async for chunk in self._run(
            user_content, system_prompt, history, result.model_name, temperature, max_tokens,
            stream=self.api_protocol == "responses" and self.stream_enabled,
            memory_reader=memory_reader, images=images,
        ):
            result.content += chunk.delta
            if chunk.finish_reason:
                result.finish_reason = chunk.finish_reason
            if chunk.usage:
                result.prompt_tokens, result.completion_tokens, result.total_tokens = chunk.usage
        return result

    async def chat_stream(
        self, user_content: str, *, system_prompt=None, history=None, model=None,
        temperature: float = 0.7, max_tokens: int | None = 2048,
        memory_reader: MemoryReader | None = None, images: tuple[bytes, ...] = (),
    ) -> AsyncIterator[StreamChunk]:
        async for chunk in self._run(
            user_content, system_prompt, history, model or self.default_model,
            temperature, max_tokens, stream=self.stream_enabled, memory_reader=memory_reader, images=images,
        ):
            yield chunk

    async def _run(self, content, prompt, history, model, temperature, max_tokens, stream, memory_reader=None, images=()):
        responses = self.api_protocol == "responses"
        path = "/responses" if responses else "/chat/completions"
        messages = self._build_messages(content, None if responses else prompt, history)
        payload = dict(
            model=model, stream=stream,
            extra_headers={k: v for k, v in {
                "x-trace-id": trace_id_var.get(), "x-parent-span-id": span_id_var.get(),
            }.items() if v},
        )
        items = [{"role": m.role, "content": m.content} for m in messages]
        if responses:
            payload.update(input=items, store=False)
            if prompt:
                payload["instructions"] = prompt
            if max_tokens:
                payload["max_output_tokens"] = max_tokens
        else:
            payload.update(messages=items, temperature=temperature, max_tokens=max_tokens or 2048)

        started = time.monotonic()
        meta = {"model": model, "protocol": self.api_protocol, "stream": stream}
        if images:
            if not self.vision or memory_reader:
                raise ValueError("Images require a vision model without memory compaction")
            items[-1]["content"] = self._image_parts(content, images, responses)
            meta["imageCount"] = len(images)
        emitted = False
        compact = False
        budgeted = isinstance(memory_reader, TurnContext)
        for attempt in range(self.max_retries + 2):
            meta["attempt"] = attempt + 1
            if budgeted:
                try:
                    selected, memory = await memory_reader.prepare(history, prompt, content, max_tokens, compact)
                except ContextTooLarge:
                    raise ModelCallError("context") from None
                messages = self._build_messages(content, None if responses else prompt, selected)
                items = [{"role": m.role, "content": m.content} for m in messages]
                if compact and items == payload["input" if responses else "messages"]:
                    # Two mandatory pairs may already be the smallest safe request.
                    raise ModelCallError("context")
                if responses and not max_tokens:
                    payload["max_output_tokens"] = 2048
            elif memory_reader:
                memory = await memory_reader()
            if memory_reader:
                # Rebuild from original history on each attempt. Preferences are not system instructions.
                payload["input" if responses else "messages"] = (
                    [*items[:-1], {"role": "user", "content": memory}, items[-1]] if memory else items
                )
            try:
                async for chunk in self._responses(payload) if responses else self._completions(payload):
                    emitted |= bool(chunk.delta.strip())
                    yield chunk
                if not emitted:
                    raise ModelCallError("empty")
            except Exception as exc:
                failure = classify_error(exc)
                shrink = not emitted and budgeted and not compact and failure.category == "context"
                retry = shrink or (not emitted and not compact and failure.retryable and attempt < self.max_retries)
                details = {**meta, "category": failure.category, "exceptionType": type(exc).__name__,
                           "durationMs": int((time.monotonic() - started) * 1000)}
                logger.warning("model_call_failed", **details, status=failure.status)
                report_trace_event(
                    level="warn" if retry else "error", message="model_call_failed",
                    method="POST", path=path, status_code=failure.status, meta=details,
                    error=failure,
                )
                if not retry:
                    raise failure from None
                if shrink:
                    compact = True
                    continue
                await asyncio.sleep(min(0.5 * 2**attempt, 4))
            else:
                report_trace_event(
                    level="info", message="model_call_completed", path=path, method="POST",
                    status_code=200, meta={**meta, "durationMs": int((time.monotonic() - started) * 1000)},
                )
                return

    async def _completions(self, payload):
        response = await self._chat_client.chat.completions.create(**payload)
        if not payload["stream"]:
            choice = response.choices[0]
            u = response.usage
            yield StreamChunk(choice.message.content or "", choice.finish_reason,
                              (u.prompt_tokens, u.completion_tokens, u.total_tokens) if u else None)
            return
        finished = False
        async with response:
            async for event in response:
                if event.choices:
                    choice = event.choices[0]
                    finished |= choice.finish_reason is not None
                    yield StreamChunk(choice.delta.content or "", choice.finish_reason)
        if not finished:
            raise ModelCallError("interrupted")

    async def _responses(self, payload):
        response = await self._chat_client.responses.create(**payload)
        streamed = payload["stream"]
        if streamed:
            stream = response
            async with stream:
                async for event in stream:
                    if event.type == "response.output_text.delta":
                        yield StreamChunk(event.delta)
                    elif event.type == "response.completed":
                        response = event.response
                        break
                    elif event.type in ("response.failed", "response.incomplete", "error"):
                        raise classify_error(getattr(getattr(event, "response", None), "error", None) or event)
                else:
                    raise ModelCallError("interrupted")
        if response.status != "completed":
            raise classify_error(response.error or response)
        u = response.usage
        yield StreamChunk("" if streamed else response.output_text, "stop",
                          (u.input_tokens, u.output_tokens, u.total_tokens) if u else None)

    # ── Embedding ──────────────────────────────────

    async def embed(
        self,
        text: str,
        *,
        model: Optional[str] = None,
    ) -> EmbeddingResult:
        """
        文本向量化

        Args:
            text: 要向量化的文本
            model: embedding 模型名（默认用 self.embedding_model）

        Returns:
            EmbeddingResult 包含向量和 token 用量
        """
        model_name = model or self.embedding_model

        try:
            response = await self._client.embeddings.create(
                model=model_name,
                input=text,
            )

            data = response.data[0]
            usage = response.usage

            result = EmbeddingResult(
                vector=data.embedding,
                model_name=response.model,
                token_count=usage.total_tokens if usage else 0,
            )

            logger.info(
                "llm_embedding_completed",
                model=result.model_name,
                vector_dim=len(result.vector),
                token_count=result.token_count,
            )
            return result

        except (RateLimitError, APIConnectionError, APIStatusError) as e:
            logger.error("llm_embedding_error", error=str(e))
            raise

    # ── 批量 Embedding ─────────────────────────────

    async def embed_batch(
        self,
        texts: list[str],
        *,
        model: Optional[str] = None,
    ) -> list[EmbeddingResult]:
        """
        批量文本向量化

        openai SDK 原生支持 list[str] 输入，一次请求完成。
        """
        if not texts:
            return []

        model_name = model or self.embedding_model

        try:
            response = await self._client.embeddings.create(
                model=model_name,
                input=texts,
            )

            usage = response.usage
            avg_tokens = (usage.total_tokens // len(texts)) if usage else 0

            results = [
                EmbeddingResult(
                    vector=item.embedding,
                    model_name=response.model,
                    token_count=avg_tokens,
                )
                for item in response.data
            ]

            logger.info(
                "llm_batch_embedding_completed",
                model=response.model,
                count=len(results),
                total_tokens=usage.total_tokens if usage else 0,
            )
            return results

        except (RateLimitError, APIConnectionError, APIStatusError) as e:
            logger.error("llm_batch_embedding_error", error=str(e))
            raise

    # ── 内部方法 ───────────────────────────────────

    @staticmethod
    def _build_messages(
        user_content: str,
        system_prompt: Optional[str],
        history: Optional[list[ChatMessage]],
    ) -> list[ChatMessage]:
        """组装消息列表：system → history → user"""
        messages: list[ChatMessage] = []
        if system_prompt:
            messages.append(ChatMessage(role="system", content=system_prompt))
        if history:
            messages.extend(history)
        messages.append(ChatMessage(role="user", content=user_content))
        return messages


# ── 单例管理 ──────────────────────────────────────────

_instance: Optional[LLMClient] = None


def init_llm_client(settings=None) -> LLMClient:
    """
    初始化全局 LLM Client（应在 app lifespan 中调用一次）

    如果 api_key 为空，仍会创建实例但调用时会报错 —— MVP 阶段允许
    无 key 启动（其他模块不依赖 LLM 也能正常跑）。
    """
    global _instance
    if settings is None:
        settings = get_settings()

    _instance = LLMClient(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        default_model=settings.llm_model,
        embedding_model=settings.llm_embedding_model,
    )
    return _instance


def get_llm_client() -> LLMClient:
    """获取全局 LLM Client 实例（未初始化则自动初始化）"""
    global _instance
    if _instance is None:
        _instance = init_llm_client()
    return _instance
