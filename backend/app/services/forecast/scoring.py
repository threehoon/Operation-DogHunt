"""Import saved NBA finals only. A wager suggestion never updates the ledger."""
import re
from collections import Counter
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.scoring_types import RefreshReport, Suggestion
from app.models.forecast import Game, GameAlias, GameRevision, Prediction, PredictionScore, Result, ResultWithdrawal
from app.models.wagers import Wager, WagerReconciliation
from app.schemas.wagers import ODDS_REF, REF_PATTERN
from app.services.forecast.identity import compatible
from app.services.forecast.archive import _digest, _lock_archive, _utc, resolve_game
from app.services.odds.schedule import load_schedule
from app.services.reconciliation import calculate
from app.services.wager_games import TEAM_CODE, eastern_day
from app.services.wagers import WagerError, number, transaction


def _standard_line(market: str | None, side: str | None, line: Decimal | None) -> bool:
    sides = {'spread': ('home', 'away'), 'total': ('over', 'under')}
    return (side in sides.get(market, ()) and line is not None and line * 2 % 1 == 0
            and (market != 'total' or line > 0))


def _margin(market: str, side: str, line: Decimal, final: Result) -> Decimal:
    if market == 'spread' and side in ('home', 'away'):
        lead = final.home_score - final.away_score
        return line + (lead if side == 'home' else -lead)
    if market == 'total' and side in ('over', 'under'):
        gap = final.home_score + final.away_score - line
        return gap if side == 'over' else -gap
    raise ValueError('unknown market or side')


def _verdict(margin: Decimal) -> str:
    return 'win' if margin > 0 else 'loss' if margin < 0 else 'push'


def _score(session: Session, result: Result) -> int:
    """One row per locked directional judgment and score revision, never an inferred side."""
    existing = select(PredictionScore.prediction_id).where(
        PredictionScore.result_revision == result.revision, PredictionScore.prediction_id == Prediction.id)
    candidates = select(Prediction).where(
        Prediction.game_id == result.game_id, Prediction.game_revision == result.game_revision,
        Prediction.eligible.is_(True), Prediction.side.is_not(None), Prediction.line.is_not(None),
        Prediction.decision.in_(('lean', 'recommend', 'pass')), Prediction.locked_at < result.captured_at,
        ~existing.exists())
    count = 0
    for prediction in session.scalars(candidates):
        if not _standard_line(prediction.market, prediction.side, prediction.line):
            continue
        margin = _margin(prediction.market, prediction.side, prediction.line, result)
        session.add(PredictionScore(prediction_id=prediction.id, game_id=result.game_id,
                                    game_revision=result.game_revision, result_revision=result.revision,
                                    margin=margin, verdict=_verdict(margin), scored_at=datetime.now(UTC),
                                    detail={'rule': 'full_game_ot', 'engine': prediction.engine,
                                            'decision': prediction.decision, 'line': number(prediction.line),
                                            'side': prediction.side, 'market': prediction.market}))
        count += 1
    return count


def active_result():
    # Also exclude all older revisions, even if only the most recent was withdrawn.
    w = ResultWithdrawal
    return ~select(w.revision).where(w.game_id == Result.game_id, w.game_revision == Result.game_revision,
                                     w.revision >= Result.revision).exists()


def _latest(session: Session, game: GameRevision) -> Result | None:
    return session.scalar(select(Result).filter_by(game_id=game.game_id, game_revision=game.revision)
                          .where(active_result()).order_by(Result.revision.desc()).limit(1))


def _last_recorded(session: Session, game: GameRevision) -> Result | None:
    return session.scalar(select(Result).filter_by(game_id=game.game_id, game_revision=game.revision)
                          .order_by(Result.revision.desc()).limit(1))


