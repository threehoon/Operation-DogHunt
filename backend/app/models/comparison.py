"""User attestations of standard full-game rules, bound to one ledger revision."""
from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime


class ComparisonRule(Base):
    __tablename__ = 'comparison_rules'
    id: Mapped[int] = mapped_column(primary_key=True)
    client_request_id: Mapped[UUID] = mapped_column(unique=True)
    wager_id: Mapped[UUID] = mapped_column(ForeignKey('wagers.id'), index=True)
    revision: Mapped[int]
    confirmed: Mapped[bool]
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime)
    __table_args__ = (CheckConstraint('revision > 0', name='revision'),)
