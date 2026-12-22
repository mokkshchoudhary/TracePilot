"""Persist item-level skip reasons."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("run_items", sa.Column("skip_reason", sa.String(128)))


def downgrade():
    op.drop_column("run_items", "skip_reason")