def _snapshot_time(snapshot: dict | None) -> datetime:
    if not snapshot or not isinstance(snapshot.get('games'), list) or not isinstance(snapshot.get('dates'), list):
        raise WagerError(409, 'schedule_unavailable', '没有可用的本机赛程，请先核对已保存的赛程。')
    fetched = _utc(snapshot.get('fetched_at'))
    captured = _utc(snapshot.get('capture_completed_at', snapshot.get('fetched_at')))
    if fetched > captured or captured > datetime.now(UTC) or snapshot.get('provider') != 'BALLDONTLIE':
        raise WagerError(409, 'schedule_invalid', '本机赛程的来源或采集时间异常。')
    return captured


def _match(row: dict) -> tuple:
    return tuple(str(row.get(key)) for key in ('date', 'home', 'away'))


def _final(row: dict, dates: list, captured: datetime) -> dict | None:
    if (type(row.get('id')) is not int or not 0 < row['id'] < 10**58 or row.get('postponed')
            or not re.fullmatch(r'Final(?:/\d*OT)?', str(row.get('status')), re.I)
            or row.get('status_state', 'final') != 'final' or row.get('date') not in dates):
        return None
    home, away = row.get('home_score'), row.get('away_score')
    if type(home) is not int or type(away) is not int or not (0 <= home <= 999 and 0 <= away <= 999) or home == away:
        return None
    try:
        day = date.fromisoformat(row['date'])
        teams = TEAM_CODE[row['home']], TEAM_CODE[row['away']]
        start = _utc(row['starts_at']) if row.get('starts_at') is not None else None
    except (KeyError, ValueError, TypeError, WagerError):
        return None
    if (teams[0] == teams[1] or day.isoformat() != row['date'] or day > eastern_day(captured)
            or (start and (start >= captured or eastern_day(start) != day))):
        return None
    return dict(game_date=day, home_team=teams[0], away_team=teams[1], commence_time=start,
                source='bdl', source_id=str(row['id']))


def _import_final(session: Session, row: dict, identity: dict, report: RefreshReport) -> None:
    game = resolve_game(session, **identity, observed_at=report.captured_at)
    if game.commence_time and game.commence_time >= report.captured_at:
        raise WagerError(409, 'premature_final', '赛程采集时比赛尚未开始。')
    latest = _last_recorded(session, game)
    scores = row['home_score'], row['away_score']
    state = session.get(Game, game.game_id)
    watermark = state.result_observed_at
    unchanged = (latest and (latest.home_score, latest.away_score) == scores and
                 not session.get(ResultWithdrawal, (game.game_id, game.revision, latest.revision)))
    if not unchanged and watermark and report.captured_at <= watermark:
        raise WagerError(409, 'stale_result', '比分变化缺少较新的采集记录。')
    if not watermark or report.captured_at > watermark:
        state.result_observed_at = report.captured_at
    if unchanged:
        report.unchanged += 1
        report.scored += _score(session, latest)
        return
    snapshot = {key: row[key] for key in ('id', 'date', 'home', 'away', 'status', 'home_score', 'away_score',
                                          'starts_at') if key in row}
    result = Result(game_id=game.game_id, game_revision=game.revision, revision=latest.revision + 1 if latest else 1,
                    source='bdl', source_id=identity['source_id'], home_score=scores[0], away_score=scores[1],
                    captured_at=report.captured_at, recorded_at=datetime.now(UTC), snapshot=snapshot,
                    source_hash=_digest(snapshot))
    session.add(result)
    session.flush()
    if latest:
        report.revised += 1
    else:
        report.added += 1
    report.scored += _score(session, result)


