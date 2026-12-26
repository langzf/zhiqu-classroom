"""Append-only teaching releases; no default publication."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "fa02e451e853"
down_revision = "e431d67ba099"


def upgrade():
    op.create_table(
        "agent_versions",
        sa.Column("agent_key", sa.String(32), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("action", sa.String(12), nullable=False),
        sa.Column("source_version", sa.Integer()),
        sa.Column("manifest", JSONB, nullable=False),
        sa.Column("checksum", sa.String(64), nullable=False),
        sa.Column("approved_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table("agent_versions")
