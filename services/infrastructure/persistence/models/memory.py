"""Confirmed student settings only. Do not store prompts or transcripts here."""
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, generate_uuid7


class MemorySettings(Base):
    __tablename__ = "memory_settings"

    student_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="CASCADE"),
                                            primary_key=True)
    enabled: Mapped[bool] = mapped_column(default=False)
    suggestions: Mapped[bool] = mapped_column(server_default="false")
    epoch: Mapped[int] = mapped_column(default=0)
    last_organized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MemoryJob(Base):
    """The original student message is the only input; never copy it into the queue."""
    __tablename__ = "memory_jobs"
    __table_args__ = (
        Index("ix_memory_jobs_due", "status", "next_attempt"),
        Index("ix_memory_jobs_owner", "student_id", "status", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    student_id: Mapped[str] = mapped_column(UUID(as_uuid=False),
                                            ForeignKey("memory_settings.student_id", ondelete="CASCADE"))
    source_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("messages.id", ondelete="CASCADE"),
                                           unique=True)
    epoch: Mapped[int]
    subject: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(12), server_default="pending")
    attempts: Mapped[int] = mapped_column(server_default="0")
    next_attempt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    trace_id: Mapped[str] = mapped_column(String(128))


class StudentMemory(Base):
    __tablename__ = "student_memories"
    __table_args__ = (
        UniqueConstraint("student_id", "subject", "key", name="uq_memory_slot"),
        Index("ix_memory_expiry", "expires_at"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=generate_uuid7)
    student_id: Mapped[str] = mapped_column(UUID(as_uuid=False),
                                            ForeignKey("memory_settings.student_id", ondelete="CASCADE"))
    subject: Mapped[str] = mapped_column(String(16))
    key: Mapped[str] = mapped_column(String(24))
    value: Mapped[str] = mapped_column(String(32))
    version: Mapped[int]
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("messages.id", ondelete="CASCADE"))


class MemoryCandidate(Base):
    __tablename__ = "memory_candidates"
    __table_args__ = (
        UniqueConstraint("student_id", "subject", "key", name="uq_candidate_slot"),
        Index("ix_candidate_expiry", "expires_at"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=generate_uuid7)
    student_id: Mapped[str] = mapped_column(UUID(as_uuid=False),
                                            ForeignKey("memory_settings.student_id", ondelete="CASCADE"))
    source_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("messages.id", ondelete="CASCADE"))
    subject: Mapped[str] = mapped_column(String(16))
    key: Mapped[str] = mapped_column(String(24))
    value: Mapped[str] = mapped_column(String(32))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ConversationSummary(Base):
    __tablename__ = "conversation_summaries"
    conversation_id: Mapped[str] = mapped_column(UUID(as_uuid=False),
        ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True)
    memory_epoch: Mapped[int]
    revision: Mapped[int]
    covered_turn_seq: Mapped[int]
    topics: Mapped[list] = mapped_column(JSONB)
    focus: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
