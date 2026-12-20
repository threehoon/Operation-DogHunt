"""Transaction and conflict handling for the local wager ledger."""

import hashlib
import json
import logging
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.wager_inputs import (
    CorrectWager, CreateWager, LedgerPage, ReconciliationEvent, TradeFields, WagerRecord, WagerStatistics,
)
from app.db.session import get_engine, session_scope
from app.models.wagers import Wager, WagerReconciliation
from app.repositories import wagers as repo
from app.schemas.wagers import GameInput, GameSnapshot, ManualGame, WagerSettlement, decimal_text
from app.services import wager_games

logger = logging.getLogger(__name__)


class WagerError(Exception):
    def __init__(self, status: int, code: str, detail: str, current: WagerRecord | None = None, **extra):
        super().__init__(code)
        self.status = status
        self.code = code
        self.detail = detail
        self.current = current
        self.extra = extra


@contextmanager
def transaction():
    try:
        if get_engine().dialect.name != "postgresql":
            raise WagerError(503, "storage_unavailable", "注单存储暂不可用。")
        with session_scope() as session:
            yield session
    except SQLAlchemyError as exc:
        # SQLAlchemy exceptions can contain notes, SQL parameters or a connection URL.
        logger.warning("Wager storage error (%s)", type(exc).__name__)
        raise WagerError(503, "storage_unavailable", "注单存储暂不可用。") from None


def _snapshot(game: GameInput) -> GameSnapshot:
    if isinstance(game, ManualGame):
        return GameSnapshot(**game.model_dump(), game_ref=None, commence_time=None, time_source=None)
    resolved = wager_games.resolve_reference(game.game_ref)
    if resolved is None:
        raise WagerError(409, "game_stale", "赛程已更新，请重新选择比赛。")
    if wager_games.odds_stale(game.game_ref):
        # Recording a new bet against an outdated board would freeze the wrong matchup.
        raise WagerError(409, "odds_stale",
                         "盘口快照已超过 15 分钟，请先在「比赛与盘口」更新盘口，或改用已存赛程、手动录入。")
    return resolved


def number(value: Decimal | None) -> str | None:
    return None if value is None else decimal_text(value)


def event(row: WagerReconciliation) -> ReconciliationEvent:
    values = {field: getattr(row, field) for field in ReconciliationEvent.model_fields}
    return ReconciliationEvent(**{k: number(v) if isinstance(v, Decimal) else v for k, v in values.items()})


def _record(row: Wager, current: WagerReconciliation | None = None, session=None) -> WagerRecord:
    game = GameSnapshot.model_validate(row, from_attributes=True)
    state = "pending" if row.status != "pending" else "insufficient"
    if current is not None:
        state = "confirmed"
        if session is not None and current.snapshot.get('full_game_ot'):
            from app.services.forecast import scoring
            game_ref, problem = scoring._game_for_wager(session, row)
            final = scoring._latest(session, game_ref) if game_ref else None
            if (problem or (not final and game_ref and scoring._last_recorded(session, game_ref))
                    or (final and scoring._standard_line(row.market_type, row.side, row.line)
                        and scoring._verdict(scoring._margin(row.market_type, row.side, row.line, final)) != row.status)):
                state = "discrepancy"
    from app.services.personal_statistics import inclusion_reasons

    confirmed = current is not None
    common = dict(status=row.status, confirmed=confirmed, at=current.actual_settled_at if current else None,
                  net=current.actual_net if current else None, risk=current.risk_amount if current else None,
                  currency=current.currency if current else row.currency)
    counted = not inclusion_reasons("records", **common)
    reasons = inclusion_reasons("net", **common)
    return WagerRecord(
        id=row.id, revision=row.revision, status=row.status, game=game,
        market=row.market, selection=row.selection, notes=row.notes, currency=row.currency,
        line=number(row.line), odds=number(row.odds), stake=number(row.stake),
        created_at=row.created_at, updated_at=row.updated_at, settled_at=row.settled_at,
        **{key: getattr(row, key) for key in TradeFields.model_fields},
        reconciliation=event(current) if current else None, reconciliation_state=state,
        statistics=WagerStatistics(counted=counted, net_counted=not reasons, reasons=reasons),
    )


def trade_snapshot(row: Wager) -> dict:
    return _record(row).model_dump(mode="json", exclude={
        "history", "reconciliation", "reconciliation_state", "statistics", "notes",
    })


def _detail(session: Session, row: Wager) -> WagerRecord:
    history = repo.history(session, row)
    record = _record(row, next((v for v in history if v.version == row.reconciliation_version), None), session)
    record.history = [event(v) for v in history]
    return record


def _database_fields(fields: dict) -> dict:
    return {key: Decimal(value) if value is not None and key in {"line", "odds", "stake"} else value
            for key, value in fields.items()}


def _check_market(market_type: str | None, side: str | None) -> None:
    if market_type and side and ((market_type == "spread") != (side in {"home", "away"})):
        raise WagerError(422, "validation_error", "玩法与方向不匹配。")


