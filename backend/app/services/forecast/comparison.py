"""One row per ticket, never a join to a convenient first/final prediction."""
from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
import json

from sqlalchemy import select, text
from sqlalchemy.orm import defer

from app.models.forecast import AnalysisRun, GameRevision, Prediction, PredictionRef, PredictionScore
from app.models.slots import AnalysisSlot
from app.models.wagers import Wager
from app.services.forecast import archive, references, scoring
from app.services.forecast.rules import confirmed_rules
from app.services.personal_statistics import period_scope
from app.services.wager_games import eastern_day
from app.services.wagers import WagerError, number, transaction


_MATRIX = {('win', 'win'): 'both_right', ('win', 'loss'): 'ai_only',
           ('loss', 'win'): 'personal_only', ('loss', 'loss'): 'both_wrong', ('push', 'push'): 'push'}


def _line(market, side, value):
    # A home -3 and an away +3 are opposite positions on the same spread.
    return -value if market == 'spread' and side == 'away' else value


def _reference(wager, prediction, game, analyzed, active, reasons):
    if not wager.prediction_id:
        reasons.append('注单未明确关联参考判断。')
        return 'incomparable' if analyzed else 'unanalyzed'
    if not prediction:
        reasons.append('未找到注单关联的判断。')
        return 'incomparable'
    if not game or (game.game_id, game.revision) != (prediction.game_id, prediction.game_revision):
        reasons.append('参考判断与当前比赛或赛程版本不一致。')
    if not active:
        reasons.append('参考判断不属于有效的赛前记录。')
    if references.timing_exclusion(prediction, wager.placed_at) == 'not_before_trade':
        reasons.append('参考判断未在成交前完成。')
    if prediction.market != wager.market_type:
        reasons.append('参考玩法与成交玩法不同。')
    if prediction.decision in ('lean', 'pass'):
        reasons.append('AI 观望，未明确推荐。')
        return 'watch'
    if prediction.decision != 'recommend':
        reasons.append('AI 判断未识别或资料不足。')
        return 'incomparable'
    if not scoring._standard_line(prediction.market, prediction.side, prediction.line):
        reasons.append('参考方向或盘口缺失，或不是标准全场盘口。')
        return 'incomparable'
    if prediction.market != wager.market_type or not wager.side:
        return 'incomparable'
    if wager.line is not None and _line(prediction.market, prediction.side, prediction.line) != _line(
            wager.market_type, wager.side, wager.line):
        reasons.append('成交盘口与参考盘口不同。')
    return 'same' if prediction.side == wager.side else 'opposite'


def _compare(w, game, problem, final, confirmed, analyzed, reference, scores):
    p, run, marked, active = reference or (None, None, None, False)
    reasons = []
    if not game:
        reasons.append(problem or '未匹配到唯一的当前比赛。')
    if not w.placed_at:
        reasons.append('缺少实际成交时间。')
    if game and not game.commence_time:
        reasons.append('缺少可核实的开赛时间。')
    elif game and w.placed_at and w.placed_at >= game.commence_time:
        reasons.append('成交时间不在开赛前。')
    if not confirmed:
        reasons.append('本版注单尚未确认标准全场含加时且无提前结算。')
    if w.status == 'void':
        reasons.append('作废注单不比较胜负。')
    standard = scoring._standard_line(w.market_type, w.side, w.line)
    if not standard:
        reasons.append('成交玩法、方向或盘口不全，或不是整数或半分盘口。')
    relation = _reference(w, p, game, analyzed, active, reasons)
    ai = personal = None
    if not final:
        reasons.append('暂无匹配的终场比分。')
    else:
        if standard and confirmed and w.status != 'void':
            personal = scoring._verdict(scoring._margin(w.market_type, w.side, w.line, final))
        if p and p.decision == 'recommend':
            score = scores.get((p.id, final.revision))
            if not score or (score.game_id, score.game_revision) != (final.game_id, final.game_revision):
                reasons.append('参考判断缺少同场最新终场版本的评分。')
            elif score.detail.get('rule') != 'full_game_ot':
                reasons.append('参考评分规则不是标准全场含加时。')
            elif (scoring._standard_line(p.market, p.side, p.line) and score.verdict ==
                  scoring._verdict(scoring._margin(p.market, p.side, p.line, final))):
                ai = score.verdict
            else:
                reasons.append('参考评分与终场复算不一致。')
    outcome = 'excluded' if reasons else _MATRIX[ai, personal]
    return dict(wager_id=w.id, revision=w.revision, game_id=game.game_id if game else None,
                game_revision=game.revision if game else None, game_date=w.game_date,
                home_team=w.home_team, away_team=w.away_team, placed_at=w.placed_at,
                market=w.market_type, side=w.side, line=number(w.line), selection=w.selection, odds=number(w.odds),
                odds_format=w.odds_format, stake=number(w.stake), amount_basis=w.amount_basis, currency=w.currency,
                status=w.status, decision_source=w.decision_source or 'unmarked', relation=relation, outcome=outcome,
                reasons=reasons, prediction_id=w.prediction_id, engine=p.engine if p else None,
                source=run.source if run else None, decision=p.decision if p else None,
                ai_market=p.market if p else None, ai_side=p.side if p else None, ai_line=number(p.line) if p else None,
                book=p.book if p else None, locked_at=p.locked_at if p else None, marked_at=marked,
                ai_verdict=ai, personal_verdict=personal, home_score=final.home_score if final else None,
                away_score=final.away_score if final else None, result_revision=final.revision if final else None,
                rule_confirmed=confirmed)


