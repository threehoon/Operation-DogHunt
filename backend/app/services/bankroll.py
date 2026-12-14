"""Read trade-day risk independently of the optional all-time CNY ledger."""

from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import select, text

from app.api import bankroll_types as api
from app.api.statistics_types import Period
from app.models.bankroll import BankrollEvent
from app.services.personal_statistics import BEIJING, Entry, current_entries, money, pending, period_scope, summarize
from app.services.reconciliation import calculate
from app.services.wagers import WagerError, transaction


def _amount(value: str | None) -> Decimal | None:
    return Decimal(value) if value is not None else None


def _settings(command: api.Settings) -> dict:
    return dict(enabled=command.enabled, initial_balance=_amount(command.initial_balance),
                daily_count=command.thresholds.daily_count, daily_risk=_amount(command.thresholds.daily_risk),
                game_share=command.thresholds.game_share)


def _receipt(event: BankrollEvent) -> api.Receipt:
    return api.Receipt(client_request_id=event.client_request_id, revision=event.revision, kind=event.kind)


def record(command: api.Settings | api.Transfer) -> api.Receipt:
    values = _settings(command) if isinstance(command, api.Settings) else {"amount": Decimal(command.amount)}
    with transaction() as session:
        # One local account. A row lock cannot serialize two competing *first* writes.
        # This transaction lock serializes appenders, including retries, without blocking reads.
        session.execute(text("LOCK TABLE bankroll_events IN SHARE ROW EXCLUSIVE MODE"))
        saved = session.scalar(select(BankrollEvent).where(BankrollEvent.client_request_id == command.client_request_id))
        if saved:
            if (saved.kind != command.kind or saved.revision != command.revision + 1
                    or any(getattr(saved, key) != value for key, value in values.items())):
                raise WagerError(409, "idempotency_conflict", "此请求编号已用于另一笔操作。")
            return _receipt(saved)
        last = session.scalar(select(BankrollEvent).order_by(BankrollEvent.revision.desc()).limit(1))
        if command.revision != (last.revision if last else 0):
            raise WagerError(409, "revision_conflict", "资金账本已更新，请刷新后再核对。")
        if isinstance(command, api.Settings):
            opening = last.initial_balance if last else None
            if opening is not None and opening != values["initial_balance"]:
                raise WagerError(409, "initial_locked", "初始余额已固定，请通过转入或转出记录变动。")
            if opening is None and not command.enabled and command.initial_balance is not None:
                raise WagerError(422, "validation_error", "请在首次开启账本时设置初始余额。")
        else:
            if not last or not last.enabled:
                raise WagerError(409, "ledger_disabled", "请先开启资金账本。")
            values.update(enabled=True, initial_balance=last.initial_balance, daily_count=last.daily_count,
                          daily_risk=last.daily_risk, game_share=last.game_share)
        event = BankrollEvent(revision=command.revision + 1, client_request_id=command.client_request_id,
                              kind=command.kind, created_at=datetime.now(UTC), **values)
        session.add(event)
        session.flush()
        return _receipt(event)


def _ledger(events: list[BankrollEvent], rows: list[Entry]) -> api.Ledger:
    transfers = [api.Movement(kind=e.kind, client_request_id=e.client_request_id, amount=money(e.amount),
                              created_at=e.created_at) for e in events if e.kind != "settings"]
    deposits = sum((e.amount for e in events if e.kind == "deposit"), Decimal(0))
    withdrawals = sum((e.amount for e in events if e.kind == "withdrawal"), Decimal(0))
    net = summarize(rows).net
    waiting = pending(rows)
    unconfirmed = sum(1 for r in rows if r.wager.status != "pending" and r.reasons("net"))
    balance = available = None
    if not unconfirmed:
        # No settled rows means no change to opening cash, not a fabricated performance sample.
        balance = events[0].initial_balance + deposits - withdrawals + Decimal(net or "0")
        if not waiting.unknown_count:
            available = balance - Decimal(waiting.risk or "0")
    return api.Ledger(deposits=money(deposits), withdrawals=money(withdrawals), net=net,
                      pending_risk=waiting.risk if waiting.count else "0.00", unknown_count=waiting.unknown_count,
                      unconfirmed_count=unconfirmed, balance=money(balance), available=money(available), transfers=transfers)


def _trade_day(day: date, rows: list[Entry], thresholds: api.Thresholds, previous: Decimal | None) -> api.TradeDay:
    games = Counter(r.game for r in rows)
    game, count = games.most_common(1)[0]
    game_date, home, away = game.split(":")
    share = count / len(rows)
    amounts = []
    for row in rows:
        if row.currency == "CNY":
            risk = row.risk if row.risk is not None else calculate(row.wager, "pending").risk_amount
            if risk is not None:
                amounts.append(risk)
    risk = sum(amounts) if amounts else None
    unknown = len(rows) - len(amounts)
    change = risk - previous if not unknown and previous is not None else None
    alerts = []
    if thresholds.daily_count and len(rows) >= thresholds.daily_count:
        alerts.append("当日成交笔数达到提醒值")
    if thresholds.daily_risk and risk is not None and risk >= Decimal(thresholds.daily_risk):
        alerts.append("当日已知风险额达到提醒值")
    if thresholds.game_share and share >= thresholds.game_share:
        alerts.append("单场成交笔数占比达到提醒值")
    return api.TradeDay(date=day, count=len(rows), risk=money(risk), unknown_count=unknown, change=money(change),
                        top_game=f"{game_date} {away} @ {home}", game_share=share, alerts=alerts)


def report(query: Period, rows: list[Entry], events: list[BankrollEvent], now: datetime) -> api.Bankroll:
    latest = events[0] if events else None
    thresholds = api.Thresholds(daily_count=latest.daily_count if latest else None,
                                daily_risk=money(latest.daily_risk) if latest else None,
                                game_share=latest.game_share if latest else None)
    grouped = defaultdict(list)
    missing = 0
    for row in rows:
        if query.market and row.market != query.market:
            continue
        if row.wager.placed_at is None:
            missing += 1
        else:
            grouped[row.wager.placed_at.astimezone(BEIJING).date()].append(row)
    scope = period_scope(list(grouped), now.astimezone(BEIJING).date(), query)
    days = []
    previous = None
    for day in sorted(grouped):
        if scope.start <= day <= scope.to:
            point = _trade_day(day, grouped[day], thresholds, previous)
            days.append(point)
            previous = None if point.unknown_count else _amount(point.risk)
    enabled = bool(latest and latest.enabled)
    return api.Bankroll(as_of=now, scope=scope, revision=latest.revision if latest else 0, enabled=enabled,
                        initial_balance=money(latest.initial_balance) if latest else None, thresholds=thresholds,
                        missing_placed_count=missing, days=days, ledger=_ledger(events, rows) if enabled else None)


def overview(query: Period) -> api.Bankroll:
    with transaction() as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        events = list(session.scalars(select(BankrollEvent).order_by(BankrollEvent.revision.desc())))
        rows = current_entries(session)
    return report(query, rows, events, datetime.now(UTC))