def request_hash(values: dict) -> str:
    wire = json.dumps(values, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(wire).hexdigest()


def create(data: CreateWager) -> tuple[WagerRecord, bool]:
    values = data.model_dump(mode="json", exclude={"client_request_id"})
    # Old requests included all seven optional fields (nulls too) and no new keys.
    # Keep the legacy fallback narrow: a new trade field must never be ignored.
    legacy = None
    if not data.model_fields_set.intersection(TradeFields.model_fields):
        legacy = request_hash({k: v for k, v in values.items() if k not in TradeFields.model_fields})
    defaults = {k: v for k, v in {"currency": "CNY", "odds_format": "american"}.items() if k not in data.model_fields_set}
    digest = request_hash({**values, **defaults})
    _check_market(data.market_type, data.side)
    with transaction() as session:
        def replay(existing: Wager) -> tuple[WagerRecord, bool]:
            if existing.request_hash not in (digest, legacy):
                raise WagerError(409, "idempotency_conflict", "此请求标识已用于另一笔录入。")
            return _detail(session, existing), False

        existing = repo.by_request_id(session, data.client_request_id)
        if existing is not None:
            return replay(existing)
        try:
            game = _snapshot(data.game)
        except WagerError:
            # A concurrent create may have committed while the local snapshot was changing.
            existing = repo.by_request_id(session, data.client_request_id)
            if existing is not None:
                return replay(existing)
            raise
        now = datetime.now(timezone.utc)
        if data.prediction_id is not None:
            from app.services.forecast.references import check_link
            check_link(session, data.prediction_id, game, data.market_type)
        fields = _database_fields(data.model_dump(exclude={"client_request_id", "game"}))
        inserted = repo.insert_once(session, {
            **game.model_dump(), **fields, **defaults, "id": uuid4(), "client_request_id": data.client_request_id,
            "request_hash": digest, "status": "pending", "revision": 1,
            "created_at": now, "updated_at": now, "settled_at": None,
        })
        if inserted is not None:
            return _record(inserted), True
        # At READ COMMITTED the next statement can see the winning transaction.
        existing = repo.by_request_id(session, data.client_request_id)
        if existing is None:
            raise WagerError(503, "storage_unavailable", "注单存储暂不可用。")
        return replay(existing)


def list_wagers(game_date: date | None, status: str | None, limit: int, offset: int,
                reconciled: bool | None = None, unchecked: bool = False) -> LedgerPage:
    with transaction() as session:
        rows, total = repo.list_page(session, game_date, status, limit, offset, reconciled, unchecked)
        events = repo.current_events(session, rows)
        return LedgerPage(items=[_record(row, events.get(row.id), session) for row in rows], total=total)


def _current(session: Session, wager_id: UUID, revision: int | None = None) -> Wager:
    row = session.get(Wager, wager_id, populate_existing=True)
    if row is None:
        raise WagerError(404, "not_found", "找不到这笔注单。")
    if revision is not None and row.revision != revision:
        raise WagerError(409, "revision_conflict", "此注单已更新，请核对最新记录。", _detail(session, row))
    return row


def get_wager(wager_id: UUID) -> WagerRecord:
    with transaction() as session:
        return _detail(session, _current(session, wager_id))


def _update(session: Session, row: Wager, values: dict) -> WagerRecord:
    now = datetime.now(timezone.utc)
    # Compare actual values: an editor can resend untouched trade fields with a note.
    affects_result = any(getattr(row, k) != v for k, v in values.items()
                         if k not in {"notes", "decision_source", "prediction_id", "settled_at"})
    invalidation = None
    if row.reconciliation_version is not None and affects_result:
        invalidation = WagerReconciliation(
            wager_id=row.id, version=row.revision + 1, status=row.status, currency=row.currency,
            action="invalidate", actor="local", confirmed_at=now, reason="注单或结算状态已订正，需重新核对。",
            discrepancy=False, snapshot=trade_snapshot(row),
        )
        values["reconciliation_version"] = None
    updated = repo.compare_and_swap(session, row.id, row.revision, now, values)
    if updated is None:
        _current(session, row.id, row.revision)
        raise WagerError(503, "storage_unavailable", "注单存储暂不可用。")
    if invalidation:
        session.add(invalidation)
    return _detail(session, updated)


def correct(wager_id: UUID, data: CorrectWager) -> WagerRecord:
    with transaction() as session:
        row = _current(session, wager_id, data.revision)
        values = _database_fields(data.model_dump(exclude_unset=True, exclude={"revision", "game"}))
        _check_market(values.get("market_type", row.market_type), values.get("side", row.side))
        game = _snapshot(data.game) if data.game is not None else row
        if data.game is not None:
            values.update(game.model_dump())
        key = values.get('prediction_id', row.prediction_id)
        market = values.get('market_type', row.market_type)
        if key is not None and (data.game is not None or key != row.prediction_id or market != row.market_type):
            from app.services.forecast.references import check_link
            check_link(session, key, game, market)
        return _update(session, row, values)


def settle(wager_id: UUID, data: WagerSettlement) -> WagerRecord:
    with transaction() as session:
        row = _current(session, wager_id, data.revision)
        return _update(session, row, repo.settlement_values(data.status, datetime.now(timezone.utc)))
