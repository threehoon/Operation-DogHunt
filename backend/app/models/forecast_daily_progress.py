"""Durable pointer for the single prediction day that is currently open."""
from datetime import date, datetime

from sqlalchemy import JSON, CheckConstraint, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime


class DailyProgress(Base):
    __tablename__ = 'forecast_daily_progress'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    active_day: Mapped[date | None]
    closed_through: Mapped[date | None]
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    __table_args__ = (
        CheckConstraint('id = 1', name='singleton'),
        CheckConstraint('active_day IS NULL OR closed_through IS NULL OR active_day > closed_through',
                        name='order'),
    )
