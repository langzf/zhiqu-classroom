"""Deduplicate one user action across network retries without keeping audio or text here."""
from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from infrastructure.persistence.models.tutor import Message, TutorRequest
from shared.exceptions import ConflictError


@dataclass(frozen=True)
class SendClaim:
    conversation_id: str
    student_id: str
    key: str
    owner: str

    def scope(self):
        return (
            TutorRequest.conversation_id == self.conversation_id,
            TutorRequest.student_id == self.student_id,
            TutorRequest.request_key == self.key,
        )

    async def complete(self, db, question: Message, answer: Message):
        changed = await db.scalar(
            update(TutorRequest).where(*self.scope(), TutorRequest.owner == self.owner,
                                       TutorRequest.answer_id.is_(None))
            .values(question_id=question.id, answer_id=answer.id)
            .returning(TutorRequest.owner)
        )
        if not changed:
            raise ConflictError("请求已由另一轮处理，请刷新会话")

    async def release(self, db):
        await db.rollback()
        await db.execute(update(TutorRequest).where(
            *self.scope(), TutorRequest.owner == self.owner, TutorRequest.answer_id.is_(None),
        ).values(expires_at=func.now()))
        await db.commit()


async def claim_send(db, conversation_id: str, student_id: str, key: str, kind: str, body: bytes):
    """Call only after require_active. A completed claim replays the existing message pair."""
    claim = SendClaim(conversation_id, student_id, key, str(uuid4()))
    digest = sha256(kind.encode() + b"\x00" + body).hexdigest()
    expiry = func.now() + timedelta(minutes=5)
    stmt = insert(TutorRequest).values(
        conversation_id=conversation_id, student_id=student_id, request_key=key,
        owner=claim.owner, digest=digest, expires_at=expiry,
    )
    owner = await db.scalar(stmt.on_conflict_do_update(
        index_elements=["conversation_id", "student_id", "request_key"],
        set_={"owner": claim.owner, "expires_at": expiry},
        where=(TutorRequest.answer_id.is_(None) & (TutorRequest.digest == digest)
               & (TutorRequest.expires_at <= func.now())),
    ).returning(TutorRequest.owner))
    if owner:
        await db.commit()
        return claim, None

    receipt = await db.scalar(select(TutorRequest).where(*claim.scope()).execution_options(populate_existing=True))
    if receipt is None or receipt.digest != digest:
        raise ConflictError("请求编号已用于不同内容")
    if not receipt.answer_id:
        raise ConflictError("消息仍在处理中，请稍后重试")
    pair = (await db.scalars(select(Message).where(
        Message.conversation_id == conversation_id,
        Message.id.in_([receipt.question_id, receipt.answer_id]),
    ))).all()
    by_id = {item.id: item for item in pair}
    if len(by_id) != 2:
        raise ConflictError("原消息已不可用，请刷新会话")
    return None, (by_id[receipt.question_id], by_id[receipt.answer_id])
