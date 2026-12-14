"""One pre-registered engine per daily game revision, offset and version set."""
from datetime import datetime
from uuid import UUID

from sqlalchemy import JSON, CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime


class AnalysisSlot(Base):
    __tablename__ = 'analysis_slots'
    id: Mapped[UUID] = mapped_column(primary_key=True)
    game_id: Mapped[UUID]
    game_revision: Mapped[int]
    protocol: Mapped[str] = mapped_column(String(32))
    book: Mapped[str] = mapped_column(String(64))
    offset_minutes: Mapped[int]
    engine: Mapped[str] = mapped_column(String(8))
    versions: Mapped[dict] = mapped_column(JSON)
    version_hash: Mapped[str] = mapped_column(String(64))
    registered_at: Mapped[datetime] = mapped_column(UTCDateTime)
    schedule_completed_at: Mapped[datetime] = mapped_column(UTCDateTime)
    deadline: Mapped[datetime | None] = mapped_column(UTCDateTime)
    captured_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    staged_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    locked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    snapshot_hash: Mapped[str | None] = mapped_column(String(64))
    snapshot: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    evidence: Mapped[dict] = mapped_column(JSON)
    run_id: Mapped[UUID | None] = mapped_column(ForeignKey('analysis_runs.id'), unique=True)
    state: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(160))
    __table_args__ = (
        ForeignKeyConstraint(['game_id', 'game_revision'], ['game_revisions.game_id', 'game_revisions.revision']),
        UniqueConstraint('game_id', 'game_revision', 'protocol', 'offset_minutes', 'engine', 'version_hash',
                         name='uq_daily_engine_version'),
        Index('ix_daily_due', 'state', 'deadline'),
        CheckConstraint("engine IN ('program','model') AND offset_minutes IN (240,60,15)", name='track'),
        CheckConstraint("state IN ('pending','disabled','missing','late','failed','locked','superseded')", name='state'),
        CheckConstraint("state NOT IN ('pending','locked','late') OR deadline IS NOT NULL", name='timed'),
        CheckConstraint('schedule_completed_at <= registered_at', name='registration'),
        CheckConstraint('(snapshot_hash IS NULL AND snapshot IS NULL AND captured_at IS NULL AND staged_at IS NULL) OR '
                        '(snapshot_hash IS NOT NULL AND snapshot IS NOT NULL AND captured_at IS NOT NULL AND '
                        'staged_at IS NOT NULL AND deadline IS NOT NULL AND captured_at <= staged_at AND '
                        'registered_at <= staged_at AND staged_at <= deadline)', name='freeze'),
        CheckConstraint("state <> 'locked' OR (staged_at IS NOT NULL AND locked_at IS NOT NULL AND "
                        'staged_at <= locked_at AND locked_at <= deadline)', name='on_time'),
        CheckConstraint("state <> 'late' OR (locked_at IS NOT NULL AND locked_at > deadline)", name='late'),
        CheckConstraint("run_id IS NULL OR (snapshot_hash IS NOT NULL AND state IN ('locked','late','failed'))",
                        name='run'),
    )
