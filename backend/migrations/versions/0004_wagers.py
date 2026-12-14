"""Add the local NBA wager ledger."""

import sqlalchemy as sa
from alembic import op

from app.db.types import UTCDateTime

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "wagers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("client_request_id", sa.Uuid(), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("game_date", sa.Date(), nullable=False),
        sa.Column("home_team", sa.String(3), nullable=False),
        sa.Column("away_team", sa.String(3), nullable=False),
        sa.Column("game_ref", sa.String(96), nullable=True),
        sa.Column("commence_time", UTCDateTime(), nullable=True),
        sa.Column("time_source", sa.String(8), nullable=True),
        sa.Column("market", sa.String(80), nullable=True),
        sa.Column("selection", sa.String(160), nullable=True),
        sa.Column("notes", sa.String(2000), nullable=True),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.Column("line", sa.Numeric(18, 6), nullable=True),
        sa.Column("odds", sa.Numeric(18, 6), nullable=True),
        sa.Column("stake", sa.Numeric(18, 6), nullable=True),
        sa.Column("status", sa.String(7), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.Column("settled_at", UTCDateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_wagers")),
        sa.UniqueConstraint("client_request_id", name=op.f("uq_wagers_client_request_id")),
        sa.CheckConstraint("home_team <> away_team", name=op.f("ck_wagers_different_teams")),
        sa.CheckConstraint("status IN ('pending', 'win', 'loss', 'push', 'void')", name=op.f("ck_wagers_status")),
        sa.CheckConstraint("revision > 0", name=op.f("ck_wagers_revision")),
        sa.CheckConstraint("(status = 'pending') = (settled_at IS NULL)", name=op.f("ck_wagers_settled_at")),
        sa.CheckConstraint(
            "(commence_time IS NULL AND time_source IS NULL) OR "
            "(commence_time IS NOT NULL AND time_source IS NOT NULL AND time_source IN ('schedule', 'odds'))",
            name=op.f("ck_wagers_time_source"),
        ),
        sa.CheckConstraint("odds <> 0", name=op.f("ck_wagers_odds")),
        sa.CheckConstraint("stake > 0", name=op.f("ck_wagers_stake")),
    )
    order = [sa.text("game_date DESC"), sa.text("created_at DESC"), sa.text("id DESC")]
    op.create_index("ix_wagers_game_order", "wagers", order)
    op.create_index("ix_wagers_status_game_order", "wagers", ["status", *order])


def downgrade() -> None:
    op.drop_table("wagers")
