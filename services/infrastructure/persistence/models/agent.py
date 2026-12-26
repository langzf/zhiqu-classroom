"""No prompts, transcripts, tool arguments or credentials in the run journal."""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, generate_uuid7


class AgentVersion(Base):
    """Append-only releases; the latest version also records disable/rollback."""
    __tablename__ = "agent_versions"
    agent_key: Mapped[str] = mapped_column(String(32), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    action: Mapped[str] = mapped_column(String(12))
    source_version: Mapped[int | None]
    manifest: Mapped[dict] = mapped_column(JSONB)
    checksum: Mapped[str] = mapped_column(String(64))
    approved_by: Mapped[str] = mapped_column(UUID(as_uuid=False))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentRun(Base):
    __tablename__ = "agent_runs"
    __table_args__ = (
        Index("ix_agent_trace", "trace_id"),
        Index("ix_agent_delivery", "delivery", "retry_at"),
        Index("uq_agent_active", "conversation_id", unique=True, postgresql_where=text("status = 'running'")),
    )
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=generate_uuid7)
    conversation_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("conversations.id", ondelete="CASCADE"))
    subject_id: Mapped[str] = mapped_column(UUID(as_uuid=False))
    trace_id: Mapped[str] = mapped_column(String(128))
    tool: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24), default="running")
    outcome: Mapped[str | None] = mapped_column(String(80))
    turns: Mapped[int] = mapped_column(default=0)
    duration_ms: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivery: Mapped[str] = mapped_column(String(16), default="idle")
    attempts: Mapped[int] = mapped_column(default=0)
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