def _withdraw(session: Session, row: dict, report: RefreshReport) -> None:
    # Only a positively identified source can invalidate a prior final.
    if type(row.get('id')) is not int:
        return
    alias = session.get(GameAlias, ('bdl', str(row['id'])))
    if not alias:
        try:
            day = date.fromisoformat(row['date'])
            raw_tip = row.get('starts_at') or (row.get('status') if 'T' in str(row.get('status')) and
                                                 str(row.get('status'))[:4].isdigit() else None)
            tip = _utc(raw_tip) if raw_tip else None
            if (not 0 < row['id'] < 10**58 or day > eastern_day(report.captured_at)
                    or tip and tip >= report.captured_at or not row.get('status')
                    or row.get('postponed') or str(row.get('status')).lower() in ('ppd', 'tbd', 'postponed', 'cancelled')):

                return
            with session.begin_nested():
                game = resolve_game(session, game_date=day, home_team=row['home'], away_team=row['away'],
                                    commence_time=tip, source='bdl', source_id=str(row['id']),
                                    observed_at=report.captured_at)
                session.get(Game, game.game_id).result_observed_at = report.captured_at
        except (KeyError, ValueError, TypeError, WagerError):
            pass
        return
    state = session.get(Game, alias.game_id)
    game = session.get(GameRevision, (state.id, state.current_revision))
    if ((TEAM_CODE.get(row.get('home')), TEAM_CODE.get(row.get('away'))) != (game.home_team, game.away_team)
            or state.result_observed_at and report.captured_at <= state.result_observed_at):
        return
    latest = _latest(session, game)
    state.result_observed_at = report.captured_at
    if latest:
        session.add(ResultWithdrawal(game_id=state.id, game_revision=game.revision, revision=latest.revision,
                                     observed_at=report.captured_at,
                                     reason='postponed' if row.get('postponed') else 'not_final'))
        report.withdrawn += 1


def refresh_results() -> RefreshReport:
    return import_results(load_schedule())


def import_results(snapshot: dict) -> RefreshReport:
    report = RefreshReport(captured_at=_snapshot_time(snapshot))
    # Check unique IDs AND matchups before filtering out non-finals. A second
    # in-progress game cannot be silently discarded to force a unique match.
    rows = [row for row in snapshot['games'] if isinstance(row, dict)]
    report.skipped = len(snapshot['games']) - len(rows)
    rows.extend(r for r in snapshot.get('postponements', []) if isinstance(r, dict) and r.get('postponed'))
    ids = Counter(str(row.get('id')) for row in rows)
    matches = Counter(map(_match, rows))
    with transaction() as session:
        _lock_archive(session)
        for row in rows:
            identity = _final(row, snapshot['dates'], report.captured_at)
            if not identity or ids[str(row['id'])] != 1 or matches[_match(row)] != 1:
                if (not identity and matches[_match(row)] == 1 and ids[str(row.get('id'))] == 1 and row.get('date') in snapshot['dates']
                        and isinstance(row.get('home'), str) and isinstance(row.get('away'), str)):
                    _withdraw(session, row, report)
                report.skipped += 1
                continue
            try:
                # A rejected ID must not leave an alias or a half-created game.
                with session.begin_nested():
                    _import_final(session, row, identity, report)
            except WagerError as error:
                if error.status != 409:
                    raise
                report.skipped += 1
    return report


def _game_for_wager(session: Session, wager: Wager) -> tuple[GameRevision | None, str | None]:
    games = select(GameRevision).join(Game, (Game.id == GameRevision.game_id) & (
        Game.current_revision == GameRevision.revision)).filter(
            GameRevision.game_date == wager.game_date, GameRevision.home_team == wager.home_team,
            GameRevision.away_team == wager.away_team)
    candidates = session.scalars(games.limit(2)).all()
    if len(candidates) > 1:
        return None, '当日有多场相同对阵，需人工核对。'
    game = candidates[0] if candidates else None
    if wager.game_ref:
        if REF_PATTERN.fullmatch(wager.game_ref):
            source, key = 'bdl', wager.game_ref.split(':')[2]
        elif odds := ODDS_REF.fullmatch(wager.game_ref):
            source, key = 'odds', odds[1]
        else:
            return None, '无法确认原始比赛编号。'
        alias = session.get(GameAlias, (source, key))
        if alias and (not game or game.game_id != alias.game_id):
            return None, '原比赛已改期或对阵发生变化。'
        if game and not alias and session.scalar(select(GameAlias).filter_by(game_id=game.game_id, source=source)):
            return None, '同一来源的比赛编号不一致。'
    if (game and wager.commence_time and game.commence_time and game.commence_time != wager.commence_time
            and not (wager.time_source == 'odds' and game.source == 'bdl'
                     and compatible(game.commence_time, wager.commence_time))):
        return None, '开赛时间已变更，请人工核对原注单。'
    return game, None


