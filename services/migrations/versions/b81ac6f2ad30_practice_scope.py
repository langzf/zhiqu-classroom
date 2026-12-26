"""Student-submitted timestamps only. Do not infer practice from historical status."""
from alembic import op
import sqlalchemy as sa

revision = "b81ac6f2ad30"
down_revision = "fa02e451e853"


def upgrade():
    op.add_column("student_profiles", sa.Column("time_zone", sa.String(64)))
    op.add_column("learning_tasks", sa.Column("submitted_at", sa.DateTime(timezone=True)))
    op.create_index("ix_lt_student_submitted", "learning_tasks", ["student_id", "submitted_at"])


def downgrade():
    op.drop_index("ix_lt_student_submitted", table_name="learning_tasks")
    op.drop_column("learning_tasks", "submitted_at")
    op.drop_column("student_profiles", "time_zone")
