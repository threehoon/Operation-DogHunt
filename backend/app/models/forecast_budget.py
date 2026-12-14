"""Explicit daily model grants and one durable reservation per engine slot."""
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import JSON, CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime


class _Limits:
    ends_at: Mapped[datetime] = mapped_column(UTCDateTime)
    stopped_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    currency: Mapped[str] = mapped_column(String(3))
    max_calls: Mapped[int]
    daily_calls: Mapped[int]
    max_cost: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    daily_cost: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    approval_ref: Mapped[str] = mapped_column(String(160))


def _checks():
    return (
        CheckConstraint('starts_at < ends_at', name='window'),
        CheckConstraint('max_calls > 0 AND daily_calls > 0 AND max_cost >= 0 AND daily_cost >= 0', name='limits'),
    )


class ProviderBudget(_Limits, Base):
    __tablename__ = 'forecast_provider_budgets'
    provider: Mapped[str] = mapped_column(String(80), primary_key=True)
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime, primary_key=True)
    __table_args__ = _checks()


class TaskBudget(_Limits, Base):
    __tablename__ = 'forecast_task_budgets'
    task_id: Mapped[UUID] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(80))
    provider_start: Mapped[datetime] = mapped_column(UTCDateTime)
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime)
    model: Mapped[str] = mapped_column(String(160))
    protocol: Mapped[str] = mapped_column(String(32))
    book: Mapped[str] = mapped_column(String(64))
    version_hash: Mapped[str] = mapped_column(String(64))
    game_date: Mapped[date]
    stages: Mapped[list[int]] = mapped_column(JSON)
    slot_ids: Mapped[list[str]] = mapped_column(JSON)
    __table_args__ = (
        ForeignKeyConstraint(['provider', 'provider_start'],
                             ['forecast_provider_budgets.provider', 'forecast_provider_budgets.starts_at']),
        *_checks(),
    )


class BudgetClaim(Base):
    __tablename__ = 'forecast_budget_claims'
    request_id: Mapped[UUID] = mapped_column(primary_key=True)
    task_id: Mapped[UUID] = mapped_column(ForeignKey('forecast_task_budgets.task_id'))
    slot_id: Mapped[UUID] = mapped_column(ForeignKey('analysis_slots.id'), unique=True)
    provider: Mapped[str] = mapped_column(String(80))
    model: Mapped[str] = mapped_column(String(160))
    stage: Mapped[int]
    snapshot_hash: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(12))
    max_cost: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    actual_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    reserved_at: Mapped[datetime] = mapped_column(UTCDateTime)
    deadline: Mapped[datetime] = mapped_column(UTCDateTime)
    settled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    __table_args__ = (
        Index('ix_budget_provider_time', 'provider', 'reserved_at'),
        Index('ix_budget_task_time', 'task_id', 'reserved_at'),
        CheckConstraint('max_cost >= 0 AND (actual_cost IS NULL OR actual_cost >= 0)', name='cost'),
        CheckConstraint('stage IN (240,60,15) AND reserved_at <= deadline', name='window'),
        CheckConstraint("(state = 'reserved' AND actual_cost IS NULL AND settled_at IS NULL) OR "
                        "(state IN ('success','timeout','failed') AND settled_at IS NOT NULL AND settled_at >= reserved_at)",
                        name='state'),
    )
