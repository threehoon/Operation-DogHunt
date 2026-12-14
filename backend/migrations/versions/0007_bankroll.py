"""Optional CNY account: empty history means disabled, no opening amount inferred."""

import sqlalchemy as sa
from alembic import op

from app.db.types import UTCDateTime

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bankroll_events",
        sa.Column("revision", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("client_request_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2)),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("initial_balance", sa.Numeric(14, 2)),
        sa.Column("daily_count", sa.Integer()),
        sa.Column("daily_risk", sa.Numeric(14, 2)),
        sa.Column("game_share", sa.Float()),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.UniqueConstraint("client_request_id"),
        sa.CheckConstraint("revision > 0", name="revision"),
        sa.CheckConstraint("initial_balance >= 0 AND (NOT enabled OR initial_balance IS NOT NULL)", name="initial"),
        sa.CheckConstraint("daily_count BETWEEN 1 AND 100000 AND daily_risk > 0 AND game_share > 0 AND game_share <= 1",
                           name="thresholds"),
        sa.CheckConstraint("(kind = 'settings' AND amount IS NULL) OR "
                           "(kind IN ('deposit', 'withdrawal') AND enabled AND amount IS NOT NULL AND amount > 0)",
                           name="event"),
    )


def downgrade() -> None:
    # Back up any event history before an explicit schema rollback.
    op.drop_table("bankroll_events")
