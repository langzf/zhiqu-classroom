"""Explicit, subject-scoped teaching preferences. No existing messages are imported."""
from alembic import op
import sqlalchemy as sa

revision = "f42a9bcde104"
down_revision = "e3bf43c49a57"


def upgrade():
    op.create_table(
        "memory_settings",
        sa.Column("student_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("epoch", sa.Integer(), nullable=False),
    )
    op.create_table(
        "student_memories",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("student_id", sa.UUID(), sa.ForeignKey("memory_settings.student_id", ondelete="CASCADE"), nullable=False),
        sa.Column("subject", sa.String(16), nullable=False),
        sa.Column("key", sa.String(24), nullable=False),
        sa.Column("value", sa.String(32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("student_id", "subject", "key", name="uq_memory_slot"),
    )
    op.create_index("ix_memory_expiry", "student_memories", ["expires_at"])


def downgrade():
    op.drop_table("student_memories")
    op.drop_table("memory_settings")
