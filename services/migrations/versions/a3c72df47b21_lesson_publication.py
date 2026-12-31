"""One published lesson per point; versions live in generated_resources."""

from alembic import op

revision = "a3c72df47b21"
down_revision = "f2b12e806da1"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE UNIQUE INDEX uq_published_lesson ON generated_resources (knowledge_point_id)
                  WHERE resource_type = 'explanation' AND content_json->>'schema_version' = '1'
                  AND content_json->>'lesson' IS NOT NULL AND content_json->>'state' = 'published'""")


def downgrade():
    op.drop_index("uq_published_lesson", table_name="generated_resources")
