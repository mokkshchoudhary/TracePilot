"""Project datasets and immutable snapshots."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    # Preserve the Milestone 3 pricing immutability rule if a database reached
    # revision 0004 before that guard was installed in its migration history.
    op.execute("""
      CREATE OR REPLACE FUNCTION tracepilot_model_price_immutable()
      RETURNS trigger LANGUAGE plpgsql AS $$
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
    op.execute("""
      DO $$ BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='trg_model_price_immutable') THEN
          CREATE TRIGGER trg_model_price_immutable BEFORE UPDATE ON model_prices
          FOR EACH ROW EXECUTE FUNCTION tracepilot_model_price_immutable();
        END IF;
      END $$
    """)
    op.create_table(
        "datasets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("description", sa.String(512)),
        sa.Column("created_by", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("project_id", "name", name="uq_dataset_project_name"),
        sa.UniqueConstraint("project_id", "id", name="uq_dataset_project_id"),
        sa.CheckConstraint("name ~ '^[a-z0-9][a-z0-9_.-]{0,63}$'", name="ck_dataset_name"),
    )
    op.create_index(
        "ix_datasets_project_updated",
        "datasets",
        ["project_id", sa.text("updated_at DESC"), sa.text("id DESC")],
    )
    op.create_table(
        "dataset_cases",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("external_id", sa.String(128), nullable=False),
        sa.Column("task", sa.String(64), nullable=False),
        sa.Column("input", postgresql.JSONB(), nullable=False),
        sa.Column("reference_answer", postgresql.JSONB()),
        sa.Column("expected_tools", postgresql.JSONB()),
        sa.Column("documents", postgresql.JSONB()),
        sa.Column("tags", postgresql.ARRAY(sa.String()), nullable=False, server_default="{}"),
        sa.Column("source_trace_id", sa.String(32)),
        sa.Column("expected_label", sa.String(16), nullable=False, server_default="pass"),
        sa.Column(
            "metadata", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "dataset_id"], ["datasets.project_id", "datasets.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint("dataset_id", "external_id", name="uq_dataset_case_external"),
        sa.CheckConstraint(
            "octet_length(jsonb_build_object('external_id', external_id, 'task', task, "
            "'input', input, 'reference_answer', reference_answer, 'expected_tools', "
            "expected_tools, 'documents', documents, 'tags', tags, 'source_trace_id', "
            "source_trace_id, 'expected_label', expected_label, 'metadata', metadata)::text) "
            "<= 65536",
            name="ck_dataset_case_size",
        ),
    )
    op.create_index(
        "ix_dataset_cases_project_dataset_external",
        "dataset_cases",
        ["project_id", "dataset_id", "external_id"],
    )
    op.create_index("ix_dataset_cases_tags", "dataset_cases", ["tags"], postgresql_using="gin")
    op.create_table(
        "dataset_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("case_count", sa.Integer(), nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("note", sa.String(256)),
        sa.Column("created_by", postgresql.UUID(as_uuid=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "dataset_id"], ["datasets.project_id", "datasets.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("id", "project_id", name="uq_dataset_snapshot_id_project"),
        sa.UniqueConstraint("dataset_id", "version", name="uq_dataset_snapshot_version"),
    )
    op.create_table(
        "snapshot_cases",
        sa.Column("snapshot_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column("external_id", sa.String(128), nullable=False),
        sa.Column("content", postgresql.JSONB(), nullable=False),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "project_id"],
            ["dataset_snapshots.id", "dataset_snapshots.project_id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("snapshot_id", "position", name="uq_snapshot_case_position"),
        sa.UniqueConstraint("snapshot_id", "external_id", name="uq_snapshot_case_external"),
    )
    op.execute("""
      CREATE FUNCTION tracepilot_dataset_snapshot_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN RAISE EXCEPTION 'dataset snapshots are immutable'; END $$
    """)
    op.execute(
        "CREATE TRIGGER trg_dataset_snapshot_immutable BEFORE UPDATE OR DELETE "
        "ON dataset_snapshots FOR EACH ROW EXECUTE FUNCTION "
        "tracepilot_dataset_snapshot_immutable()"
    )
    op.execute(
        "CREATE TRIGGER trg_snapshot_case_immutable BEFORE UPDATE OR DELETE "
        "ON snapshot_cases FOR EACH ROW EXECUTE FUNCTION "
        "tracepilot_dataset_snapshot_immutable()"
    )


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_snapshot_case_immutable ON snapshot_cases")
    op.execute("DROP TRIGGER IF EXISTS trg_dataset_snapshot_immutable ON dataset_snapshots")
    op.execute("DROP FUNCTION IF EXISTS tracepilot_dataset_snapshot_immutable()")
    op.drop_table("snapshot_cases")
    op.drop_table("dataset_snapshots")
    op.drop_index("ix_dataset_cases_tags", table_name="dataset_cases")
    op.drop_index("ix_dataset_cases_project_dataset_external", table_name="dataset_cases")
    op.drop_table("dataset_cases")
    op.drop_index("ix_datasets_project_updated", table_name="datasets")
    op.drop_table("datasets")
