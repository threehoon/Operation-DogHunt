"""SQLAlchemy mapping for the local wager ledger."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, Date, ForeignKey, ForeignKeyConstraint, Index, Integer, Numeric,
    String, UniqueConstraint, Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime


class Wager(Base):
    __tablename__ = "wagers"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    client_request_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    game_date: Mapped[date] = mapped_column(Date, nullable=False)
    home_team: Mapped[str] = mapped_column(String(3), nullable=False)
    away_team: Mapped[str] = mapped_column(String(3), nullable=False)
    game_ref: Mapped[str | None] = mapped_column(String(96))
    commence_time: Mapped[datetime | None] = mapped_column(UTCDateTime)
    time_source: Mapped[str | None] = mapped_column(String(8))
    market: Mapped[str | None] = mapped_column(String(80))
    selection: Mapped[str | None] = mapped_column(String(160))
    notes: Mapped[str | None] = mapped_column(String(2000))
    currency: Mapped[str | None] = mapped_column(String(3))
    line: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    odds: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    stake: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    status: Mapped[str] = mapped_column(String(7), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    settled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    placed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    amount_basis: Mapped[str | None] = mapped_column(String(6))
    odds_format: Mapped[str | None] = mapped_column(String(8))
    market_type: Mapped[str | None] = mapped_column(String(6))
    side: Mapped[str | None] = mapped_column(String(5))
    decision_source: Mapped[str | None] = mapped_column(String(8))
    prediction_id: Mapped[UUID | None] = mapped_column(Uuid)
    reconciliation_version: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (
        ForeignKeyConstraint(
            ["id", "reconciliation_version"], ["wager_reconciliations.wager_id", "wager_reconciliations.version"],
            name="fk_wagers_current_reconciliation", use_alter=True,
        ),
        CheckConstraint("reconciliation_version BETWEEN 1 AND revision", name="reconciliation_version"),
        CheckConstraint("amount_basis IN ('risk', 'to_win')", name="amount_basis"),
        CheckConstraint("odds_format IN ('american', 'decimal')", name="odds_format"),
        CheckConstraint("market_type IN ('spread', 'total')", name="market_type"),
        CheckConstraint("side IN ('home', 'away', 'over', 'under')", name="side"),
        CheckConstraint("decision_source IN ('ai', 'personal', 'joint', 'external')", name="decision_source"),
        Index("ix_wagers_placed_at", placed_at),
        Index("ix_wagers_market_type", market_type),
        UniqueConstraint("client_request_id"),
        CheckConstraint("home_team <> away_team", name="different_teams"),
        CheckConstraint("status IN ('pending', 'win', 'loss', 'push', 'void')", name="status"),
        CheckConstraint("revision > 0", name="revision"),
        CheckConstraint("(status = 'pending') = (settled_at IS NULL)", name="settled_at"),
        CheckConstraint(
            "(commence_time IS NULL AND time_source IS NULL) OR "
            "(commence_time IS NOT NULL AND time_source IS NOT NULL AND time_source IN ('schedule', 'odds'))",
            name="time_source",
        ),
        CheckConstraint("odds <> 0", name="odds"),
        CheckConstraint("stake > 0", name="stake"),
        Index("ix_wagers_game_order", game_date.desc(), created_at.desc(), id.desc()),
        Index("ix_wagers_status_game_order", status, game_date.desc(), created_at.desc(), id.desc()),
    )


class ReconciliationRequest(Base):
    __tablename__ = "wager_reconciliation_requests"

    client_request_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    receipt: Mapped[dict] = mapped_column(JSON)


class WagerReconciliation(Base):
    __tablename__ = "wager_reconciliations"

    wager_id: Mapped[UUID] = mapped_column(ForeignKey("wagers.id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_request_id: Mapped[UUID | None] = mapped_column(ForeignKey("wager_reconciliation_requests.client_request_id"))
    action: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(7))
    currency: Mapped[str | None] = mapped_column(String(3))
    actual_net: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    risk_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    actual_settled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    calculated_net: Mapped[Decimal | None] = mapped_column(Numeric(30, 2))
    calculated_risk: Mapped[Decimal | None] = mapped_column(Numeric(40, 16))
    difference: Mapped[Decimal | None] = mapped_column(Numeric(30, 6))
    discrepancy: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str | None] = mapped_column(String(500))
    actor: Mapped[str] = mapped_column(String(32))
    confirmed_at: Mapped[datetime] = mapped_column(UTCDateTime)
    snapshot: Mapped[dict] = mapped_column(JSON)

    __table_args__ = (
        CheckConstraint("version > 0", name="version"),
        CheckConstraint("action IN ('confirm', 'revoke', 'invalidate')", name="action"),
        CheckConstraint("status IN ('win', 'loss', 'push', 'void')", name="status"),
        CheckConstraint("risk_amount > 0", name="risk_amount"),
        CheckConstraint("(action = 'invalidate') = (client_request_id IS NULL)", name="request"),
        Index("ix_wager_reconciliations_settled", actual_settled_at, action),
    )
