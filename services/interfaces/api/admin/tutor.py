"""管理后台 - AI 导师管理路由"""

from typing import AsyncGenerator, Literal
from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from sqlalchemy import select

from application.services.agent_delivery import agent_lifespan
from application.services import teaching_releases
from interfaces.schemas.teaching import TeachingPreview, TeachingRelease
from infrastructure.persistence.models.agent import AgentRun
from shared.response import ok, paged
from interfaces.schemas.tutor import (
    ConversationCreate,
    ConversationOut,
    ConversationUpdate,
    MessageOut,
    MessageSend,
    FeedbackCreate,
)
from interfaces.api.deps import AdminUser, AdminTutorSvc as TutorSvc, DbSession

router = APIRouter(prefix="/api/v1/admin/tutor", tags=["admin-tutor"], lifespan=agent_lifespan)


@router.get("/skills", summary="已审核教学技能与发布历史")
async def teaching_overview(db: DbSession, user: AdminUser):
    return ok(await teaching_releases.overview(db))


@router.post("/skills/preview", summary="本地试匹配，不调用模型")
async def preview_skills(data: TeachingPreview, user: AdminUser):
    return ok(teaching_releases.preview(data))


@router.post("/skills/releases", summary="审核发布、停用或回退教学技能")
async def release_skills(data: TeachingRelease, db: DbSession, user: AdminUser):
    return ok(await teaching_releases.release(db, user.sub, data))


@router.get("/runs", summary="查询只读工具的执行和日志投递状态")
async def list_runs(db: DbSession, user: AdminUser, trace_id: str | None = None,
                    limit: int = Query(20, ge=1, le=100)):
    stmt = select(
        AgentRun.id, AgentRun.trace_id, AgentRun.tool, AgentRun.status, AgentRun.outcome,
        AgentRun.turns, AgentRun.duration_ms, AgentRun.created_at, AgentRun.finished_at,
        AgentRun.delivery, AgentRun.attempts, AgentRun.retry_at,
    )
    if trace_id:
        stmt = stmt.where(AgentRun.trace_id == trace_id)
    rows = await db.execute(stmt.order_by(AgentRun.created_at.desc()).limit(limit))
    return ok([dict(row) for row in rows.mappings()])


@router.post("/conversations", summary="创建会话")
async def create_conversation(
    data: ConversationCreate,
    user: AdminUser,
    svc: TutorSvc,
):
    conv = await svc.create_conversation(
        student_id=user.sub,
        scene=data.scene,
        title=data.title,
        context=data.context,
    )
    return ok(ConversationOut.model_validate(conv))


@router.get("/conversations", summary="会话列表")
async def list_conversations(
    user: AdminUser,
    svc: TutorSvc,
    scene: str | None = None,
    scope: Literal["general", "lesson"] = "general",
    student_id: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    items, total = await svc.list_conversations(
        scope=scope,
        scene=scene,
        student_id=student_id,
        page=page,
        page_size=page_size,
    )
    return paged([ConversationOut.model_validate(c) for c in items], total, page, page_size)


@router.get("/conversations/{conv_id}", summary="会话详情")
async def get_conversation(conv_id: str, user: AdminUser, svc: TutorSvc):
    conv = await svc.get_conversation(conv_id)
    return ok(ConversationOut.model_validate(conv))


@router.patch("/conversations/{conv_id}", summary="更新会话")
async def update_conversation(
    conv_id: str,
    data: ConversationUpdate,
    user: AdminUser,
    svc: TutorSvc,
):
    conv = await svc.update_conversation(conv_id, **data.model_dump(exclude_unset=True))
    return ok(ConversationOut.model_validate(conv))


@router.delete("/conversations/{conv_id}", summary="删除会话（软删除）")
async def delete_conversation(conv_id: str, user: AdminUser, svc: TutorSvc):
    await svc.soft_delete_conversation(conv_id)
    return ok(None)


@router.get("/conversations/{conv_id}/messages", summary="消息列表")
async def list_messages(
    conv_id: str,
    user: AdminUser,
    svc: TutorSvc,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    items, total = await svc.list_messages(conv_id, page=page, page_size=page_size)
    return paged([MessageOut.model_validate(m) for m in items], total, page, page_size)


@router.post("/conversations/{conv_id}/messages", summary="发送消息（SSE 流式回复）")
async def send_message(
    conv_id: str,
    data: MessageSend,
    user: AdminUser,
    svc: TutorSvc,
):
    """
    发送消息并以 SSE 流式返回 AI 回复。

    前端通过检查 content-type: text/event-stream 判断为流式，
    逐 chunk 解析 data: {"content": "..."} 事件，
    收到 data: [DONE] 后结束。
    """

    await svc.require_active(conv_id)

    async def event_generator() -> AsyncGenerator[str, None]:
        async for chunk in svc.send_and_reply_stream(conv_id, data.content, admin=True):
            yield chunk

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/messages/{message_id}/feedback", summary="消息反馈")
async def add_feedback(
    message_id: str,
    data: FeedbackCreate,
    user: AdminUser,
    svc: TutorSvc,
):
    feedback = await svc.add_feedback(message_id=message_id, data=data)
    return ok(feedback)
