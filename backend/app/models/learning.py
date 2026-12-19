"""One projection per fixture, one AI reservation per ET date, immutable experiment identities."""
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime


class LearningCase(Base):
    __tablename__ = 'learning_cases'
    game_id: Mapped[UUID] = mapped_column(ForeignKey('games.id'), primary_key=True)
    day: Mapped[date] = mapped_column(index=True)
    slot_id: Mapped[UUID] = mapped_column(ForeignKey('analysis_slots.id'))
    digest: Mapped[str] = mapped_column(String(64))
    facts: Mapped[dict] = mapped_column(JSON)
    extra: Mapped[dict] = mapped_column(JSON)


class LearningDay(Base):
    __tablename__ = 'learning_days'
    day: Mapped[date] = mapped_column(primary_key=True)
    digest: Mapped[str] = mapped_column(String(64))
    report: Mapped[dict] = mapped_column(JSON)
    ai: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


class Calibration(Base):
    __tablename__ = 'learning_calibrations'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    market: Mapped[str] = mapped_column(String(8))
    state: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    proposal: Mapped[dict] = mapped_column(JSON)
    stages: Mapped[dict] = mapped_column(JSON)
    history: Mapped[list] = mapped_column(JSON)
