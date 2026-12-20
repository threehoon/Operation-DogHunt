"""手动查看已保存的每日预测：只读数据库，不取数、不调用模型、不写账本或调度状态。"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Iterator
from uuid import UUID

from sqlalchemy import and_, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.session import get_sessionmaker
from app.models.forecast import AnalysisRun, Game, GameAlias, GameRevision, Prediction
from app.models.forecast_budget import BudgetClaim
from app.models.learning import LearningCase, LearningDay
from app.models.slots import AnalysisSlot
from app.services.forecast import daily_auto, pregame, protocol
from app.services.odds.schedule import TEAM_BY_ABBR
from app.services.wager_games import TEAM_CODE

READ_ERROR = '已保存的预测记录暂时无法读取，请稍后重试。'


class HistoryUnavailableError(Exception):
    """读取历史预测的数据库不可用；不向调用方暴露数据库细节。"""


@contextmanager
def _read_session() -> Iterator[Session]:
    session = get_sessionmaker()()
    sqlite_read_only = False
    try:
        dialect = session.get_bind().dialect.name
        if dialect == 'postgresql':
            # 让数据库拒绝这条事务里的任何写入，而不只依赖调用方的自觉。
            session.execute(text('SET TRANSACTION READ ONLY'))
        elif dialect == 'sqlite':
            # 离线测试和本地查询也拒绝写入；连接会回池，结束时必须恢复。
            session.execute(text('PRAGMA query_only = ON'))
            sqlite_read_only = True
        yield session
    finally:
        clean = True
        try:
            session.rollback()
        except Exception:
            session.invalidate()
            clean = False
        if sqlite_read_only and clean:
            try:
                session.execute(text('PRAGMA query_only = OFF'))
                session.rollback()
            except SQLAlchemyError:
                session.invalidate()
        session.close()


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _iso(value: datetime | None) -> str | None:
    return _utc(value).isoformat() if value is not None else None


def _day_value(value: object) -> date:
    if type(value) is not str or len(value) != 10:
        raise ValueError('invalid day')
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError('invalid day')
    return parsed


def _empty_markets() -> dict:
    return {'spread': None, 'total': None}


def _market_pair(predictions: dict[str, Prediction], has_run: bool) -> dict:
    if not has_run:
        return _empty_markets()
    return {market: daily_auto._market_view(predictions.get(market)) for market in ('spread', 'total')}


def _rules_view(program: AnalysisSlot, run: AnalysisRun | None,
                predictions: dict[str, Prediction]) -> dict:
    """只按已保存的档位/运行投影，不读取当前时钟、调度状态或设置。"""
    state = program.state
    if run is not None:
        if run.outcome == 'done':
            status, label, message = 'completed', '已完成', None
        else:
            status, label, message = 'failed', '失败', '规则引擎未能完成本场预测。'
    elif state in ('locked', 'late'):
        # 快照/锁定记录已经落库但还没有已完成的结果；不能把本次查询当成仍会继续运行。
        status, label, message = 'not_generated', '未生成', '已保存赛前快照，尚无已保存的规则结论。'
    elif state == 'pending':
        status, label, message = 'not_generated', '未生成', '已登记规则分析档位，尚无已保存的结论。'
    elif state == 'missing':
        if program.reason == 'unknown_start':
            message = '开赛时间尚未确认，未生成本场预测。'
        else:
            message = '已过分析截止时间，未生成本场预测。'
        status, label = 'not_generated', '未生成'
    elif state == 'superseded':
        status, label, message = 'not_generated', '未生成', '赛程已变更，原分析档位失效。'
    elif state == 'failed':
        status, label, message = 'failed', '失败', '规则引擎计算失败。'
    elif state == 'disabled':
        status, label, message = 'not_generated', '未生成', '本场规则引擎未启用。'
    else:
        status, label, message = 'not_generated', '未生成', '尚无已保存的规则结论。'
    has_run = run is not None and run.outcome == 'done'
    return {
        'status': status, 'label': label, 'message': message, 'reason': program.reason,
        'markets': _market_pair(predictions, has_run),
        'generated_at': _iso(run.ended_at) if has_run and run is not None else None,
        'message_for_game': message,
    }


def _text_value(source: dict[str, Any], key: str) -> str | None:
    value = source.get(key)
    return value if isinstance(value, str) and value else None


def _ai_view(slot: AnalysisSlot | None, run: AnalysisRun | None, claim: BudgetClaim | None,
             predictions: dict[str, Prediction]) -> dict:
    """AI 档位只反映登记时保存的状态和结果，不读取当前开关、审批或内存跳过记录。"""
    state, state_label, message = 'unavailable', '暂无可用', 'AI 分析暂不可用；仅规则结论计入统计。'
    if run is not None:
        if run.outcome == 'done':
            late = slot is not None and (
                slot.state == 'late' or (
                    slot.deadline is not None and run.ended_at is not None
                    and _utc(run.ended_at) > _utc(slot.deadline)))
            if late:
                state, state_label = 'late', '晚于截止'
                message = 'AI 分析晚于截止时间，未计入有效预测；仅规则结论计入统计。'
            else:
                state, state_label, message = 'done', '已完成', None
        elif run.outcome == 'timeout':
            state, state_label = 'timeout', '超时'
            message = 'AI 调用超时，未生成有效分析；仅规则结论计入统计。'
        else:
            state, state_label = 'failed', '失败'
            message = 'AI 调用失败，未生成有效分析；仅规则结论计入统计。'
    elif claim is not None and claim.state == 'reserved':
        # 预留没有结算时间，无法据此判断“现在仍在调用”。只报告尚无已保存结果。
        state, state_label = 'pending', '尚无结果'
        message = '已预留一次 AI 复核，尚无已保存的分析结果；仅规则结论计入统计。'
    elif claim is not None and claim.state in ('timeout', 'failed'):
        if claim.state == 'timeout':
            state, state_label = 'timeout', '超时'
            message = 'AI 调用超时，未生成有效分析；仅规则结论计入统计。'
        else:
            state, state_label = 'failed', '失败'
            message = 'AI 调用失败，未生成有效分析；仅规则结论计入统计。'
    elif slot is None:
        state, state_label, message = 'not_recorded', '未保存', '该场没有已保存的 AI 档位记录。'
    elif slot.state == 'disabled':
        state, state_label = 'disabled', '已停用'
        message = '本场登记时未启用 AI 分析，仅显示规则结论。'
    elif slot.state == 'missing':
        state, state_label = 'missed', '未生成'
        message = ('开赛时间尚未确认，未调用模型；仅规则结论计入统计。' if slot.reason == 'unknown_start'
                   else '已过 AI 分析截止时间，未调用模型；仅规则结论计入统计。')
    elif slot.state == 'failed':
        state, state_label = 'failed', '失败'
        message = 'AI 调用失败，未生成有效分析；仅规则结论计入统计。'
    elif slot.state == 'late':
        state, state_label = 'late', '晚于截止'
        message = 'AI 分析晚于截止时间，未计入有效预测；仅规则结论计入统计。'
    elif slot.state == 'superseded':
        state, state_label, message = 'missed', '未生成', '赛程已变更，原 AI 档位失效。'
    elif slot.state == 'locked':
        state, state_label = 'failed', '失败'
        message = 'AI 未能生成有效分析；仅规则结论计入统计。'
    elif slot.state == 'pending':
        state, state_label = 'pending', '尚无结果'
        if slot.staged_at is not None:
            message = '已保存 AI 快照，尚无已保存的分析结果；仅规则结论计入统计。'
        elif slot.deadline is None:
            message = '开赛时间尚未确认，尚无已保存的 AI 分析结果；仅规则结论计入统计。'
        else:
            message = '已登记 AI 分析档位，尚无已保存的分析结果；仅规则结论计入统计。'

    source: dict[str, Any] = slot.versions if slot is not None and isinstance(slot.versions, dict) else {}
    knowledge = source.get('knowledge')
    has_run = run is not None and run.outcome == 'done'
    return {
        'state': state, 'state_label': state_label, 'message': message,
        # 这些布尔值描述只读快照，不代表现在可以触发 AI。历史视图不提供任何运行操作。
        'will_use_ai': False, 'enabled': slot is not None and slot.state != 'disabled', 'ready': False,
        'blocked_reason': None, 'blocked_message': None,
        'generated_at': _iso(run.ended_at) if has_run and run is not None else None,
        'outcome': run.outcome if run is not None else None,
        'model': _text_value(source, 'model'),
        'prompt_version': _text_value(source, 'prompt_version'),
        'prompt_sha256': _text_value(source, 'prompt_sha256'),
        'knowledge': knowledge if isinstance(knowledge, dict) else None,
        'answer': run.reply if has_run and run is not None else None,
        'markets': _market_pair(predictions, has_run),
    }


def _selected_slots(session: Session, day: date) -> dict[UUID, tuple[AnalysisSlot, AnalysisSlot | None]]:
    """同一比赛日里每场取一份主档位与 AI 档位；只读游戏当前修订与已保存档位。"""
    slots = list(session.scalars(
        select(AnalysisSlot).join(GameRevision, and_(
            AnalysisSlot.game_id == GameRevision.game_id,
            AnalysisSlot.game_revision == GameRevision.revision,
        )).where(
            GameRevision.game_date == day,
            AnalysisSlot.protocol == protocol.PROTOCOL,
            AnalysisSlot.offset_minutes == protocol.PRIMARY,
        )))
    game_ids = {slot.game_id for slot in slots}
    if not game_ids:
        return {}
    current = dict(session.execute(select(Game.id, Game.current_revision).where(Game.id.in_(game_ids))).all())
    grouped: dict[tuple[UUID, int, str, datetime], dict[str, AnalysisSlot]] = {}
    for slot in slots:
        grouped.setdefault((slot.game_id, slot.game_revision, slot.version_hash, slot.registered_at), {})[
            slot.engine] = slot
    latest: dict[UUID, tuple[AnalysisSlot, AnalysisSlot | None]] = {}
    latest_key: dict[UUID, tuple[int, datetime, str, int]] = {}
    for (game_id, revision, version_hash, registered_at), pair in grouped.items():
        program = pair.get('program')
        if program is None:
            continue
        is_current = current.get(game_id) == revision
        committed = (program.locked_at is not None or program.run_id is not None
                     or program.state in ('locked', 'late'))
        # 与今日视图相同：当前修订的已提交结论优先，新修订尚未产出也优先于旧修订；
        # 旧修订仅在没有任何新修订档位时作为历史记录展示，并保留其自身状态。
        tier = 2 if is_current and committed else 1 if is_current else 0
        key = (tier, registered_at, version_hash, revision)
        previous = latest_key.get(game_id)
        if previous is None or key > previous:
            latest_key[game_id] = key
            latest[game_id] = (program, pair.get('model'))
    return latest


def _payload(session: Session, day: date) -> dict:
    latest = _selected_slots(session, day)
    from sqlalchemy import inspect
    reviews = {}
    reflection = None
    if inspect(session.connection()).has_table('learning_cases'):
        reviews = {x.slot_id:x for x in session.scalars(select(LearningCase).filter_by(day=day))}
        report = session.get(LearningDay,day)
        if report and report.ai.get('state')=='done':
            reflection = report.ai.get('text')
    game_ids = list(latest)
    revisions: dict[tuple[UUID, int], GameRevision] = {}
    aliases: dict[UUID, str] = {}
    if game_ids:
        for revision in session.scalars(select(GameRevision).where(GameRevision.game_id.in_(game_ids))):
            revisions[(revision.game_id, revision.revision)] = revision
        for game_id, source_id in session.execute(select(GameAlias.game_id, GameAlias.source_id).where(
                GameAlias.source == 'bdl', GameAlias.game_id.in_(game_ids))).all():
            aliases[game_id] = str(source_id)

    slot_pairs = list(latest.items())
    used_slots = [slot for _, (program, model) in slot_pairs for slot in (program, model) if slot is not None]
    run_ids = {slot.run_id for slot in used_slots if slot.run_id is not None}
    runs: dict[UUID, AnalysisRun] = {}
    if run_ids:
        for run in session.scalars(select(AnalysisRun).where(AnalysisRun.id.in_(run_ids))):
            runs[run.id] = run
    predictions: dict[tuple[UUID, str, str], Prediction] = {}
    if run_ids:
        for row in session.scalars(select(Prediction).where(
                Prediction.run_id.in_(run_ids), Prediction.engine.in_(('program', 'model')),
                Prediction.market.in_(('spread', 'total')))):
            predictions.setdefault((row.run_id, row.engine, row.market), row)
    model_ids = [model.id for _, (_, model) in slot_pairs if model is not None]
    claims: dict[UUID, BudgetClaim] = {}
    if model_ids:
        for claim in session.scalars(select(BudgetClaim).where(BudgetClaim.slot_id.in_(model_ids))):
            claims[claim.slot_id] = claim

    games: list[dict] = []
    for game_id, (program, model) in slot_pairs:
        revision = revisions.get((game_id, program.game_revision))
        if revision is None:
            continue
        program_run = runs.get(program.run_id) if program.run_id is not None else None
        model_run = runs.get(model.run_id) if model is not None and model.run_id is not None else None
        program_preds = {market: predictions[(program_run.id, 'program', market)] for market in ('spread', 'total')
                         if program_run is not None and (program_run.id, 'program', market) in predictions}
        model_preds = {market: predictions[(model_run.id, 'model', market)] for market in ('spread', 'total')
                       if model_run is not None and (model_run.id, 'model', market) in predictions}
        rules = _rules_view(program, program_run, program_preds)
        claim = claims.get(model.id) if model is not None else None
        ai = _ai_view(model, model_run, claim, model_preds)

        market_rows = [*rules['markets'].values(), *ai['markets'].values()]
        has_eligible = any(row is not None and row['eligible'] for row in market_rows)
        stamps: list[datetime] = []
        for slot in (program, model):
            if slot is not None:
                stamps.extend(value for value in (slot.locked_at, slot.staged_at, slot.registered_at)
                              if value is not None)
        ended: list[datetime] = []
        for run in (program_run, model_run):
            if run is not None and run.ended_at is not None:
                stamps.append(run.ended_at)
                if run.outcome == 'done':
                    ended.append(run.ended_at)
        updated_at = max((_utc(value) for value in stamps), default=None)
        generated_at = _iso(max(ended, key=_utc)) if ended else None

        first_prediction = next(iter(program_preds.values()), None) or next(iter(model_preds.values()), None)
        alias = aliases.get(game_id)
        if alias is None or alias == str(game_id):
            source_id: int | str = str(game_id)
        elif alias.isdigit():
            source_id = int(alias)
        else:
            source_id = alias
        home_full = TEAM_BY_ABBR.get(revision.home_team, revision.home_team)
        away_full = TEAM_BY_ABBR.get(revision.away_team, revision.away_team)
        start = _utc(revision.commence_time) if revision.commence_time is not None else None
        analyze_at = start - timedelta(minutes=protocol.PRIMARY) if start is not None else None
        preview = pregame.latest(session, game_id, revision.revision, start) if start is not None else None
        games.append({
            'source_id': source_id,
            'event_id': first_prediction.event_id if first_prediction is not None else None,
            'preview': pregame.preview_view(preview) if preview else None,
            'comparison': (program.snapshot or {}).get('pregame_comparison'),
            'game_id': str(game_id),
            'review': dict(reviews[program.id].facts, extra=reviews[program.id].extra,
                           reflection=reflection) if program.id in reviews else None,
            'home': home_full, 'away': away_full,
            'home_code': TEAM_CODE.get(home_full, revision.home_team[:3].upper()),
            'away_code': TEAM_CODE.get(away_full, revision.away_team[:3].upper()),
            'commence_time': _iso(start), 'analyze_at': _iso(analyze_at),
            'status': rules['status'], 'status_label': rules['label'], 'message': rules['message'],
            'reason': program.reason, 'rules': rules, 'ai': ai,
            'generated_at': generated_at, 'updated_at': _iso(updated_at), 'has_eligible': has_eligible,
        })
    games.sort(key=lambda game: (
        game['commence_time'] is None, game['commence_time'] or '', game['home'], game['away'], str(game['game_id'])))
    return {
        'day': day.isoformat(), 'timezone': 'America/New_York', 'timezone_label': '美东时间',
        'read_only': True, 'games': games,
        'message': None if games else '该比赛日没有已保存的预测记录。',
    }


def days() -> dict:
    """有已保存每日规则档位的比赛日，按日期倒序；只读一次查询，不初始化进度。"""
    try:
        with _read_session() as session:
            rows = session.execute(
                select(GameRevision.game_date, func.count(func.distinct(AnalysisSlot.game_id)))
                .join(AnalysisSlot, and_(
                    AnalysisSlot.game_id == GameRevision.game_id,
                    AnalysisSlot.game_revision == GameRevision.revision,
                ))
                .where(
                    AnalysisSlot.protocol == protocol.PROTOCOL,
                    AnalysisSlot.offset_minutes == protocol.PRIMARY,
                    AnalysisSlot.engine == 'program',
                )
                .group_by(GameRevision.game_date)
                .order_by(GameRevision.game_date.desc())
            ).all()
            return {
                'read_only': True, 'timezone': 'America/New_York', 'timezone_label': '美东时间',
                'days': [{'day': row_day.isoformat(), 'game_count': count} for row_day, count in rows],
            }
    except SQLAlchemyError:
        raise HistoryUnavailableError from None


def day(value: str) -> dict:
    """按比赛日读取已保存预测；参数错误抛 ValueError，数据库错误抛 HistoryUnavailableError。"""
    parsed = _day_value(value)
    try:
        with _read_session() as session:
            return _payload(session, parsed)
    except SQLAlchemyError:
        raise HistoryUnavailableError from None
