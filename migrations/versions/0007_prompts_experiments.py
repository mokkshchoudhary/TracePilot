"""Versioned prompts and frozen experiments."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    u, j = postgresql.UUID(as_uuid=True), postgresql.JSONB()
    op.create_table(
        "prompts",
        sa.Column("id", u, primary_key=True),
        sa.Column("project_id", u, nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("description", sa.String(512)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("project_id", "name", name="uq_prompt_project_name"),
        sa.UniqueConstraint("project_id", "id", name="uq_prompt_project_id"),
        sa.CheckConstraint("name ~ '^[a-z0-9][a-z0-9_.-]{0,63}$'", name="ck_prompt_name"),
    )
    op.create_table(
        "prompt_versions",
        sa.Column("id", u, primary_key=True),
        sa.Column("project_id", u, nullable=False),
        sa.Column("prompt_id", u, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("variables", postgresql.ARRAY(sa.String()), nullable=False),
        sa.Column("author_user_id", u),
        sa.Column("change_note", sa.String(500)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "prompt_id"], ["prompts.project_id", "prompts.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["author_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("prompt_id", "version", name="uq_prompt_version"),
        sa.UniqueConstraint("project_id", "id", name="uq_prompt_version_project_id"),
        sa.CheckConstraint("version >= 1", name="ck_prompt_version_positive"),
        sa.CheckConstraint("octet_length(text) <= 32768", name="ck_prompt_text_size"),
        sa.CheckConstraint(
            "change_note IS NULL OR char_length(change_note) <= 500",
            name="ck_prompt_change_note_size",
        ),
    )
    op.execute(
        "CREATE FUNCTION reject_prompt_version_mutation() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'prompt versions are immutable'; "
        "END $$"
    )
    op.execute(
        "CREATE TRIGGER trg_prompt_version_immutable BEFORE UPDATE OR DELETE "
        "ON prompt_versions FOR EACH ROW EXECUTE FUNCTION reject_prompt_version_mutation()"
    )
    op.create_table(
        "prompt_labels",
        sa.Column("prompt_id", u, primary_key=True),
        sa.Column("label", sa.String(16), primary_key=True),
        sa.Column("project_id", u, nullable=False),
        sa.Column("version_id", u, nullable=False),
        sa.Column("updated_by", u),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "prompt_id"], ["prompts.project_id", "prompts.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "version_id"],
            ["prompt_versions.project_id", "prompt_versions.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint("label IN ('development','production')", name="ck_prompt_label"),
    )
    op.create_table(
        "prompt_label_history",
        sa.Column("id", u, primary_key=True),
        sa.Column("project_id", u, nullable=False),
        sa.Column("prompt_id", u, nullable=False),
        sa.Column("label", sa.String(16), nullable=False),
        sa.Column("from_version_id", u),
        sa.Column("to_version_id", u, nullable=False),
        sa.Column("actor_user_id", u),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "experiments",
        sa.Column("id", u, primary_key=True),
        sa.Column("project_id", u, nullable=False),
        sa.Column("name", sa.String(128)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("manifest", j, nullable=False),
        sa.Column("request", j, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("budget_limit", sa.Numeric(18, 6)),
        sa.Column("budget_reserved", sa.Numeric(18, 6), nullable=False, server_default="0"),
        sa.Column("budget_spent", sa.Numeric(18, 6), nullable=False, server_default="0"),
        sa.Column("created_by", u),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("project_id", "id", name="uq_experiment_project_id"),
    )
    op.create_index(
        "ix_experiments_project_created",
        "experiments",
        ["project_id", sa.text("created_at DESC"), sa.text("id DESC")],
    )
    op.create_table(
        "experiment_arms",
        sa.Column("id", u, primary_key=True),
        sa.Column("experiment_id", u, nullable=False),
        sa.Column("project_id", u, nullable=False),
        sa.Column("run_id", u, nullable=False),
        sa.Column("arm", sa.String(256), nullable=False),
        sa.Column("prompt_ref", sa.String(128), nullable=False),
        sa.Column("prompt_version_id", u, nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("estimated_cost", sa.Numeric(18, 6)),
        sa.ForeignKeyConstraint(
            ["experiment_id", "project_id"],
            ["experiments.id", "experiments.project_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "project_id"], ["runs.id", "runs.project_id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint("experiment_id", "arm", name="uq_experiment_arm"),
    )


def downgrade():
    op.drop_table("experiment_arms")
    op.drop_index("ix_experiments_project_created", table_name="experiments")
    op.drop_table("experiments")
    op.drop_table("prompt_label_history")
    op.drop_table("prompt_labels")
    op.execute("DROP TRIGGER trg_prompt_version_immutable ON prompt_versions")
    op.execute("DROP FUNCTION reject_prompt_version_mutation()")
    op.drop_table("prompt_versions")
    op.drop_table("prompts")
