"""Make case source trace links project scoped and retention safe."""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.create_foreign_key(
        "fk_dataset_case_source_trace_project",
        "dataset_cases",
        "traces",
        ["project_id", "source_trace_id"],
        ["project_id", "trace_id"],
        ondelete="SET NULL (source_trace_id)",
    )


def downgrade():
    op.drop_constraint("fk_dataset_case_source_trace_project", "dataset_cases", type_="foreignkey")
