"""Only new explicitly reviewed assignments qualify for server scoring."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "f2b12e806da1"
down_revision = "b81ac6f2ad30"


def upgrade():
    op.create_table(
        "reviewed_choices",
        sa.Column("task_id", sa.UUID(), sa.ForeignKey("learning_tasks.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("knowledge_point_id", sa.UUID(), nullable=False),
        sa.Column("approved_by", sa.UUID(), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("options", JSONB, nullable=False),
        sa.Column("correct_index", sa.Integer(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("selected_index", sa.Integer()),
        sa.CheckConstraint("jsonb_array_length(options) BETWEEN 2 AND 6"),
        sa.CheckConstraint("correct_index BETWEEN 0 AND jsonb_array_length(options) - 1"),
        sa.CheckConstraint("selected_index BETWEEN 0 AND jsonb_array_length(options) - 1"),
    )


def downgrade():
    # Dropping the answer keys would silently turn pending assignments into self-reports.
    op.execute("LOCK TABLE reviewed_choices IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM reviewed_choices)")):
        raise RuntimeError("Reviewed choices exist; keep this migration and disable verified practice instead")
    op.drop_table("reviewed_choices")
