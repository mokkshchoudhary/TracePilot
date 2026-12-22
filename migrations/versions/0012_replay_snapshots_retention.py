"""Encrypted trace snapshots, replay records and project retention."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("traces", sa.Column("replay_of_trace_id", sa.String(32)))
    op.create_foreign_key(
        "fk_trace_replay_of_project",
        "traces",
        "traces",
        ["project_id", "replay_of_trace_id"],
        ["project_id", "trace_id"],
        ondelete="SET NULL (replay_of_trace_id)",
    )
    op.create_table(
        "project_snapshot_policies",
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("max_bytes", sa.Integer(), nullable=False, server_default="16384"),
        sa.Column("retention_days", sa.Integer(), nullable=False, server_default="7"),
        sa.Column(
            "redact_fields", postgresql.ARRAY(sa.String()), nullable=False, server_default="{}"
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("max_bytes BETWEEN 1 AND 65536", name="ck_snapshot_policy_bytes"),
        sa.CheckConstraint("retention_days BETWEEN 1 AND 30", name="ck_snapshot_policy_retention"),
    )
    op.create_table(
        "project_retention",
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("traces_days", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("snapshots_days", sa.Integer(), nullable=False, server_default="7"),
        sa.Column("run_results_days", sa.Integer(), nullable=False, server_default="90"),
        sa.Column("audit_days", sa.Integer(), nullable=False, server_default="365"),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("traces_days BETWEEN 1 AND 3650", name="ck_retention_traces_days"),
        sa.CheckConstraint("snapshots_days BETWEEN 1 AND 3650", name="ck_retention_snapshots_days"),
        sa.CheckConstraint("run_results_days BETWEEN 1 AND 3650", name="ck_retention_runs_days"),
        sa.CheckConstraint("audit_days BETWEEN 1 AND 3650", name="ck_retention_audit_days"),
    )
    op.create_table(
        "trace_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("trace_id", sa.String(32)),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "trace_id"],
            ["traces.project_id", "traces.trace_id"],
            ondelete="SET NULL (trace_id)",
        ),
    )
    op.create_index("ix_trace_snapshots_expiry", "trace_snapshots", ["expires_at"])
    op.create_table(
        "replays",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("original_trace_id", sa.String(32)),
        sa.Column("replay_trace_id", sa.String(32)),
        sa.Column("source_type", sa.String(16), nullable=False),
        sa.Column("source_id", sa.String(64)),
        sa.Column("candidate", postgresql.JSONB(), nullable=False),
        sa.Column("baseline", postgresql.JSONB()),
        sa.Column("outcome", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("blocked_tool_calls", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(16), nullable=False, server_default="succeeded"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "original_trace_id"],
            ["traces.project_id", "traces.trace_id"],
            ondelete="SET NULL (original_trace_id)",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "replay_trace_id"],
            ["traces.project_id", "traces.trace_id"],
            ondelete="SET NULL (replay_trace_id)",
        ),
        sa.CheckConstraint(
            "source_type IN ('case','snapshot','synthetic')", name="ck_replay_source_type"
        ),
    )
    op.create_index(
        "ix_replays_project_created", "replays", ["project_id", sa.text("created_at DESC")]
    )


def downgrade():
    op.drop_table("replays")
    op.drop_table("trace_snapshots")
    op.drop_table("project_retention")
    op.drop_table("project_snapshot_policies")
    op.drop_constraint("fk_trace_replay_of_project", "traces", type_="foreignkey")
    op.drop_column("traces", "replay_of_trace_id")
