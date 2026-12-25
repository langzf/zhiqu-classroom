"""Validated semantic ordering of existing topic references only."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "d721a6ea71c1"
down_revision = "c71f04e8b812"


def upgrade():
    op.add_column("conversation_summaries", sa.Column("focus", JSONB()))


def downgrade():
    op.drop_column("conversation_summaries", "focus")
