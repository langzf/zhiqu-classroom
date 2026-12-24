"""Idempotent student sends, including voice retries before transcription."""
from alembic import op
import sqlalchemy as sa

revision = "e3bf43c49a57"
down_revision = "e2a8d16fd029"


def upgrade():
    op.create_table(
        "tutor_requests",
        sa.Column("conversation_id", sa.UUID(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("student_id", sa.UUID(), primary_key=True),
        sa.Column("request_key", sa.String(96), primary_key=True),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("owner", sa.UUID(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("question_id", sa.UUID()),
        sa.Column("answer_id", sa.UUID()),
    )


def downgrade():
    op.drop_table("tutor_requests")
