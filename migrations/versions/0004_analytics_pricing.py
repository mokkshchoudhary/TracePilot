"""Analytics dimensions and versioned model prices."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("traces", sa.Column("service", sa.String(64), nullable=True))
    op.add_column("spans", sa.Column("provider", sa.String(64), nullable=True))
    op.add_column("spans", sa.Column("prompt_version", sa.String(128), nullable=True))
    op.add_column("spans", sa.Column("cached_input_tokens", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_cached_input_tokens",
        "spans",
        "cached_input_tokens IS NULL OR (cached_input_tokens >= 0 "
        "AND input_tokens IS NOT NULL AND cached_input_tokens <= input_tokens)",
    )
    op.create_index("ix_spans_project_provider_model", "spans", ["project_id", "provider", "model"])
    op.create_index(
        "ix_spans_project_prompt_version",
        "spans",
        ["project_id", "prompt_version"],
        postgresql_where=sa.text("prompt_version IS NOT NULL"),
    )
    op.create_index(
        "ix_traces_project_service_started",
        "traces",
        ["project_id", "service", sa.text("started_at DESC")],
    )
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.create_table(
        "model_prices",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
        ),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("input_per_million", sa.Numeric(18, 6), nullable=False),
        sa.Column("cached_input_per_million", sa.Numeric(18, 6), nullable=False),
        sa.Column("output_per_million", sa.Numeric(18, 6), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_to", sa.DateTime(timezone=True)),
        sa.Column("is_fictional", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_model_price_currency"),
        sa.CheckConstraint("input_per_million >= 0", name="ck_model_price_input_nonnegative"),
        sa.CheckConstraint(
            "cached_input_per_million >= 0", name="ck_model_price_cached_nonnegative"
        ),
        sa.CheckConstraint("output_per_million >= 0", name="ck_model_price_output_nonnegative"),
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_to > effective_from", name="ck_model_price_interval"
        ),
        postgresql.ExcludeConstraint(
            (
                sa.text("COALESCE(organization_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
                "=",
            ),
            ("provider", "="),
            ("model", "="),
            (sa.text("tstzrange(effective_from, effective_to, '[)')"), "&&"),
            using="gist",
            name="ex_model_price_no_overlap",
        ),
    )
    op.create_index(
        "ix_model_prices_org_model_effective",
        "model_prices",
        ["organization_id", "provider", "model", "effective_from"],
    )
    op.execute("""
        INSERT INTO model_prices (id, organization_id, provider, model, currency,
          input_per_million, cached_input_per_million, output_per_million,
          effective_from, is_fictional)
        VALUES
          ('40000000-0000-0000-0000-000000000001', NULL, 'mock',
           'mock-support-v1', 'USD', 0.150000, 0.075000, 0.600000,
           '2020-01-01T00:00:00Z', true),
          ('40000000-0000-0000-0000-000000000002', NULL, 'mock',
           'mock-support-v2', 'USD', 0.200000, 0.100000, 0.800000,
           '2020-01-01T00:00:00Z', true),
          ('40000000-0000-0000-0000-000000000003', NULL, 'mock',
           'mock-invoice-v1', 'USD', 0.180000, 0.090000, 0.700000,
           '2020-01-01T00:00:00Z', true),
          ('40000000-0000-0000-0000-000000000004', NULL, 'mock',
           'mock-knowledge-v1', 'USD', 0.160000, 0.080000, 0.650000,
           '2020-01-01T00:00:00Z', true)
    """)
    op.execute("""
      CREATE FUNCTION tracepilot_model_price_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN
        IF OLD.effective_to IS NOT NULL OR NEW.effective_to IS NULL
          OR NEW.effective_to <= OLD.effective_from
          OR NEW.id IS DISTINCT FROM OLD.id
          OR NEW.organization_id IS DISTINCT FROM OLD.organization_id
          OR NEW.provider IS DISTINCT FROM OLD.provider
          OR NEW.model IS DISTINCT FROM OLD.model
          OR NEW.currency IS DISTINCT FROM OLD.currency
          OR NEW.input_per_million IS DISTINCT FROM OLD.input_per_million
          OR NEW.cached_input_per_million IS DISTINCT FROM OLD.cached_input_per_million
          OR NEW.output_per_million IS DISTINCT FROM OLD.output_per_million
          OR NEW.effective_from IS DISTINCT FROM OLD.effective_from
          OR NEW.is_fictional IS DISTINCT FROM OLD.is_fictional
          OR NEW.created_by IS DISTINCT FROM OLD.created_by
          OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
          RAISE EXCEPTION 'model price rows are immutable except for closing an open interval';
        END IF;
        RETURN NEW;
      END $$
    """)
    op.execute(
        "CREATE TRIGGER trg_model_price_immutable BEFORE UPDATE ON model_prices "
        "FOR EACH ROW EXECUTE FUNCTION tracepilot_model_price_immutable()"
    )


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_model_price_immutable ON model_prices")
    op.execute("DROP FUNCTION IF EXISTS tracepilot_model_price_immutable()")
    op.drop_table("model_prices")
    op.drop_index("ix_traces_project_service_started", table_name="traces")
    op.drop_index("ix_spans_project_prompt_version", table_name="spans")
    op.drop_index("ix_spans_project_provider_model", table_name="spans")
    op.drop_constraint("ck_cached_input_tokens", "spans", type_="check")
    op.drop_column("spans", "cached_input_tokens")
    op.drop_column("spans", "prompt_version")
    op.drop_column("spans", "provider")
    op.drop_column("traces", "service")
