"""Track per-attempt experiment budget reservations."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_run_item_status", "run_items", type_="check")
    op.create_check_constraint(
        "ck_run_item_status",
        "run_items",
        "status IN ('queued','running','succeeded','failed','cancelled','skipped')",
    )
    op.create_table(
        "experiment_budget_reservations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("experiment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("amount", sa.Numeric(18, 6), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["experiment_id"], ["experiments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_item_id"], ["run_items.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("run_item_id", "attempt", "kind", name="uq_experiment_budget_attempt"),
        sa.CheckConstraint("kind IN ('primary','judge')", name="ck_experiment_budget_kind"),
        sa.CheckConstraint(
            "state IN ('reserved','settled','released')", name="ck_experiment_budget_state"
        ),
        sa.CheckConstraint("amount >= 0", name="ck_experiment_budget_amount"),
    )
    op.create_index(
        "ix_experiment_budget_stale", "experiment_budget_reservations", ["state", "created_at"]
    )


def downgrade():
    op.drop_index("ix_experiment_budget_stale", table_name="experiment_budget_reservations")
    op.drop_table("experiment_budget_reservations")
    op.drop_constraint("ck_run_item_status", "run_items", type_="check")
    op.create_check_constraint(
        "ck_run_item_status",
        "run_items",
        "status IN ('queued','running','succeeded','failed','cancelled')",
    )
