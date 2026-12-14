"""Local single-game reviews. A confirmation is not a research approval."""
from datetime import datetime
from uuid import UUID

from sqlalchemy import JSON, CheckConstraint, ForeignKeyConstraint, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime


class Review(Base):
    __tablename__ = 'reviews'
    id: Mapped[UUID] = mapped_column(primary_key=True)
    game_id: Mapped[UUID]
    game_revision: Mapped[int]
    market: Mapped[str] = mapped_column(String(6))
    version: Mapped[int]
    client_request_id: Mapped[UUID] = mapped_column(unique=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    evidence_hash: Mapped[str] = mapped_column(String(64))
    facts: Mapped[dict] = mapped_column(JSON)
    evidence_ids: Mapped[list[str]] = mapped_column(JSON)
    category: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(10))
    fact_note: Mapped[str | None] = mapped_column(String(500))
    hypothesis: Mapped[str | None] = mapped_column(String(500))
    support: Mapped[str | None] = mapped_column(String(500))
    counterexample: Mapped[str | None] = mapped_column(String(500))
    unknowns: Mapped[str | None] = mapped_column(String(500))
    conclusion: Mapped[str | None] = mapped_column(String(500))
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime)
    __table_args__ = (
        ForeignKeyConstraint(['game_id', 'game_revision'], ['game_revisions.game_id', 'game_revisions.revision']),
        UniqueConstraint('game_id', 'game_revision', 'market', 'version'),
        CheckConstraint("market IN ('spread','total') AND version > 0", name='version'),
        CheckConstraint("status IN ('draft','confirmed')", name='status'),
        CheckConstraint("category IN ('data','algorithm','model','interaction','incident','unknown')", name='category'),
        CheckConstraint('hypothesis IS NULL OR (support IS NOT NULL AND counterexample IS NOT NULL '
                        'AND unknowns IS NOT NULL)', name='hypothesis'),
    )
