"""Confirmed student settings only. Do not store prompts or transcripts here."""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, generate_uuid7


class MemorySettings(Base):
    __tablename__ = "memory_settings"

    student_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="CASCADE"),
                                            primary_key=True)
    enabled: Mapped[bool] = mapped_column(default=False)
    epoch: Mapped[int] = mapped_column(default=0)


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
