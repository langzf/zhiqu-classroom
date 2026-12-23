"""Per-model chat protocol and transport settings."""

from alembic import op
import sqlalchemy as sa

revision = "d2c3b571e830"
down_revision = "a8d6e2f4c901"


def upgrade():
    op.add_column("model_configs", sa.Column("api_protocol", sa.String(32), nullable=False, server_default="chat_completions"))
    op.add_column("model_configs", sa.Column("stream_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("model_configs", sa.Column("timeout_seconds", sa.Integer(), nullable=False, server_default="60"))
    op.add_column("model_configs", sa.Column("max_retries", sa.Integer(), nullable=False, server_default="2"))
    op.create_check_constraint("ck_model_configs_protocol", "model_configs", "api_protocol IN ('chat_completions', 'responses')")


def downgrade():
    op.drop_constraint("ck_model_configs_protocol", "model_configs", type_="check")
    for column in ("max_retries", "timeout_seconds", "stream_enabled", "api_protocol"):
        op.drop_column("model_configs", column)
