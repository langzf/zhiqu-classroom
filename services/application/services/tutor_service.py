"""
AI Tutor 业务逻辑
─────────────────
会话管理 + 消息收发 + LLM 调用
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import structlog
from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from agent_runtime.context_budget import TurnContext
from agent_runtime.progress import ProgressAnswer
from agent_runtime.memory_rules import preference
from infrastructure.persistence.models import Conversation, Message
from infrastructure.persistence.models.base import generate_uuid7
from shared.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from shared.tutor_context import TutorContext
from application.services.memory_turns import capture_epoch, forget_conversation, project_turn
from application.services.student_memory import available, recall
from application.services import teaching_releases

logger = structlog.get_logger()

_SCENE_ALIASES = {
    "general": "free_chat",
    "review_guide": "review",
    "concept_explain": "exploration",
    "error_analysis": "quiz",
}
_ALLOWED_SCENES = {"free_chat", "homework_help", "review", "quiz", "exploration"}


def _normalize_scene(scene: str | None) -> str:
    normalized = (scene or "free_chat").strip()
    normalized = _SCENE_ALIASES.get(normalized, normalized)
    if normalized not in _ALLOWED_SCENES:
        raise ValidationError(f"unsupported conversation scene: {scene}")
    return normalized


def _detect_response_language(text: str | None) -> str:
    """Pick one response language so downstream TTS receives a single-language text."""
    value = text or ""
    chinese_count = sum(1 for ch in value if "\u4e00" <= ch <= "\u9fff")
    ascii_alpha_count = sum(1 for ch in value if ch.isascii() and ch.isalpha())
    if chinese_count > 0:
        return "zh-CN"
    if ascii_alpha_count > 0:
        return "en-US"
    return "zh-CN"


def _language_instruction(text: str | None, forced_language: str | None = None) -> str:
    language = forced_language or _detect_response_language(text)
    if language == "en-US":
        return (
            "\n\nLanguage rule: Reply in English only. Do not mix Chinese and English. "
            "Only keep non-English proper nouns when they are unavoidable."
        )
    return (
        "\n\n语种规则：请只使用简体中文回复，不要中英文混杂。"
        "如果语音转文本结果里夹杂英文识别标记、英文占位符或无意义片段，请忽略这些噪声，"
        "把回复统一整理为自然、适合语音播报的简体中文。"
        "除必要的专有名词外，不要输出英文句子。"
    )


def _needs_chinese_retry(text: str) -> bool:
    chinese_count = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    ascii_alpha_count = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    return chinese_count == 0 or ascii_alpha_count > max(chinese_count * 2, 40)


class TutorService:
    """AI Tutor 核心服务"""

    def __init__(self, db: AsyncSession, *, student_id: str | None, is_student: bool = False) -> None:
        self.db = db
        self.student_id = student_id  # None only for the admin dependency
        self.is_student = is_student
        self.lesson_step = None
        self.lesson_context = ""

    def _subject(self, conv):
        # Lesson threads use their own transcript, never cross-chat preferences or jobs.
        if not self.is_student or not available(self.student_id) or (conv.context or {}).get("lesson_point"):
            return None
        return TutorContext.from_stored(conv.context).get("subject")

    def _memory_reader(self, conv, resolved):
        subject = self._subject(conv)
        if not subject:
            return None
        cid = conv.id
        return TurnContext(getattr(resolved, "extra_params", {}), lambda before, prepare: recall(
            self.student_id, subject, cid, before, prepare,
        ))

    # ── 会话 CRUD ─────────────────────────────────────

    async def create_conversation(
        self,
        student_id: str,
        scene: str = "free_chat",
        title: Optional[str] = None,
        context: Optional[dict] = None,
    ) -> Conversation:
        """创建新会话"""
        if self.student_id is not None and student_id != self.student_id:
            raise ForbiddenError()
        scene = _normalize_scene(scene)
        conv = Conversation(
            id=str(generate_uuid7()),
            student_id=student_id,
            scene=scene,
            title=title,
            context=context,
        )
        self.db.add(conv)
        await self.db.flush()
        await self.db.refresh(conv)
        logger.info(
            "conversation_created",
            conversation_id=str(conv.id),
            student_id=student_id,
            scene=scene,
        )
        return conv

    async def get_conversation(self, conversation_id: str, *, for_send: bool = False) -> Conversation:
        """获取会话（不含消息列表）"""
        stmt = select(Conversation).options(noload(Conversation.messages)).where(
            Conversation.id == conversation_id,
            Conversation.deleted_at.is_(None),
        )
        if self.student_id is not None:
            stmt = stmt.where(Conversation.student_id == self.student_id)
        result = await self.db.execute(stmt)
        conv = result.scalar_one_or_none()
        if not conv:
            raise NotFoundError("conversation", conversation_id)
        if for_send and (self.lesson_step or (conv.context or {}).get("lesson_point")):
            if not self.is_student:
                raise ForbiddenError()
            from application.services.lessons import ground
            self.lesson_context = await ground(self.db, self.student_id, conv, self.lesson_step)
        elif self.student_id and (conv.context or {}).get("lesson_point"):
            if not self.is_student:
                raise ForbiddenError()
            from application.services.lessons import bound_point
            await bound_point(self.db, self.student_id, conv)
        return conv

    async def require_active(self, conversation_id: str) -> Conversation:
        self.lesson_context = ""
        conv = await self.get_conversation(conversation_id, for_send=True)
        if conv.status != "active":
            raise ValidationError(f"会话状态 {conv.status}，无法发送消息")
        return conv

    async def list_conversations(
        self,
        student_id: Optional[str] = None,
        scene: Optional[str] = None,
        status: str = "active",
        page: int = 1,
        page_size: int = 20,
        scope: str = "general",
    ) -> tuple[list[Conversation], int]:
        """会话列表（分页），管理后台可查看所有学生的会话"""
        base = select(Conversation).options(noload(Conversation.messages)).where(
            Conversation.deleted_at.is_(None),
            Conversation.status == status,
        )
        if self.student_id is not None:
            student_id = self.student_id
        if student_id is not None:
            base = base.where(Conversation.student_id == student_id)
        point = Conversation.context["lesson_point"].astext
        if scope == "lesson":
            base = base.where(point.is_not(None))
            if self.student_id is not None:
                if not self.is_student:
                    return [], 0
                from application.services.lessons import visible_threads
                base = base.where(await visible_threads(self.db, self.student_id))
        elif scope == "general":
            base = base.where(point.is_(None))
        else:
            raise ValidationError("无效的会话类型")
        if scene:
            base = base.where(Conversation.scene == scene)

        # total
        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.db.execute(count_stmt)).scalar() or 0

        # items
        items_stmt = (
            base.order_by(Conversation.updated_at.desc(), Conversation.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        result = await self.db.execute(items_stmt)
        return list(result.scalars().all()), total

    async def update_conversation(
        self,
        conversation_id: str,
        **kwargs,
    ) -> Conversation:
        """更新会话字段"""
        conv = await self.get_conversation(conversation_id)
        for k, v in kwargs.items():
            if hasattr(conv, k):
                setattr(conv, k, v)
        await self.db.flush()
        await self.db.refresh(conv)
        logger.info(
            "conversation_updated",
            conversation_id=conversation_id,
            fields=list(kwargs.keys()),
        )
        return conv

    async def archive_conversation(self, conversation_id: str) -> Conversation:
        """归档会话"""
        return await self.update_conversation(conversation_id, status="archived")

    async def soft_delete_conversation(self, conversation_id: str) -> Conversation:
        """软删除会话"""
        conv = await self.get_conversation(conversation_id)
        conv.deleted_at = datetime.now(timezone.utc)
        await self.db.flush()
        await forget_conversation(self.db, conv)
        await self.db.refresh(conv)
        logger.info("conversation_soft_deleted", conversation_id=conversation_id)
        return conv

    # ── 消息 ──────────────────────────────────────────

    async def list_messages(
        self,
        conversation_id: str,
        page: int = 1,
        page_size: int = 50,
    ) -> tuple[list[Message], int]:
        """会话消息列表（分页，按时间正序）"""
        # 确认会话存在
        await self.get_conversation(conversation_id)

        base = select(Message).where(Message.conversation_id == conversation_id)

        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.db.execute(count_stmt)).scalar() or 0

        items_stmt = (
            base.order_by(Message.turn_seq.asc().nulls_first(),
                          case((Message.turn_seq.is_not(None) & (Message.role == "assistant"), 1), else_=0),
                          Message.created_at.asc(), Message.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        result = await self.db.execute(items_stmt)
        return list(result.scalars().all()), total

    async def _record_turn(self, conversation_id: str, content: str):
        # Recheck scope when publishing, not only before waiting on the gateway.
        stmt = update(Conversation).where(
            Conversation.id == conversation_id, Conversation.status == "active",
            Conversation.deleted_at.is_(None),
        )
        if self.student_id is not None:
            stmt = stmt.where(Conversation.student_id == self.student_id)
        changed = await self.db.scalar(stmt.values(
            message_count=Conversation.message_count + 2,
            last_turn_seq=Conversation.last_turn_seq + 1,
            last_message_at=datetime.now(timezone.utc),
            title=case(
                ((Conversation.message_count == 0) & (func.coalesce(Conversation.title, "") == ""), content[:50]),
                else_=Conversation.title,
            ),
        ).returning(Conversation.last_turn_seq))
        if changed is None:
            raise ConflictError("会话已变更，无法保存回复，请刷新后重试")
        return changed

    async def _publish_pair(self, question, answer, subject, epoch):
        seq = await self._record_turn(question.conversation_id, question.content)
        question.turn_seq = answer.turn_seq = seq
        self.db.add_all([question, answer])
        await self.db.flush()
        if subject and not (answer.metadata_ or {}).get("local_query"):
            await project_turn(self.db, self.student_id, subject, epoch, question, answer)

    async def send_message(
        self,
        conversation_id: str,
        content: str,
        user_metadata: dict | None = None,
        response_language: str | None = None,
    ) -> tuple[Message, Message]:
        """
        发送用户消息 → 调用 LLM → 返回 (user_msg, assistant_msg)

        同步接口在回复完整后返回，供语音合成使用。
        """
        conv = await self.require_active(conversation_id)

        # 1. 准备用户消息，等模型成功后再一起入库
        user_msg = Message(
            id=str(generate_uuid7()),
            conversation_id=conversation_id,
            role="user",
            content=content,
            metadata_=user_metadata or {"message_type": "text"},
        )
        # 2. 调用 LLM 获取回复
        subject = self._subject(conv)
        epoch = await capture_epoch(self.db, self.student_id) if subject else None
        ai_reply = await self._call_llm(conv, content, response_language=response_language)

        # 3. 保存 AI 回复
        assistant_msg = Message(
            id=str(generate_uuid7()),
            conversation_id=conversation_id,
            role="assistant",
            content=ai_reply["content"],
            token_count=ai_reply.get("token_count"),
            model_name=ai_reply.get("model_name"),
            metadata_={"message_type": "text", "tts_status": "skipped", **ai_reply.get("metadata", {})},
        )
        await self._publish_pair(user_msg, assistant_msg, subject, epoch)

        logger.info(
            "message_sent",
            conversation_id=conversation_id,
            user_msg_id=str(user_msg.id),
            assistant_msg_id=str(assistant_msg.id),
            token_count=ai_reply.get("token_count"),
        )
        return user_msg, assistant_msg

    async def _local_review(self, conv, content):
        from application.services.agent_pilot import execute_pilot
        from application.services.review_coach import review_intent
        from application.services import practice_review

        if not self.is_student or not self.student_id:
            return None

        if self.lesson_context:
            return None
        scope = practice_review.scope_for(content, TutorContext.from_stored(conv.context).get("subject"))
        if scope:
            if not scope.subject:
                return ProgressAnswer("请指定练习学科，例如“我本周的数学练习情况”。", "missing_subject", 0)
            tool = "practice_submissions" if scope.records_only else "my_practice"
            return await execute_pilot(self.db, self.student_id, conv.id, content,
                                       tool, None, None, practice_scope=scope)

        if review_intent(content):
            subject = self._subject(conv)
            if not subject:
                return ProgressAnswer("请在学科对话中提问，或告诉我想复习的章节。", "missing_subject", 0)
            return await execute_pilot(self.db, self.student_id, conv.id, content, "review_plan",
                                       None, None, subject=subject)
        return None

    async def _pilot_reply(self, conv, content, resolved, llm):
        from application.services.agent_pilot import execute_pilot, pilot_intent

        if not self.is_student:
            return None
        if self.lesson_context:
            return None
        tool = pilot_intent(content, self.student_id)
        if not tool:
            return None
        if tool == "unsupported_progress_scope":
            return "暂不支持按时间范围统计任务进度，目前只能查询全部自主学习任务的完成情况。"
        result = await execute_pilot(self.db, self.student_id, conv.id, content, tool, resolved, llm)
        return result.text

    async def _call_llm(
        self,
        conv: Conversation,
        user_content: str,
        response_language: str | None = None,
    ) -> dict:
        """
        调用 LLM：构建 system prompt → 加载历史消息 → 调用 LLMClient

        流程：
        1. 根据 scene 从模型管理获取配置（fallback 到 __default__）
        2. 根据 scene 构建 system prompt
        3. 加载最近 N 条历史消息作为上下文
        4. 调用 LLMClient.chat() 获取回复
        """
        from infrastructure.external.llm_client import LLMClient, ModelCallError
        from application.services.model_config_service import ModelConfigService
        from config import get_settings
        from shared.exceptions import BusinessError

        review = await self._local_review(conv, user_content)
        if review is not None:
            return {"content": review.text, "token_count": None, "model_name": None,
                    "metadata": review.local_metadata()}
        resolved = await ModelConfigService(self.db, get_settings()).resolve_model("tutor_chat")

        history = await self._load_history(conv.id, extended=bool(self._subject(conv)))
        reader = self._memory_reader(conv, resolved)

        llm = LLMClient.from_config(resolved)
        try:
            progress = await self._pilot_reply(conv, user_content, resolved, llm)
            if progress is not None:
                return {"content": progress, "token_count": None, "model_name": resolved.model_name}
            system_prompt, teaching = await self._turn_prompt(conv, user_content, resolved, response_language)
            result = await llm.chat(
                user_content=user_content,
                system_prompt=system_prompt,
                memory_reader=reader,
                history=history,
                temperature=resolved.temperature,
                max_tokens=resolved.max_tokens,
            )
            if response_language == "zh-CN" and _needs_chinese_retry(result.content):
                logger.warning(
                    "llm_response_language_retry",
                    conversation_id=str(conv.id),
                    requested_language=response_language,
                    first_model=result.model_name,
                )
                retry_prompt = (
                    f"{system_prompt}\n\n"
                    "强制要求：上一轮回答没有满足中文输出要求。"
                    "现在请重新回答学生刚才的问题，只能使用简体中文，不要输出英文句子，"
                    "不要解释规则，不要提到语音识别错误。"
                )
                result = await llm.chat(
                    user_content=user_content,
                    system_prompt=retry_prompt,
                    memory_reader=reader,
                    history=history,
                    temperature=0.2,
                    max_tokens=resolved.max_tokens,
                )

            logger.info(
                "llm_call_completed",
                conversation_id=str(conv.id),
                scene=conv.scene,
                model=result.model_name,
                total_tokens=result.total_tokens,
            )

            return {
                "content": result.content,
                "token_count": result.total_tokens,
                "model_name": result.model_name,
                "metadata": teaching,
            }

        except ModelCallError as exc:
            if exc.category == "context":
                raise ValidationError(str(exc)) from None
            raise BusinessError("抱歉，AI 暂时无法响应，请稍后再试。", status_code=502) from None
        finally:
            await llm.close()

    async def _turn_prompt(self, conv, content, model, language=None):
        section, meta = "", {}
        if self.is_student:
            section, meta = await teaching_releases.resolve(self.db, self.student_id, conv, content, model)
        return self._build_system_prompt(conv, content, language, section + self.lesson_context), meta

    def _build_system_prompt(
        self,
        conv: Conversation,
        user_content: str | None = None,
        response_language: str | None = None,
        teaching: str = "",
    ) -> str:
        """根据会话场景构建 system prompt"""
        # 基础人设
        base = (
            "你是「知趣课堂」的AI辅导老师，专注于帮助中小学生课后学习。"
            "你的回答应当准确、易懂、有耐心。"
            "如果不确定答案，请诚实说明，不要编造内容。"
        )

        # 场景特化指令
        scene_prompts = {
            "general": "学生正在自由提问，你可以回答学习相关的各类问题。",
            "free_chat": "学生正在自由提问，你可以回答学习相关的各类问题。",
            "homework_help": (
                "学生正在寻求作业帮助。请引导学生思考，不要直接给出完整答案。"
                "先帮助学生理解题目，提示解题思路，再逐步引导。"
            ),
            "review": (
                "学生正在复习。请帮助学生梳理知识要点，"
                "总结关键概念，必要时用结构化方式呈现。"
            ),
            "quiz": (
                "学生正在做测验或练习。请关注解题过程和错误原因，"
                "帮助学生理解关键步骤，而不是只给结论。"
            ),
            "exploration": (
                "学生正在进行知识探索。请用清晰的例子解释概念，"
                "适当拓展相关知识，但保持回答贴合学生问题。"
            ),
            "concept_explain": (
                "学生需要概念讲解。请用简洁易懂的语言解释概念，"
                "适当举例说明，必要时类比生活场景帮助理解。"
            ),
            "review_guide": (
                "学生正在复习。请帮助学生梳理知识要点，"
                "总结关键概念，必要时用思维导图式的结构化方式呈现。"
            ),
            "error_analysis": (
                "学生遇到了做错的题目。请分析错误原因，"
                "找出知识盲点，给出正确的解题思路和方法。"
            ),
        }

        scene_instruction = scene_prompts.get(conv.scene, scene_prompts["free_chat"])

        # 上下文信息（如果有）
        ctx_parts = []
        hints = TutorContext.from_stored(conv.context)
        if hints.get("student_grade"):
            ctx_parts.append(f"学生年级：{hints['student_grade']}")
        if hints.get("difficulty"):
            ctx_parts.append(f"难度偏好：{hints['difficulty']}/5")

        ctx_str = "；".join(ctx_parts)
        context_line = f"\n学生信息：{ctx_str}" if ctx_str else ""

        return (
            f"{base}\n{scene_instruction}{context_line}{teaching}"
            f"{_language_instruction(user_content, response_language)}"
        )

    async def _load_history(
        self, conversation_id: str, *, extended: bool = False
    ) -> list:
        """加载最近 N 条历史消息，转为 ChatMessage 列表"""
        from infrastructure.external.llm_client import ChatMessage

        fallback = "抱歉，AI 暂时无法响应，请稍后再试。"
        # Keep local academic evidence and its question out of later gateway calls.
        local_turns = select(Message.turn_seq).where(
            Message.conversation_id == conversation_id, Message.turn_seq.is_not(None),
            Message.role == "assistant", Message.metadata_["local_query"].astext == "true",
        ).correlate(None)
        stmt = select(Message.role, Message.content, Message.turn_seq).where(
            Message.conversation_id == conversation_id,
            Message.turn_seq.is_(None) | Message.turn_seq.not_in(local_turns),
        )
        if extended:
            stmt = stmt.join(Conversation).where(
                Conversation.student_id == self.student_id, Conversation.deleted_at.is_(None),
            )
        else:
            stmt = stmt.where((Message.role != "assistant") | (Message.content != fallback))
        if extended:
            stmt = stmt.order_by(Message.turn_seq.desc().nulls_last(),
                                 case((Message.turn_seq.is_not(None) & (Message.role == "assistant"), 0), else_=1))
        result = await self.db.execute(stmt.order_by(
            Message.created_at.desc(), Message.id.desc()
        ).limit(40 if extended else 20))
        messages = result.all()
        if extended:
            # Same conversation only. Never truncate a pair or bridge a failed answer.
            pairs = []
            for answer, question in zip(messages, messages[1:]):
                if (answer.role != "assistant" or question.role != "user" or answer.content == fallback
                        or answer.turn_seq != question.turn_seq):
                    continue
                # Never replay an old preference request (or a model's promise to
                # remember it) as a substitute for a currently confirmed setting.
                if preference(question.content):
                    continue
                pairs.extend((answer, question))
            messages = pairs
        messages.reverse()  # 时间正序

        return [
            ChatMessage(role=msg.role, content=msg.content, turn_seq=msg.turn_seq)
            for msg in messages
            if msg.role in ("user", "assistant")
        ]

    async def get_message(self, message_id: str) -> Message:
        """获取单条消息"""
        stmt = select(Message).join(Conversation, Message.conversation_id == Conversation.id).where(
            Message.id == message_id, Conversation.deleted_at.is_(None),
        )
        if self.student_id is not None:
            stmt = stmt.where(Conversation.student_id == self.student_id)
        result = await self.db.execute(stmt)
        msg = result.scalar_one_or_none()
        if not msg:
            raise NotFoundError("message", message_id)
        return msg

    # ── 路由适配器 ────────────────────────────────────

    async def send_and_reply(
        self,
        conversation_id: str,
        content: str,
        role: str = "user",
        user_metadata: dict | None = None,
        response_language: str | None = None,
    ) -> tuple[Message, Message]:
        """send_message 的路由适配别名"""
        return await self.send_message(
            conversation_id,
            content,
            user_metadata=user_metadata,
            response_language=response_language,
        )

    async def send_and_reply_stream(
        self, conversation_id: str, content: str, role: str = "user", *, admin: bool = False, claim=None,
        input_source: str = "text",
    ):
        import json

        from application.services.model_config_service import ModelConfigService
        from config import get_settings
        from infrastructure.external.llm_client import LLMClient, ModelCallError
        from shared.logging import report_trace_event

        conv = await self.require_active(conversation_id)
        subject = self._subject(conv)
        epoch = await capture_epoch(self.db, self.student_id) if subject else None
        llm = None
        model_name = None
        full_content = []
        reply_meta = {}
        token_count = 0
        try:
            local = await self._local_review(conv, content)
            progress = local.text if local else None
            if local:
                reply_meta = local.local_metadata()
            if progress is None:
                history = await self._load_history(conv.id, extended=bool(subject))
                resolved = await ModelConfigService(self.db, get_settings()).resolve_model("tutor_chat")
                reader = self._memory_reader(conv, resolved)
                model_name = resolved.model_name
                llm = LLMClient.from_config(resolved)
                progress = await self._pilot_reply(conv, content, resolved, llm)
            if progress is not None:
                full_content.append(progress)
                token_count = None
            else:
                prompt, reply_meta = await self._turn_prompt(conv, content, resolved)
                async for chunk in llm.chat_stream(
                    user_content=content,
                    system_prompt=prompt,
                    memory_reader=reader,
                    history=history,
                    temperature=resolved.temperature,
                    max_tokens=resolved.max_tokens,
                ):
                    if chunk.usage:
                        token_count = chunk.usage[2]
                    if chunk.delta:
                        full_content.append(chunk.delta)
                        payload = json.dumps({"content": chunk.delta}, ensure_ascii=False)
                        yield f"data: {payload}\n\n"
        except Exception as exc:
            await self.db.rollback()
            if claim:
                await claim.release(self.db)
            reason = str(exc) if isinstance(exc, ModelCallError) else "模型配置解析失败，请检查场景绑定及供应商"
            report_trace_event(
                level="error", message="tutor_stream_failed",
                meta={"conversationId": conversation_id, "exceptionType": type(exc).__name__,
                      "reason": reason},
            )
            error = ({"error": reason} if admin or (isinstance(exc, ModelCallError) and exc.category == "context") else
                     {"error" if claim else "content": "抱歉，AI 暂时无法响应，请稍后再试。"})
            yield f"data: {json.dumps(error, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
            return
        finally:
            if llm:
                await llm.close()

        # Only persist complete turns. The current input is appended once by LLMClient.
        question = Message(id=str(generate_uuid7()), conversation_id=conversation_id,
                           role="user", content=content, metadata_={"input_source": input_source})
        answer = Message(id=str(generate_uuid7()), conversation_id=conversation_id,
                         role="assistant", content="".join(full_content),
                         token_count=token_count, model_name=model_name, metadata_=reply_meta)
        try:
            await self._publish_pair(question, answer, subject, epoch)
            if claim:
                await claim.complete(self.db, question, answer)
            await self.db.commit()
        except Exception as exc:
            await self.db.rollback()
            if claim:
                await claim.release(self.db)
            report_trace_event(level="error", message="stream_db_save_failed",
                               meta={"conversationId": conversation_id, "exceptionType": type(exc).__name__})
            payload = {"error" if admin or claim else "content": "会话保存失败，请刷新后重试"}
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
        else:
            # A pilot reply is a single complete event, so commit its run and messages first.
            if progress is not None:
                yield "data: " + json.dumps({"content": progress}, ensure_ascii=False) + "\n\n"
        yield "data: [DONE]\n\n"

    async def add_feedback(
        self, *, message_id, data,
    ) -> dict:
        """消息反馈 — MVP stub，将反馈记录到日志"""
        msg = await self.get_message(str(message_id))
        rating = getattr(data, "rating", None)
        comment = getattr(data, "comment", None)
        logger.info(
            "message_feedback",
            message_id=str(message_id),
            rating=rating,
            comment=comment,
        )
        return {
            "message_id": str(msg.id),
            "rating": rating,
            "comment": comment,
            "status": "recorded",
        }