def _linked(session, ids):
    """Never substitute a different round, even if the final pick has the same side."""
    statement = (select(Prediction, AnalysisRun, PredictionRef.marked_at, AnalysisSlot)
                 .join(AnalysisRun, AnalysisRun.id == Prediction.run_id)
                 .outerjoin(PredictionRef, PredictionRef.prediction_id == Prediction.id)
                 .outerjoin(AnalysisSlot, AnalysisSlot.run_id == AnalysisRun.id)
                 .where(Prediction.id.in_(ids)).options(defer(AnalysisRun.reply), defer(AnalysisSlot.evidence)))
    linked = {}
    for p, run, marked, slot in session.execute(statement):
        if archive._digest(run.snapshot) != run.snapshot_hash:
            raise WagerError(409, 'snapshot_mismatch', '快照摘要不一致，无法核对参考判断。')
        active = p.eligible and run.outcome == 'done' and p.locked_at == run.ended_at
        if run.source == 'daily':
            active = bool(active and slot and slot.state == 'locked' and slot.locked_at == p.locked_at
                          and slot.game_id == p.game_id and slot.game_revision == p.game_revision
                          and slot.engine == p.engine and run.snapshot_hash == slot.snapshot_hash
                          and archive._digest(slot.snapshot) == slot.snapshot_hash
                          and archive._digest(slot.versions) == slot.version_hash)
        elif run.source != 'chat':
            active = False
        linked[p.id] = (p, run, marked, active)
    return linked


def _rows(session, query, period):
    statement = select(Wager).where(Wager.game_date.between(period.start, period.to))
    if query.market:
        statement = statement.where(Wager.market_type == query.market if query.market != 'other'
                                    else Wager.market_type.is_(None))
    if query.decision_source:
        statement = statement.where(Wager.decision_source == query.decision_source if query.decision_source != 'unmarked'
                                    else Wager.decision_source.is_(None))
    wagers = session.scalars(statement.order_by(Wager.game_date.desc(), Wager.id.desc())).all()
    if not wagers:
        return []
    ids = statement.with_only_columns(Wager.prediction_id)
    linked = _linked(session, ids)
    scores = {(s.prediction_id, s.result_revision): s for s in session.scalars(
        select(PredictionScore).where(PredictionScore.prediction_id.in_(ids)))}
    # Lack of linkage is not evidence that no analysis was performed.
    analyzed = set(session.execute(select(Prediction.game_id, Prediction.game_revision, Prediction.market)
                   .join(GameRevision).where(GameRevision.game_date.between(period.start, period.to),
                                             Prediction.eligible.is_(True)).distinct()))
    rules = confirmed_rules(session)
    games, finals, rows = {}, {}, []
    for w in wagers:
        identity = (w.game_date, w.home_team, w.away_team, w.game_ref, w.commence_time)
        if identity not in games:
            games[identity] = scoring._game_for_wager(session, w)
        game, problem = games[identity]
        key = (game.game_id, game.revision) if game else None
        if game and key not in finals:
            finals[key] = scoring._latest(session, game)
        row = _compare(w, game, problem, finals.get(key), (w.id, w.revision) in rules,
                       bool(game and (*key, w.market_type) in analyzed), linked.get(w.prediction_id), scores)
        if (not query.relation or row['relation'] == query.relation) and (
                not query.outcome or row['outcome'] == query.outcome):
            rows.append(row)
    return rows


def _cursor(version, offset):
    return f'{offset}:{archive._digest([version, offset])[:32]}'


def report(query) -> dict:
    now = datetime.now(UTC)
    with transaction() as session:
        if session.get_bind().dialect.name == 'postgresql':
            session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        dates = session.scalars(select(Wager.game_date).distinct()).all() if query.preset == 'all' else []
        period = period_scope(dates, eastern_day(now), query)
        rows = _rows(session, query, period)
    scope = {'from': period.start, 'to': period.to, 'timezone': 'America/New_York'}
    filters = query.model_dump(exclude={'cursor', 'limit', 'version'})
    snapshot = json.dumps([scope, filters, rows], sort_keys=True, default=str, separators=(',', ':'))
    version = sha256(snapshot.encode()).hexdigest()
    offset = int(query.cursor.split(':')[0]) if query.cursor else 0
    if (query.version and query.version != version) or (query.cursor and (
            query.cursor != _cursor(version, offset) or offset >= len(rows))):
        raise WagerError(409, 'stale_comparison', '对比结果或筛选条件已变化，请从第一页刷新。')
    counts = Counter(row['outcome'] for row in rows)
    summary = {name: counts[name] for name in (*_MATRIX.values(), 'excluded')}
    summary.update(wagers=len(rows), strict=len(rows) - counts['excluded'],
                   ai_games=len({r['game_id'] for r in rows if r['outcome'] != 'excluded'}))
    end = offset + query.limit
    return dict(as_of=now, scope=scope, version=version, total=len(rows), summary=summary,
                next_cursor=_cursor(version, end) if end < len(rows) else None, items=rows[offset:end])
