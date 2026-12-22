"""Durable evaluation runs, item leases, results and review labels."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    uuid = postgresql.UUID(as_uuid=True)
    jsonb = postgresql.JSONB()
    op.create_table(
        "runs",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("project_id", uuid, nullable=False),
        sa.Column("snapshot_id", uuid, nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("config", jsonb, nullable=False),
        sa.Column("config_digest", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("total_cases", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("succeeded", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cancelled", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", uuid),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "project_id"],
            ["dataset_snapshots.id", "dataset_snapshots.project_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("project_id", "id", name="uq_run_project_id"),
        sa.CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled')", name="ck_run_status"
        ),
    )
    op.create_index(
        "ix_runs_project_created",
        "runs",
        ["project_id", sa.text("created_at DESC"), sa.text("id DESC")],
    )
    op.create_table(
        "run_items",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("project_id", uuid, nullable=False),
        sa.Column("run_id", uuid, nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("external_id", sa.String(128), nullable=False),
        sa.Column("content", jsonb, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="queued"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("dispatched_at", sa.DateTime(timezone=True)),
        sa.Column("lease_owner", sa.String(128)),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("output", jsonb),
        sa.Column("latency_ms", sa.Float()),
        sa.Column("input_tokens", sa.Integer()),
        sa.Column("output_tokens", sa.Integer()),
        sa.Column("error_type", sa.String(64)),
        sa.Column("error_category", sa.String(16)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["run_id", "project_id"], ["runs.id", "runs.project_id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint("run_id", "external_id", name="uq_run_item_external"),
        sa.UniqueConstraint("id", "project_id", name="uq_run_item_project_id"),
        sa.CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled')",
            name="ck_run_item_status",
        ),
    )
    op.create_index(
        "ix_run_items_recovery", "run_items", ["status", "dispatched_at", "lease_expires_at"]
    )
    op.create_table(
        "run_results",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("project_id", uuid, nullable=False),
        sa.Column("run_item_id", uuid, nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("version", sa.String(32), nullable=False),
        sa.Column("result_key", sa.String(64), nullable=False),
        sa.Column("score", sa.Numeric(8, 6)),
        sa.Column("passed", sa.Boolean()),
        sa.Column("skipped", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("skip_reason", sa.String(128)),
        sa.Column("explanation", sa.String(1000)),
        sa.Column("simulated", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("judge_error", sa.String(128)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["run_item_id", "project_id"],
            ["run_items.id", "run_items.project_id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("result_key", name="uq_run_result_key"),
        sa.UniqueConstraint("id", "project_id", name="uq_run_result_project_id"),
        sa.CheckConstraint("kind IN ('evaluator','judge')", name="ck_run_result_kind"),
    )
    op.create_index("ix_run_results_item", "run_results", ["run_item_id", "kind", "name"])
    op.create_table(
        "human_labels",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("project_id", uuid, nullable=False),
        sa.Column("run_result_id", uuid, nullable=False),
        sa.Column("reviewer_user_id", uuid, nullable=False),
        sa.Column("score", sa.Integer()),
        sa.Column("passed", sa.Boolean()),
        sa.Column("note", sa.String(500)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["run_result_id", "project_id"],
            ["run_results.id", "run_results.project_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["reviewer_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("run_result_id", "reviewer_user_id", name="uq_human_label_reviewer"),
        sa.CheckConstraint("score IS NULL OR score BETWEEN 1 AND 5", name="ck_human_label_score"),
        sa.CheckConstraint("passed IS NULL OR score IS NULL", name="ck_human_label_one_value"),
    )


def downgrade():
    op.drop_table("human_labels")
    op.drop_index("ix_run_results_item", table_name="run_results")
    op.drop_table("run_results")
    op.drop_index("ix_run_items_recovery", table_name="run_items")
    op.drop_table("run_items")
    op.drop_index("ix_runs_project_created", table_name="runs")
    op.drop_table("runs")
