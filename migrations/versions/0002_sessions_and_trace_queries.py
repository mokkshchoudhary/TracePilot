"""Milestone 2 trace/session query support."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "projects",
        sa.Column("is_demo", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("api_keys", sa.Column("name", sa.String(64), nullable=True))
    op.add_column("traces", sa.Column("session_id", sa.String(128), nullable=True))
    op.add_column(
        "traces", sa.Column("span_count", sa.Integer(), server_default=sa.text("0"), nullable=False)
    )
    op.execute(
        "UPDATE traces SET span_count = (SELECT count(*) FROM spans "
        "WHERE spans.project_id=traces.project_id "
        "AND spans.trace_id=traces.trace_id)"
    )
    op.alter_column("traces", "span_count", server_default=None)
    op.add_column(
        "traces",
        sa.Column(
            "duration_ms",
            sa.Float(),
            sa.Computed("extract(epoch from (ended_at - started_at)) * 1000", persisted=True),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_traces_project_environment_started_trace",
        "traces",
        ["project_id", "environment", sa.text("started_at DESC"), sa.text("trace_id DESC")],
    )
    op.create_index(
        "ix_traces_project_status_started_trace",
        "traces",
        ["project_id", "status", sa.text("started_at DESC"), sa.text("trace_id DESC")],
    )
    op.create_index(
        "ix_traces_project_session_started",
        "traces",
        ["project_id", "session_id", "started_at"],
        postgresql_where=sa.text("session_id IS NOT NULL"),
    )
    op.create_index(
        "ix_spans_project_model",
        "spans",
        ["project_id", "model"],
        postgresql_where=sa.text("model IS NOT NULL"),
    )
    op.create_index("ix_spans_project_name", "spans", ["project_id", "name"])


def downgrade():
    op.drop_index("ix_spans_project_name", table_name="spans")
    op.drop_index("ix_spans_project_model", table_name="spans")
    op.drop_index("ix_traces_project_session_started", table_name="traces")
    op.drop_index("ix_traces_project_status_started_trace", table_name="traces")
    op.drop_index("ix_traces_project_environment_started_trace", table_name="traces")
    op.drop_column("traces", "duration_ms")
    op.drop_column("traces", "span_count")
    op.drop_column("traces", "session_id")
    op.drop_column("api_keys", "name")
    op.drop_column("projects", "is_demo")
