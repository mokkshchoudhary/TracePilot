"""Flag sessions created by the synthetic demo login."""

import sqlalchemy as sa
from alembic import op

revision = "0014_demo_sessions"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "sessions",
        sa.Column("is_demo", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade():
    op.drop_column("sessions", "is_demo")
