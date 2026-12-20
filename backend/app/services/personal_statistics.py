"""Read current confirmations in one SQL snapshot, never from a page of ledger entries."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
from zoneinfo import ZoneInfo

from sqlalchemy import and_, select
from sqlalchemy.orm import load_only

from app.core.config import get_settings
from app.api import statistics_types as api
from app.models.wagers import Wager, WagerReconciliation
from app.services.reconciliation import calculate
from app.services.wagers import WagerError, transaction

BEIJING = ZoneInfo("Asia/Shanghai")
MARKETS = {"spread": "让分", "total": "大小分", "other": "其他"}


def money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    integer, _, fraction = format(value, "f").partition(".")
    return integer + "." + fraction.rstrip("0").ljust(2, "0")


def inclusion_reasons(metric: api.Metric, *, status: str, confirmed: bool, at: datetime | None,
                      net: Decimal | None, risk: Decimal | None, currency: str | None) -> list[str]:
    """Outcomes follow the current wager status; money requires a current confirmation."""
    if metric not in ("records", "hit_rate", "confirmed_net", "net", "roi", "risk"):
        raise ValueError(f"metric {metric!r} is evaluated by the caller")
    if status == "pending":
        return ["待结算"]
    if metric == "records":
        return []
    if metric == "hit_rate":
        if status in ("push", "void"):
            return ["走盘不计命中率" if status == "push" else "作废不计命中率"]
        return []
    if not confirmed:
        return ["尚未核对"]
    reasons: list[str] = []
    if metric != "confirmed_net" and at is None:
        reasons.append("缺少实际结算时间")
    if net is None:
        reasons.append("缺少已确认的实际净额")
    if metric in ("roi", "risk"):
        if status == "void":
            reasons.append("作废不计投入及 ROI")
        elif risk is None:
            reasons.append("缺少已确认的风险额")
    if currency != "CNY":
        reasons.append("币种不明" if not currency else "非人民币金额")
    return reasons


@dataclass(frozen=True)
class Entry:
    wager: Wager
    confirmed: bool
    at: datetime | None
    net: Decimal | None
    risk: Decimal | None
    currency: str | None

    @property
    def attribution(self) -> tuple[date | None, api.DateSource | None]:
        # A fallback groups results; it never supplies a settlement instant.
        if self.wager.status == "pending":
            return None, None
        if self.at is not None:
            return self.at.astimezone(BEIJING).date(), "settlement"
        if self.wager.commence_time is not None:
            return self.wager.commence_time.astimezone(BEIJING).date(), "commence"
        return self.wager.game_date, "game"

    @property
    def day(self) -> date | None:
        return self.attribution[0]

    @property
    def game(self):
        w = self.wager
        return f"{w.game_date}:{w.home_team}:{w.away_team}"

    @property
    def market(self):
        return self.wager.market_type or "other"

    @property
    def unchecked(self):
        return self.wager.status != "pending" and not self.confirmed

    def reasons(self, metric: api.Metric) -> list[str]:
        status = self.wager.status
        if metric == "unchecked":
            return [] if self.unchecked else ["不属于待核对注单"]
        if metric == "pending":
            if status != "pending":
                return ["已结算"]
            reasons = [] if self.risk is not None else ["待结算风险额未知"]
            if self.currency != "CNY":
                reasons.append("币种不明" if not self.currency else "非人民币金额")
            return reasons
        return inclusion_reasons(metric, status=status, confirmed=self.confirmed, at=self.at,
                                 net=self.net, risk=self.risk, currency=self.currency)


def read_entries() -> list[Entry]:
    with transaction() as session:
        return current_entries(session)


def current_entries(session) -> list[Entry]:
    # Omit private snapshots, free-form notes and audit history from this read.
    c = WagerReconciliation
    query = select(Wager, c.version, c.actual_settled_at, c.actual_net, c.risk_amount, c.currency).outerjoin(
        c, and_(c.wager_id == Wager.id, c.version == Wager.reconciliation_version, c.action == "confirm")
    ).options(load_only(
        Wager.id, Wager.revision, Wager.status, Wager.game_date, Wager.home_team, Wager.away_team,
        Wager.market_type, Wager.market, Wager.selection, Wager.currency, Wager.odds, Wager.odds_format,
        Wager.stake, Wager.amount_basis, Wager.placed_at, Wager.commence_time,
    )).order_by(c.actual_settled_at.asc().nulls_last(), Wager.id)
    entries = []
    for wager, version, at, net, risk, currency in session.execute(query):
        if wager.status == "pending":
            risk = calculate(wager, "pending").risk_amount
        entries.append(Entry(wager, version is not None, at, net, risk, currency if version else wager.currency))
    return entries


def summarize(rows: list[Entry]) -> api.Summary:
    counted = [r for r in rows if not r.reasons("records")]
    statuses = Counter(r.wager.status for r in counted)
    confirmed = [r for r in counted if not r.reasons("confirmed_net")]
    cash = [r for r in confirmed if not r.reasons("net")]
    paired = [r for r in cash if not r.reasons("roi")]
    missing = [r for r in cash if r.risk is None and r.wager.status != "void"]
    risk = sum(r.risk for r in paired) if paired else None
    roi_net = sum(r.net for r in paired) if paired else None
    decisive = statuses["win"] + statuses["loss"]
    return api.Summary(
        count=len(counted), fallback_count=sum(r.at is None for r in counted),
        confirmed_net_count=len(confirmed), confirmed_net=money(sum(r.net for r in confirmed)) if confirmed else None,
        net_count=len(cash), net=money(sum(r.net for r in cash)) if cash else None,
        risk=money(risk), roi_net=money(roi_net), roi_count=len(paired), roi=float(roi_net / risk) if risk else None,
        missing_risk_count=len(missing), missing_risk_net=money(sum(r.net for r in missing)) if missing else None,
        wins=statuses["win"], losses=statuses["loss"], pushes=statuses["push"], voids=statuses["void"],
        hit_rate=statuses["win"] / decisive if decisive else None,
    )


def pending(rows: list[Entry]) -> api.Pending:
    waiting = [r for r in rows if r.wager.status == "pending"]
    known = [r.risk for r in waiting if not r.reasons("pending")]
    return api.Pending(
        count=len(waiting), risk=money(sum(known)) if known else None, unknown_count=len(waiting) - len(known),
        unchecked_count=sum(r.unchecked for r in rows),
        missing_date_count=sum(r.confirmed and r.at is None for r in rows),
        missing_currency_count=sum(r.currency != "CNY" for r in rows),
        missing_net_count=sum(r.confirmed and r.net is None for r in rows),
    )


def snapshot():
    entries = read_entries()
    now = datetime.now(UTC)
    today = now.astimezone(BEIJING).date()
    digest = sha256(f"personal-v2:{today}".encode())
    for row in entries:
        digest.update(f"{row.wager.id}:{row.wager.revision};".encode())
    return entries, now, today, digest.hexdigest()


def period_scope(dates: list[date], today: date, query: api.Period) -> api.Scope:
    start, end = today, today
    if query.start:
        start, end = query.start, query.to
    elif query.preset == "all":
        start, end = min(dates, default=today), max(dates, default=today)
    elif query.preset == "month":
        start = today.replace(day=1)
    elif query.preset == "yesterday":
        start = end = today - timedelta(days=1)
    else:
        days = {"today": 1, "7d": 7, "30d": 30}[query.preset or "30d"]
        start = today - timedelta(days=days - 1)
    if (end - start).days > 36599:
        raise WagerError(422, "validation_error", "日期跨度过大，请缩小统计范围。")
    return api.Scope(start=start, to=end)


def select_period(rows: list[Entry], today: date, query: api.Period) -> tuple[api.Scope, list[Entry]]:
    scope = period_scope([day for r in rows if (day := r.day) is not None], today, query)
    # Only pending rows can appear as undated exclusions across periods.
    selected = [r for r in rows if (not query.market or query.market == r.market)
                and (r.wager.status == "pending" or scope.start <= r.day <= scope.to)]
    return scope, selected


def trend(rows: list[Entry], scope: api.Scope) -> tuple[list[api.Daily], api.Drawdown]:
    totals = defaultdict(Decimal)
    counts = Counter()
    balance = peak = worst = Decimal(0)
    peak_at = None if scope.start == date.min else datetime.combine(scope.start, time.min, BEIJING).astimezone(UTC)
    worst_peak = trough = recovery = None
    for row in rows:
        if row.reasons("net"):
            continue
        totals[row.day] += row.net
        counts[row.day] += 1
        balance += row.net
        if balance >= peak:
            if trough is not None and recovery is None:
                recovery = row.at
            peak, peak_at = balance, row.at
        if peak - balance > worst:
            worst, worst_peak, trough, recovery = peak - balance, peak_at, row.at, None
    points = []
    cumulative = None
    for i in range((scope.to - scope.start).days + 1):
        day = scope.start + timedelta(days=i)
        if day in totals:
            cumulative = (cumulative or Decimal(0)) + totals[day]
        points.append(api.Daily(date=day, net=money(totals.get(day)), cumulative=money(cumulative), count=counts[day]))
    return points, api.Drawdown(amount=money(worst) if counts else None, peak_at=worst_peak,
                                trough_at=trough, recovered_at=recovery)


def streak(rows: list[Entry]) -> api.Streak:
    current, length = None, 0
    longest = {"win": 0, "loss": 0}
    for row in rows:
        if not row.confirmed or row.at is None or row.reasons("hit_rate"):
            continue
        status = row.wager.status
        length = length + 1 if current == status else 1
        current = status
        longest[status] = max(longest[status], length)
    return api.Streak(wins=longest["win"] if current else None, losses=longest["loss"] if current else None,
                      current=current, length=length or None)


def overview(query: api.Period) -> api.Overview:
    rows, now, today, version = snapshot()
    scope, selected = select_period(rows, today, query)
    markets, games = defaultdict(list), defaultdict(list)
    for row in selected:
        if not row.reasons("records"):
            markets[row.market].append(row)
            games[row.game].append(row)
    series, drawdown = trend(selected, scope)
    return api.Overview(
        ai_status='chat_archive' if get_settings().forecast_archive else 'disabled',
        as_of=now, version=version, scope=scope, today_date=today, today=summarize([r for r in rows if r.day == today]),
        summary=summarize(selected), series=series, pending=pending(rows), drawdown=drawdown, streak=streak(selected),
        markets=[api.Group(key=k, label=MARKETS[k], summary=summarize(v)) for k, v in markets.items()],
        games=[api.Group(key=k, label=f"{v[0].wager.game_date} {v[0].wager.away_team} @ {v[0].wager.home_team}",
                         summary=summarize(v)) for k, v in games.items()],
        personal_status="available" if rows else "empty",
    )


def sample(row: Entry, metric: api.Metric, reasons: list[str]) -> api.Sample:
    w = row.wager
    numerator = denominator = None
    if not reasons:
        if metric == "hit_rate":
            numerator, denominator = ("1" if w.status == "win" else "0"), "1"
        elif metric == "roi":
            numerator, denominator = money(row.net), money(row.risk)
        elif metric in ("risk", "pending"):
            numerator = money(row.risk)
        elif metric in ("net", "confirmed_net"):
            numerator = money(row.net)
        else:
            numerator = "1"
    stat_date, date_source = row.attribution
    return api.Sample(
        stat_date=stat_date, date_source=date_source,
        id=w.id, revision=w.revision, game_date=w.game_date, home_team=w.home_team, away_team=w.away_team,
        market=w.market, market_type=row.market, selection=w.selection, status=w.status, confirmed=row.confirmed,
        actual_settled_at=row.at, currency=row.currency, net=money(row.net), risk=money(row.risk),
        included=not reasons, reasons=reasons, numerator=numerator, denominator=denominator,
    )


def _cursor(query: api.SampleQuery, offset: int) -> str:
    criteria = query.model_dump_json(exclude={"limit", "cursor"})
    return f"{offset}:" + sha256(f"{criteria}:{offset}".encode()).hexdigest()[:32]


def samples(query: api.SampleQuery) -> api.Samples:
    rows, now, today, version = snapshot()
    if query.version != version:
        raise WagerError(409, "statistics_stale", "注单或日期已更新，请刷新统计后重试。")
    if query.metric in ("pending", "unchecked"):
        scope = api.Scope(start=None, to=None)
        selected = ([r for r in rows if r.wager.status == "pending"] if query.metric == "pending"
                    else [r for r in rows if r.unchecked])
    else:
        scope, selected = select_period(rows, today, query)
    if query.game:
        selected = [r for r in selected if r.game == query.game]
    matches = []
    for row in selected:
        reasons = row.reasons(query.metric)
        if query.inclusion == "all" or (query.inclusion == "excluded") == bool(reasons):
            matches.append((row, reasons))
    offset = 0
    if query.cursor:
        offset = int(query.cursor.split(":")[0])
        if query.cursor != _cursor(query, offset) or offset >= len(matches):
            raise WagerError(422, "invalid_cursor", "分页条件已改变，请从第一页重新查看。")
    end = offset + query.limit
    return api.Samples(
        as_of=now, version=version, scope=scope, metric=query.metric, summary=summarize(selected), total=len(matches),
        next_cursor=_cursor(query, end) if end < len(matches) else None,
        items=[sample(row, query.metric, reasons) for row, reasons in matches[offset:end]],
    )
