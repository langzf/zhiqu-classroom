"""Short read-only runs and a durable delivery queue for terminal events."""
from alembic import op
import sqlalchemy as sa

revision = "e2a8d16fd029"
down_revision = "e130ca51b218"


def upgrade():
    op.create_table(
        "agent_runs",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("conversation_id", sa.UUID(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("subject_id", sa.UUID(), nullable=False),
        sa.Column("trace_id", sa.String(128), nullable=False),
        sa.Column("tool", sa.String(32), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("outcome", sa.String(80)),
        sa.Column("turns", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("delivery", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("retry_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_agent_trace", "agent_runs", ["trace_id"])
    op.create_index("ix_agent_delivery", "agent_runs", ["delivery", "retry_at"])
    op.create_index("uq_agent_active", "agent_runs", ["conversation_id"], unique=True,
                    postgresql_where=sa.text("status = 'running'"))


def downgrade():
    op.drop_table("agent_runs")
