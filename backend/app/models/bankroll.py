"""Append-only, single-owner settings and transfer events, independent of wager settlement."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Boolean, CheckConstraint, Float, Integer, Numeric, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime


class BankrollEvent(Base):
    __tablename__ = "bankroll_events"

    revision: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    client_request_id: Mapped[UUID] = mapped_column(Uuid)
    kind: Mapped[str] = mapped_column(String(10))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    enabled: Mapped[bool] = mapped_column(Boolean)
    initial_balance: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    daily_count: Mapped[int | None] = mapped_column(Integer)
    daily_risk: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    game_share: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)

    __table_args__ = (
        UniqueConstraint("client_request_id"),
        CheckConstraint("revision > 0", name="revision"),
        CheckConstraint("initial_balance >= 0 AND (NOT enabled OR initial_balance IS NOT NULL)", name="initial"),
        CheckConstraint("daily_count BETWEEN 1 AND 100000 AND daily_risk > 0 AND game_share > 0 AND game_share <= 1",
                        name="thresholds"),
        CheckConstraint("(kind = 'settings' AND amount IS NULL) OR "
                        "(kind IN ('deposit', 'withdrawal') AND enabled AND amount IS NOT NULL AND amount > 0)",
                        name="event"),
    )
