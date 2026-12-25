"""Pair completed turns, add scoped summaries and optional preference suggestions."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "c71f04e8b812"
down_revision = "f42a9bcde104"


def upgrade():
    op.add_column("conversations", sa.Column("last_turn_seq", sa.Integer(), server_default="0", nullable=False))
    op.add_column("messages", sa.Column("turn_seq", sa.Integer()))
    # Ambiguous legacy conversations can still be read by timestamp, never guess pairs.
    op.execute("""
        WITH ordered AS (
          SELECT id, conversation_id, role,
            row_number() OVER (PARTITION BY conversation_id ORDER BY created_at, id) AS pos
          FROM messages
        ), valid AS (
          SELECT conversation_id FROM ordered GROUP BY conversation_id
          HAVING count(*) % 2 = 0 AND bool_and(
            CASE WHEN pos % 2 = 1 THEN role = 'user' ELSE role = 'assistant' END)
        )
        UPDATE messages m SET turn_seq = (o.pos + 1) / 2
        FROM ordered o JOIN valid USING (conversation_id) WHERE m.id = o.id
    """)
    op.execute("""
        UPDATE conversations c SET last_turn_seq = seq.n
        FROM (SELECT conversation_id, max(turn_seq) n FROM messages
              WHERE turn_seq IS NOT NULL GROUP BY conversation_id) seq
        WHERE c.id = seq.conversation_id
    """)
    op.create_index("uq_turn_role", "messages", ["conversation_id", "turn_seq", "role"], unique=True)
    op.add_column("memory_settings", sa.Column("suggestions", sa.Boolean(), nullable=False, server_default="false"))
    op.add_column("student_memories", sa.Column("source_id", sa.UUID(), sa.ForeignKey("messages.id", ondelete="CASCADE")))
    op.create_table(
        "memory_candidates",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("student_id", sa.UUID(), sa.ForeignKey("memory_settings.student_id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_id", sa.UUID(), sa.ForeignKey("messages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("subject", sa.String(16), nullable=False),
        sa.Column("key", sa.String(24), nullable=False),
        sa.Column("value", sa.String(32), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("student_id", "subject", "key", name="uq_candidate_slot"),
    )
    op.create_index("ix_candidate_expiry", "memory_candidates", ["expires_at"])
    op.create_table(
        "conversation_summaries",
        sa.Column("conversation_id", sa.UUID(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("memory_epoch", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("covered_turn_seq", sa.Integer(), nullable=False),
        sa.Column("topics", JSONB(), nullable=False),
    )


def downgrade():
    op.drop_table("conversation_summaries")
    op.drop_table("memory_candidates")
    # An older reader cannot enforce deletion of source-linked preferences.
    op.execute("DELETE FROM student_memories WHERE source_id IS NOT NULL")
    op.drop_column("student_memories", "source_id")
    op.drop_column("memory_settings", "suggestions")
    op.drop_index("uq_turn_role", table_name="messages")
    op.drop_column("messages", "turn_seq")
    op.drop_column("conversations", "last_turn_seq")
