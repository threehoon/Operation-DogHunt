"""Append-only wager reconciliations; never infer cash or dates from legacy fields."""

import sqlalchemy as sa
from alembic import op

from app.db.types import UTCDateTime

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

CHECKS = {
    "reconciliation_version": "reconciliation_version BETWEEN 1 AND revision",
    "amount_basis": "amount_basis IN ('risk', 'to_win')",
    "odds_format": "odds_format IN ('american', 'decimal')",
    "market_type": "market_type IN ('spread', 'total')",
    "side": "side IN ('home', 'away', 'over', 'under')",
    "decision_source": "decision_source IN ('ai', 'personal', 'joint', 'external')",
}


def upgrade() -> None:
    op.create_table(
        "wager_reconciliation_requests",
        sa.Column("client_request_id", sa.Uuid(), primary_key=True),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("receipt", sa.JSON(), nullable=False),
    )
    op.create_table(
        "wager_reconciliations",
        sa.Column("wager_id", sa.Uuid(), sa.ForeignKey("wagers.id"), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("client_request_id", sa.Uuid(), sa.ForeignKey("wager_reconciliation_requests.client_request_id")),
        sa.Column("action", sa.String(10), nullable=False),
        sa.Column("status", sa.String(7), nullable=False),
        sa.Column("currency", sa.String(3)),
        sa.Column("actual_net", sa.Numeric(18, 6)),
        sa.Column("risk_amount", sa.Numeric(18, 6)),
        sa.Column("actual_settled_at", UTCDateTime()),
        sa.Column("calculated_net", sa.Numeric(30, 2)),
        sa.Column("calculated_risk", sa.Numeric(40, 16)),
        sa.Column("difference", sa.Numeric(30, 6)),
        sa.Column("discrepancy", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.String(500)),
        sa.Column("actor", sa.String(32), nullable=False),
        sa.Column("confirmed_at", UTCDateTime(), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.CheckConstraint("version > 0", name="version"),
        sa.CheckConstraint("action IN ('confirm', 'revoke', 'invalidate')", name="action"),
        sa.CheckConstraint("status IN ('win', 'loss', 'push', 'void')", name="status"),
        sa.CheckConstraint("risk_amount > 0", name="risk_amount"),
        sa.CheckConstraint("(action = 'invalidate') = (client_request_id IS NULL)", name="request"),
    )
    op.create_index("ix_wager_reconciliations_settled", "wager_reconciliations", ["actual_settled_at", "action"])
    # Batch mode only rebuilds the table on SQLite; PostgreSQL uses additive ALTERs.
    with op.batch_alter_table("wagers") as batch:
        batch.add_column(sa.Column("placed_at", UTCDateTime()))
        batch.add_column(sa.Column("amount_basis", sa.String(6)))
        batch.add_column(sa.Column("odds_format", sa.String(8)))
        batch.add_column(sa.Column("market_type", sa.String(6)))
        batch.add_column(sa.Column("side", sa.String(5)))
        batch.add_column(sa.Column("decision_source", sa.String(8)))
        batch.add_column(sa.Column("prediction_id", sa.Uuid()))
        batch.add_column(sa.Column("reconciliation_version", sa.Integer()))
        for key, condition in CHECKS.items():
            batch.create_check_constraint(op.f(f"ck_wagers_{key}"), condition)
        batch.create_foreign_key("fk_wagers_current_reconciliation", "wager_reconciliations",
                                 ["id", "reconciliation_version"], ["wager_id", "version"])
        batch.create_index("ix_wagers_placed_at", ["placed_at"])
        batch.create_index("ix_wagers_market_type", ["market_type"])


def downgrade() -> None:
    # Schema rollback discards 0005-only data. Back up before downgrading a populated database.
    with op.batch_alter_table("wagers") as batch:
        batch.drop_index("ix_wagers_market_type")
        batch.drop_index("ix_wagers_placed_at")
        batch.drop_constraint("fk_wagers_current_reconciliation", type_="foreignkey")
        for key in CHECKS:
            batch.drop_constraint(op.f(f"ck_wagers_{key}"), type_="check")
        for key in (*CHECKS, "prediction_id", "placed_at"):
            batch.drop_column(key)
    op.drop_table("wager_reconciliations")
    op.drop_table("wager_reconciliation_requests")
