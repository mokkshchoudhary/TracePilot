"""Durable alert evaluations, incidents and notifications.

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "alert_rules",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("metric", sa.String(32), nullable=False),
        sa.Column("comparator", sa.String(2), nullable=False),
        sa.Column("threshold", sa.Numeric(18, 6), nullable=False),
        sa.Column("window_minutes", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("min_samples", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("cooldown_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("environment", sa.String(32)),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("muted_until", sa.DateTime(timezone=True)),
        sa.Column("notify_webhook", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("project_id", "id", name="uq_alert_rule_project_id"),
        sa.CheckConstraint(
            "metric IN ('error_rate','latency_p95','daily_spend',"
            "'evaluation_quality','repeated_tool_calls')",
            name="ck_alert_rule_metric",
        ),
        sa.CheckConstraint("comparator IN ('gt','lt')", name="ck_alert_rule_comparator"),
        sa.CheckConstraint("window_minutes BETWEEN 5 AND 1440", name="ck_alert_rule_window"),
        sa.CheckConstraint("min_samples >= 1", name="ck_alert_rule_samples"),
        sa.CheckConstraint("cooldown_minutes >= 0", name="ck_alert_rule_cooldown"),
    )
    op.create_index("ix_alert_rules_project_enabled", "alert_rules", ["project_id", "enabled"])
    op.create_table(
        "alert_evaluations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("value", sa.Numeric(20, 6)),
        sa.Column("samples", sa.Integer(), nullable=False),
        sa.Column("breached", sa.Boolean(), nullable=False),
        sa.Column("outcome", sa.String(24), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id", "rule_id"],
            ["alert_rules.project_id", "alert_rules.id"],
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "outcome IN ('ok','breach','insufficient_samples','muted','error')",
            name="ck_alert_eval_outcome",
        ),
        sa.CheckConstraint("samples >= 0", name="ck_alert_eval_samples"),
    )
    op.create_index(
        "ix_alert_evaluations_project_rule_time",
        "alert_evaluations",
        ["project_id", "rule_id", sa.text("evaluated_at DESC")],
    )
    op.create_index("ix_alert_evaluations_time", "alert_evaluations", ["evaluated_at"])
    op.create_table(
        "incidents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("previous_incident_id", postgresql.UUID(as_uuid=True)),
        sa.Column("status", sa.String(16), nullable=False, server_default="open"),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True)),
        sa.Column(
            "acknowledged_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("resolved_reason", sa.String(16)),
        sa.Column("last_value", sa.Numeric(20, 6)),
        sa.Column("peak_value", sa.Numeric(20, 6)),
        sa.Column("breach_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("last_notified_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["project_id", "rule_id"],
            ["alert_rules.project_id", "alert_rules.id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("project_id", "id", name="uq_incident_project_id"),
        sa.CheckConstraint(
            "status IN ('open','acknowledged','resolved')", name="ck_incident_status"
        ),
        sa.CheckConstraint(
            "resolved_reason IS NULL OR resolved_reason IN ('recovered','manual')",
            name="ck_incident_resolved_reason",
        ),
    )
    op.create_index(
        "uq_incidents_active_rule",
        "incidents",
        ["project_id", "rule_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'resolved'"),
    )
    op.create_index(
        "ix_incidents_project_opened", "incidents", ["project_id", sa.text("opened_at DESC")]
    )
    op.create_table(
        "notifications",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("incident_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("event", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True)),
        sa.Column("delivery_state", sa.String(16), nullable=False, server_default="delivered"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_status_code", sa.Integer()),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["project_id", "incident_id"],
            ["incidents.project_id", "incidents.id"],
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("kind IN ('app','webhook')", name="ck_notification_kind"),
        sa.CheckConstraint(
            "event IN ('opened','reopened','resolved')", name="ck_notification_event"
        ),
        sa.CheckConstraint(
            "delivery_state IN ('pending','delivered','failed')", name="ck_notification_delivery"
        ),
    )
    op.create_index(
        "ix_notifications_project_created",
        "notifications",
        ["project_id", sa.text("created_at DESC")],
    )
    op.create_index(
        "ix_notifications_delivery", "notifications", ["delivery_state", "next_attempt_at"]
    )
    op.create_table(
        "scheduler_state",
        sa.Column("name", sa.String(128), primary_key=True),
        sa.Column("value", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )


def downgrade():
    op.drop_table("scheduler_state")
    op.drop_table("notifications")
    op.drop_table("incidents")
    op.drop_table("alert_evaluations")
    op.drop_table("alert_rules")
