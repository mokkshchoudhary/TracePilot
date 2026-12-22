"""Initial project, key, trace and span schema."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "projects",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "api_keys",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("key_digest", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "traces",
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("trace_id", sa.String(32), primary_key=True),
        sa.Column("environment", sa.String(32), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("payload_digest", sa.String(64), nullable=False),
        sa.UniqueConstraint("project_id", "trace_id"),
        sa.CheckConstraint(
            "trace_id ~ '^[0-9a-f]{32}$' AND trace_id !~ '^0+$'", name="ck_trace_id"
        ),
        sa.CheckConstraint("status IN ('ok','error')", name="ck_trace_status"),
        sa.CheckConstraint("ended_at >= started_at", name="ck_trace_time"),
    )
    op.create_index(
        "ix_traces_project_started_trace",
        "traces",
        ["project_id", sa.text("started_at DESC"), sa.text("trace_id DESC")],
    )
    op.create_table(
        "spans",
        sa.Column("project_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("trace_id", sa.String(32), primary_key=True),
        sa.Column("span_id", sa.String(16), primary_key=True),
        sa.Column("parent_span_id", sa.String(16)),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("model", sa.String(128)),
        sa.Column("input_tokens", sa.Integer()),
        sa.Column("output_tokens", sa.Integer()),
        sa.Column("error_type", sa.String(64)),
        sa.ForeignKeyConstraint(
            ["project_id", "trace_id"], ["traces.project_id", "traces.trace_id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint("project_id", "trace_id", "span_id"),
        sa.CheckConstraint("span_id ~ '^[0-9a-f]{16}$' AND span_id !~ '^0+$'", name="ck_span_id"),
        sa.CheckConstraint(
            "parent_span_id IS NULL OR (parent_span_id ~ '^[0-9a-f]{16}$' "
            "AND parent_span_id !~ '^0+$')",
            name="ck_span_parent_id",
        ),
        sa.CheckConstraint("status IN ('ok','error')", name="ck_span_status"),
        sa.CheckConstraint("kind IN ('internal','tool','retrieval','llm')", name="ck_span_kind"),
        sa.CheckConstraint("ended_at >= started_at", name="ck_span_time"),
        sa.CheckConstraint("input_tokens IS NULL OR input_tokens >= 0", name="ck_input_tokens"),
        sa.CheckConstraint("output_tokens IS NULL OR output_tokens >= 0", name="ck_output_tokens"),
    )


def downgrade():
    op.drop_table("spans")
    op.drop_index("ix_traces_project_started_trace", table_name="traces")
    op.drop_table("traces")
    op.drop_table("api_keys")
    op.drop_table("projects")