def local_final_available(row: Wager) -> bool:
    snapshot = load_schedule()
    try:
        captured = _snapshot_time(snapshot)
    except WagerError:
        return False
    return any(isinstance(item, dict) and item.get('date') == row.game_date.isoformat()
               and TEAM_CODE.get(item.get('home')) == row.home_team and TEAM_CODE.get(item.get('away')) == row.away_team
               and _final(item, snapshot['dates'], captured) for item in snapshot['games'])


def _needs_refresh(game: GameRevision, result: Result, observed: datetime | None) -> bool:
    """Do not reuse a stored final after a local correction or withdrawal. Never write on GET."""
    snapshot = load_schedule()
    if not snapshot:
        return False
    if (game.game_date.isoformat() not in snapshot.get('dates', [])
            and not any(isinstance(row, dict) and str(row.get('id')) == result.source_id
                        for row in snapshot.get('games', []))):
        return False
    try:
        captured = _snapshot_time(snapshot)
    except WagerError:
        return True
    if captured < (observed or result.captured_at):
        return False
    candidates = [row for row in snapshot['games'] if isinstance(row, dict) and (
        str(row.get('id')) == result.source_id or _match(row) == _match(result.snapshot))]
    if len(candidates) != 1:
        return True
    row = candidates[0]
    identity = _final(row, snapshot['dates'], captured)
    return (not identity or identity['source_id'] != result.source_id or _match(row) != _match(result.snapshot)
            or (identity['commence_time'] is not None and identity['commence_time'] != game.commence_time)
            or (row['home_score'], row['away_score']) != (result.home_score, result.away_score))


def suggestion(wager_id: UUID, rule: str | None = None) -> Suggestion:
    with transaction() as session:
        wager = session.get(Wager, wager_id)
        if not wager:
            raise WagerError(404, 'not_found', '找不到这笔注单。')
        current = (session.get(WagerReconciliation, (wager.id, wager.reconciliation_version))
                   if wager.reconciliation_version else None)
        actual = current.actual_net if current else None
        info = dict(wager_id=wager.id, revision=wager.revision, currency=wager.currency, actual_net=number(actual))
        game, reason = _game_for_wager(session, wager)
        if reason:
            return Suggestion(**info, state='manual', reason=reason)
        result = _latest(session, game) if game else None
        if not result or _needs_refresh(game, result, session.get(Game, game.game_id).result_observed_at):
            return Suggestion(**info, state='pending', reason='暂无匹配的有效终场，请核对本机赛程后刷新。')
        info.update(source=result.source, source_id=result.source_id, result_revision=result.revision,
                    captured_at=result.captured_at, home_score=result.home_score, away_score=result.away_score)
        if rule != 'full_game_ot' or wager.status == 'void':
            return Suggestion(**info, state='manual', reason='仅核算含加时的标准全场，作废、提前或特殊结算请人工核对。')
        if not _standard_line(wager.market_type, wager.side, wager.line):
            return Suggestion(**info, state='manual', reason='请核实玩法、方向和标准全场整数或半分盘口。')
        status = _verdict(_margin(wager.market_type, wager.side, wager.line, result))
        theoretical = calculate(wager, status).net if wager.currency else None
        difference = actual - theoretical if actual is not None and theoretical is not None else None
        conflict = bool(difference) or wager.status not in ('pending', status)
        state, reason = 'ready', None
        if conflict:
            state, reason = 'discrepancy', '赛果或理论净额与原记录不一致，请人工复核。'
        elif theoretical is None:
            state, reason = 'manual', '请核实币种、金额含义及标准美式赔率，暂不推算金额。'
        return Suggestion(**info, state=state, reason=reason, status=status, calculated_net=number(theoretical),
                          difference=number(difference), discrepancy=conflict)
