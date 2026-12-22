"""Add OTLP staging and incomplete trace markers."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "traces",
        sa.Column("incomplete", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("traces", sa.Column("incomplete_reason", sa.String(32)))
    op.create_table(
        "otlp_staged_spans",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("trace_id", sa.String(32), nullable=False),
        sa.Column("span_id", sa.String(16), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("span_limit_hit", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.UniqueConstraint(
            "project_id", "trace_id", "span_id", name="uq_otlp_stage_project_trace_span"
        ),
    )
    op.create_index(
        "ix_otlp_staged_project_trace_received",
        "otlp_staged_spans",
        ["project_id", "trace_id", "received_at"],
    )
    op.create_index("ix_otlp_staged_received", "otlp_staged_spans", ["received_at"])


def downgrade():
    op.drop_index("ix_otlp_staged_received", table_name="otlp_staged_spans")
    op.drop_index("ix_otlp_staged_project_trace_received", table_name="otlp_staged_spans")
    op.drop_table("otlp_staged_spans")
    op.drop_column("traces", "incomplete_reason")
    op.drop_column("traces", "incomplete")
