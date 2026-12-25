"""Transactional job references for new student turns only."""
from alembic import op
import sqlalchemy as sa

revision = "e431d67ba099"
down_revision = "d721a6ea71c1"


def upgrade():
    op.add_column("memory_settings", sa.Column("last_organized_at", sa.DateTime(timezone=True)))
    op.create_table(
        "memory_jobs",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("student_id", sa.UUID(), sa.ForeignKey("memory_settings.student_id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("source_id", sa.UUID(), sa.ForeignKey("messages.id", ondelete="CASCADE"),
                  nullable=False, unique=True),
        sa.Column("epoch", sa.Integer(), nullable=False),
        sa.Column("subject", sa.String(16), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("trace_id", sa.String(128), nullable=False),
    )
    op.create_index("ix_memory_jobs_due", "memory_jobs", ["status", "next_attempt"])
    op.create_index("ix_memory_jobs_owner", "memory_jobs", ["student_id", "status", "id"])


def downgrade():
    op.drop_table("memory_jobs")
    op.drop_column("memory_settings", "last_organized_at")
