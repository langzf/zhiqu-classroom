"""Persist synthetic tool checks per configuration revision."""
from alembic import op
import sqlalchemy as sa

revision = "e130ca51b218"
down_revision = "d2c3b571e830"


def upgrade():
    op.create_table(
        "model_tool_checks",
        sa.Column("config_id", sa.UUID(), sa.ForeignKey("model_configs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("revision", sa.String(64), primary_key=True),
        sa.Column("scenario", sa.String(16), primary_key=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("model_tool_checks")
