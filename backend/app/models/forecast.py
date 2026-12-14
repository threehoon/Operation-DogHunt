"""Official local archive. Research and rotating trace files are not archive tables."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    JSON, CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Numeric, String,
    Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import UTCDateTime


class Game(Base):
    __tablename__ = 'games'
    id: Mapped[UUID] = mapped_column(primary_key=True)
    current_revision: Mapped[int]
    schedule_observed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    result_observed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    __table_args__ = (
        ForeignKeyConstraint(['id', 'current_revision'], ['game_revisions.game_id', 'game_revisions.revision'],
                             name='fk_games_current', use_alter=True, deferrable=True, initially='DEFERRED'),
    )


class GameAlias(Base):
    __tablename__ = 'game_aliases'
    source: Mapped[str] = mapped_column(String(8), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    game_id: Mapped[UUID] = mapped_column(ForeignKey('games.id'), index=True)
    __table_args__ = (CheckConstraint("source IN ('odds','bdl','manual')", name='source'),)


class GameRevision(Base):
    __tablename__ = 'game_revisions'
    game_id: Mapped[UUID] = mapped_column(ForeignKey('games.id'), primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    game_date: Mapped[date]
    home_team: Mapped[str] = mapped_column(String(3))
    away_team: Mapped[str] = mapped_column(String(3))
    commence_time: Mapped[datetime | None] = mapped_column(UTCDateTime)
    source: Mapped[str] = mapped_column(String(8))
    source_id: Mapped[str] = mapped_column(String(200))
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime)
    observed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    __table_args__ = (
        CheckConstraint('revision > 0 AND home_team <> away_team', name='matchup'),
        Index('ix_game_revisions_matchup', 'game_date', 'home_team', 'away_team'),
    )


class AnalysisRun(Base):
    __tablename__ = 'analysis_runs'
    id: Mapped[UUID] = mapped_column(primary_key=True)
    request_id: Mapped[str] = mapped_column(String(200), unique=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(16))
    session_id: Mapped[str | None] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(24))
    outcome: Mapped[str] = mapped_column(String(24))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime)
    ended_at: Mapped[datetime] = mapped_column(UTCDateTime)
    model: Mapped[str] = mapped_column(Text)
    reply: Mapped[str] = mapped_column(Text)
    versions: Mapped[dict] = mapped_column(JSON)
    snapshot: Mapped[dict] = mapped_column(JSON)
    snapshot_hash: Mapped[str] = mapped_column(String(64))
    __table_args__ = (
        CheckConstraint('ended_at >= started_at', name='order'),
        Index('ix_analysis_runs_history', 'source', 'ended_at', 'id'),
    )


class Prediction(Base):
    __tablename__ = 'predictions'
    id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey('analysis_runs.id'))
    game_id: Mapped[UUID]
    game_revision: Mapped[int]
    event_id: Mapped[str] = mapped_column(String(200))
    market: Mapped[str] = mapped_column(String(6))
    engine: Mapped[str] = mapped_column(String(8))
    decision: Mapped[str] = mapped_column(String(16))
    side: Mapped[str | None] = mapped_column(String(5))
    line: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    estimate: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    confidence: Mapped[str | None] = mapped_column(String(32))
    probability: Mapped[Decimal | None] = mapped_column(Numeric(12, 10))
    book: Mapped[str | None] = mapped_column(String(200))
    basis: Mapped[list | str | None] = mapped_column(JSON)
    detail: Mapped[dict] = mapped_column(JSON)
    locked_at: Mapped[datetime] = mapped_column(UTCDateTime)
    eligible: Mapped[bool]
    exclusion: Mapped[str | None] = mapped_column(String(32))
    __table_args__ = (
        ForeignKeyConstraint(['game_id', 'game_revision'], ['game_revisions.game_id', 'game_revisions.revision']),
        UniqueConstraint('run_id', 'game_id', 'market', 'engine'),
        UniqueConstraint('id', 'game_id', 'game_revision'),
        CheckConstraint("market IN ('spread','total') AND engine IN ('program','model')", name='track'),
        CheckConstraint("decision IN ('recommend','lean','pass','unrecognized','insufficient')", name='decision'),
        CheckConstraint("(market = 'spread' AND side IN ('home','away')) OR "
                        "(market = 'total' AND side IN ('over','under'))", name='side'),
        CheckConstraint('probability BETWEEN 0 AND 1', name='probability'),
        CheckConstraint('eligible = (exclusion IS NULL)', name='eligibility'),
        Index('ix_predictions_history', 'game_id', 'game_revision', 'market', 'engine', 'locked_at'),
    )


class PredictionRef(Base):
    __tablename__ = 'prediction_refs'
    prediction_id: Mapped[UUID] = mapped_column(ForeignKey('predictions.id'), primary_key=True)
    marked_at: Mapped[datetime] = mapped_column(UTCDateTime)


class Result(Base):
    __tablename__ = 'results'
    game_id: Mapped[UUID] = mapped_column(primary_key=True)
    game_revision: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    revision: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    source: Mapped[str] = mapped_column(String(8))
    source_id: Mapped[str] = mapped_column(String(200))
    home_score: Mapped[int]
    away_score: Mapped[int]
    captured_at: Mapped[datetime] = mapped_column(UTCDateTime)
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime)
    source_hash: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(JSON)
    __table_args__ = (
        ForeignKeyConstraint(['game_id', 'game_revision'], ['game_revisions.game_id', 'game_revisions.revision']),
        CheckConstraint('revision > 0 AND home_score >= 0 AND away_score >= 0 AND home_score <> away_score',
                        name='final'),
    )


class ResultWithdrawal(Base):
    """Append a superseding non-final observation without rewriting a historical score."""
    __tablename__ = 'result_withdrawals'
    game_id: Mapped[UUID] = mapped_column(primary_key=True)
    game_revision: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    revision: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime)
    reason: Mapped[str] = mapped_column(String(32))
    __table_args__ = (
        ForeignKeyConstraint(['game_id', 'game_revision', 'revision'],
                             ['results.game_id', 'results.game_revision', 'results.revision']),
    )


class PredictionScore(Base):
    __tablename__ = 'prediction_scores'
    prediction_id: Mapped[UUID] = mapped_column(primary_key=True)
    result_revision: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    game_id: Mapped[UUID]
    game_revision: Mapped[int]
    verdict: Mapped[str] = mapped_column(String(16))
    margin: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    scored_at: Mapped[datetime] = mapped_column(UTCDateTime)
    detail: Mapped[dict] = mapped_column(JSON)
    __table_args__ = (
        ForeignKeyConstraint(['prediction_id', 'game_id', 'game_revision'],
                             ['predictions.id', 'predictions.game_id', 'predictions.game_revision']),
        ForeignKeyConstraint(['game_id', 'game_revision', 'result_revision'],
                             ['results.game_id', 'results.game_revision', 'results.revision']),
    )
