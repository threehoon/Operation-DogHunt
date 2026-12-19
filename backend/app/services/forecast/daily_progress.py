"""The sequentially verified, singly open prediction-day pointer.

Only official terminal states can close a day. A missed day is verified and
skipped in order; predictions are never backfilled for a day already past.
"""
from __future__ import annotations

import re
from copy import deepcopy
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy.orm import Session

from app.models.forecast_daily_progress import DailyProgress
from app.services.forecast import protocol
from app.services.strategy_lab import sampling

_FINAL_RE = re.compile(r'final(?:/\d*ot)?')
_CANCELED = {'canceled', 'cancelled'}
_PARSE_ERRORS = (ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError)

_MESSAGES = {
    'schedule_missing': '尚未取到可核验的赛程快照，正在等待后台更新赛程；当前未开放新的预测日。',
    'schedule_invalid': '赛程快照暂时无法核验，正在等待后台更新赛程；当前未开放新的预测日。',
    'schedule_unverified': '比赛日是否全部结束尚待核实，正在等待后台更新赛程；当前未开放新的预测日。',
    'past_day_unverified': '此前比赛日的结果尚未全部核实，等待核实后才会进入下一预测日。',
    'next_day_unknown': '已确认的比赛日已全部结束，正在等待下一比赛日赛程；当前未开放新的预测日。',
    'results_pending': '尚有比赛未确认结束，下一预测日尚未开放。',
    'results_unverified': '赛果尚待核实，下一预测日尚未开放。',
    'active_missing': '当前预测日的赛程快照暂不可核验，正在等待新的赛程更新。',
}


def _day_start_utc(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=protocol.ET).astimezone(UTC)


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _parse_utc(text: object) -> datetime:
    if not isinstance(text, str):
        raise ValueError('missing UTC timestamp')
    value = datetime.fromisoformat(text.replace('Z', '+00:00'))
    if value.tzinfo is None:
        raise ValueError('naive UTC timestamp')
    return value.astimezone(UTC)


def _is_canceled(game: dict) -> bool:
    status = game.get('status')
    return isinstance(status, str) and status.strip().casefold() in _CANCELED


def _is_terminal(game: dict) -> bool:
    status = game.get('status')
    if not isinstance(status, str):
        return False
    normalized = status.strip().casefold()
    if normalized in _CANCELED:
        return True
    if not _FINAL_RE.fullmatch(normalized):
        return False
    home, away = game.get('home_score'), game.get('away_score')
    return (type(home) is int and type(away) is int and home >= 0 and away >= 0
            and home + away > 0 and home != away)


def _schedule_view(schedule: object) -> dict | None:
    """Validate the whole snapshot before any state can move."""
    if not isinstance(schedule, dict):
        return None
    try:
        raw_dates = schedule['dates']
        if not isinstance(raw_dates, list) or not raw_dates:
            return None
        days = sorted({date.fromisoformat(sampling.checked_day(text)) for text in raw_dates})
        completion = sampling.completion_bound(schedule)
        plans: dict[date, dict] = {}
        for day in days:
            plans[day] = protocol.plan(day.isoformat(), schedule)
        games = schedule['games']
        if not isinstance(games, list):
            return None
        seen: set[int] = set()
        for row in games:
            if not isinstance(row, dict):
                return None
            game_id = row.get('id')
            if type(game_id) is not int or game_id <= 0 or game_id in seen:
                return None
            seen.add(game_id)
    except _PARSE_ERRORS:
        return None
    return {'days': days, 'completion': completion, 'plans': plans, 'schedule': schedule}


def fixture_states(day: date, schedule: dict, known_ids=()) -> dict[int, str]:
    day_text = day.isoformat()
    states = {}
    for row in schedule['games']:
        if row['date'] == day_text:
            states[row['id']] = ('canceled' if _is_canceled(row) else
                                 'final' if _is_terminal(row) else 'pending')
    states.update((row['id'], 'canceled') for row in schedule.get('postponements', []) if row['date'] == day_text)
    moved = {row['id'] for row in schedule['games'] if row['date'] > day_text}
    for game_id in set(known_ids) - states.keys():
        states[game_id] = 'canceled' if game_id in moved else 'pending'
    return states


def _assess(day: date, view: dict, now: datetime, known_ids=(), minimum: int = 0) -> dict:
    if day not in view['plans']:
        return {'covered': False, 'total': 0, 'terminal': 0, 'playable': 0,
                'all_terminal': False, 'complete': False, 'evidence_ok': False,
                'completion': view['completion']}
    day_text = day.isoformat()
    schedule = view['schedule']
    normal = [row for row in schedule['games'] if row.get('date') == day_text]
    states = fixture_states(day, schedule, known_ids)
    terminal = sum(state != 'pending' for state in states.values())
    total = max(len(states), minimum)
    all_terminal = terminal == total
    evidence_ok = _day_start_utc(day) <= view['completion'] <= now
    return {
        'covered': True,
        'total': total,
        'terminal': terminal,
        'playable': sum(1 for row in normal if not _is_canceled(row)),
        'all_terminal': all_terminal,
        'complete': all_terminal and evidence_ok,
        'evidence_ok': evidence_ok,
        'completion': view['completion'],
        'fixture_ids': states.keys(),
    }


def _result(active: date | None, closed: date | None, now: datetime, *, reason: str | None = None,
            message: str | None = None, total: int | None = None, terminal: int | None = None,
            last_closed: dict | None = None) -> dict:
    phase = 'active' if active is not None else 'waiting'
    remaining = None if total is None else total - (terminal or 0)
    return {
        'phase': phase,
        'active_day': _iso(active),
        'closed_through': _iso(closed),
        'waiting_reason': reason,
        'message': message,
        'remaining_games': remaining,
        'total_games': total,
        'finished_games': terminal,
        'checked_at': now.isoformat(),
        'last_closed': deepcopy(last_closed),
    }


def _find_next(anchor: date, view: dict, now: datetime) -> date | None:
    for day in view['days']:
        if day <= anchor:
            continue
        if _assess(day, view, now)['playable'] > 0:
            return day
    return None


def reconcile(session: Session, schedule: object, now: datetime) -> dict:
    """Reconcile the durable pointer under one transaction; return a JSON-safe view.

    Concurrency: callers serialize ticks; on PostgreSQL the singleton row is
    also locked with ``FOR UPDATE`` so independent workers cannot advance twice.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('reconcile requires an aware clock')
    now = now.astimezone(UTC)
    today = now.astimezone(protocol.ET).date()
    row = session.get(DailyProgress, 1, with_for_update=True)
    if row is None:
        row = DailyProgress(id=1, active_day=None, closed_through=None, updated_at=now, detail={})
        session.add(row)
        session.flush()
    if (row.active_day is not None and row.closed_through is not None
            and row.active_day <= row.closed_through):
        raise ValueError('corrupt daily prediction progress')
    active, closed = row.active_day, row.closed_through
    detail = deepcopy(row.detail or {})
    last_closed = detail.get('last_closed')
    known_day = detail.get('fixture_day')
    known_ids = detail.get('fixture_ids', [])
    known_at = detail.get('fixture_observed_at')
    minimum = (detail.get('fixture_minimum') if active and known_day == active.isoformat() else
               (detail.get('state') or {}).get('total_games')) or 0
    if active is not None and known_day != active.isoformat() and minimum:
        # Preserve the fixture count from rows written before fixture IDs were stored.
        detail.update(fixture_day=active.isoformat(), fixture_minimum=minimum, fixture_ids=[],
                      fixture_observed_at=None)
    row.updated_at = now

    def persist_state(result: dict) -> None:
        nonlocal detail
        row.active_day, row.closed_through = active, closed
        new_detail = deepcopy(detail)
        if last_closed is not None:
            new_detail['last_closed'] = last_closed
        new_detail['state'] = {key: deepcopy(value) for key, value in result.items()
                               if key not in ('checked_at', 'last_closed')}
        row.detail = new_detail
        session.flush()

    def remember_fixtures(day: date, assessment: dict) -> None:
        if assessment['completion'] <= now:
            detail.update(fixture_day=day.isoformat(), fixture_ids=sorted(assessment['fixture_ids']),
                          fixture_minimum=assessment['total'],
                          fixture_observed_at=assessment['completion'].isoformat())

    if schedule is None:
        result = _result(active, closed, now, reason='schedule_missing', message=_MESSAGES['schedule_missing'],
                         last_closed=last_closed)
        persist_state(result)
        return result
    view = _schedule_view(schedule)
    if view is None:
        reason = 'schedule_invalid'
        message = _MESSAGES['active_missing'] if active is not None else _MESSAGES['schedule_invalid']
        result = _result(active, closed, now, reason=reason, message=message, last_closed=last_closed)
        persist_state(result)
        return result

    def record_close(day: date, assessment: dict) -> None:
        nonlocal closed, last_closed
        closed = day if closed is None or day > closed else closed
        detail['last_closed_fixture_ids'] = sorted(assessment['fixture_ids'])
        last_closed = {
            'day': day.isoformat(),
            'games': assessment['total'],
            'terminal_games': assessment['terminal'],
            'evidence_at': assessment['completion'].isoformat(),
            'closed_at': now.isoformat(),
        }

    def advance_after() -> None:
        nonlocal active, closed, last_closed
        assert closed is not None
        while closed < today:
            day = closed + timedelta(days=1)
            assessment = _assess(day, view, now)
            if assessment['complete']:
                record_close(day, assessment)
                continue
            active = None
            if day == today and assessment['covered'] and assessment['total'] > 0:
                active = today
                if assessment['all_terminal']:
                    return_value = _result(active, closed, now, reason='results_unverified',
                                           message=_MESSAGES['results_unverified'], total=assessment['total'],
                                           terminal=assessment['terminal'], last_closed=last_closed)
                else:
                    return_value = _result(active, closed, now, total=assessment['total'],
                                           terminal=assessment['terminal'], last_closed=last_closed)
                pending_outbox.append(return_value)
                return
            if not assessment['covered']:
                pending_outbox.append(_result(None, closed, now, reason='schedule_missing',
                                              message=_MESSAGES['schedule_missing'], last_closed=last_closed))
            elif assessment['total'] > 0:
                pending_outbox.append(_result(None, closed, now, reason='past_day_unverified',
                                              message=_MESSAGES['past_day_unverified'], last_closed=last_closed))
            else:
                pending_outbox.append(_result(None, closed, now, reason='schedule_unverified',
                                              message=_MESSAGES['schedule_unverified'], last_closed=last_closed))
            return
        anchor = max(closed, today)
        future = _find_next(anchor, view, now)
        if future is not None:
            active, closed = future, future - timedelta(days=1)
            remember_fixtures(future, _assess(future, view, now))
            pending_outbox.append(_result(active, closed, now, last_closed=last_closed))
        else:
            active, closed = None, anchor
            pending_outbox.append(_result(None, closed, now, reason='next_day_unknown',
                                          message=_MESSAGES['next_day_unknown'], last_closed=last_closed))

    pending_outbox: list[dict] = []

    if active is not None:
        assessment = _assess(active, view, now, known_ids if known_day == active.isoformat() else (), minimum)
        # Ignore stale observations from concurrent writers to the snapshot directory.
        if (assessment['covered'] and known_day == active.isoformat() and known_at
                and assessment['completion'] < _parse_utc(known_at)):
            assessment['complete'] = assessment['evidence_ok'] = False
        elif assessment['covered']:
            remember_fixtures(active, assessment)
        if not assessment['covered']:
            result = _result(active, closed, now, reason='schedule_missing', message=_MESSAGES['active_missing'],
                             last_closed=last_closed)
        elif assessment['complete']:
            record_close(active, assessment)
            active = None
            advance_after()
            result = pending_outbox[-1]
        else:
            if active < today:
                reason = 'results_pending' if assessment['terminal'] < assessment['total'] else 'results_unverified'
                message = _MESSAGES[reason]
            elif assessment['all_terminal'] and not assessment['evidence_ok']:
                reason, message = 'results_unverified', _MESSAGES['results_unverified']
            else:
                reason, message = None, None
            result = _result(active, closed, now, reason=reason, message=message,
                             total=assessment['total'], terminal=assessment['terminal'], last_closed=last_closed)
    elif closed is None:
        result = None
        for day in view['days']:
            if day > today:
                break
            assessment = _assess(day, view, now)
            if assessment['complete']:
                record_close(day, assessment)
                continue
            if day == today and assessment['covered'] and assessment['total'] > 0:
                active = today
                remember_fixtures(day, assessment)
                if assessment['all_terminal']:
                    reason, message = 'results_unverified', _MESSAGES['results_unverified']
                else:
                    reason, message = None, None
                result = _result(active, closed, now, reason=reason, message=message,
                                 total=assessment['total'], terminal=assessment['terminal'],
                                 last_closed=last_closed)
            else:
                active = None
                if not assessment['covered']:
                    reason = 'schedule_missing'
                elif day < today:
                    reason = 'past_day_unverified'
                elif assessment['total'] > 0:
                    reason = 'results_unverified'
                else:
                    reason = 'schedule_unverified'
                result = _result(None, closed, now, reason=reason, message=_MESSAGES[reason],
                                 total=assessment['total'] if assessment['covered'] else None,
                                 terminal=assessment['terminal'] if assessment['covered'] else None,
                                 last_closed=last_closed)
            break
        if result is None:
            if closed is not None:
                advance_after()
                result = pending_outbox[-1]
            else:
                result = _result(None, None, now, reason='schedule_missing',
                                 message=_MESSAGES['schedule_missing'], last_closed=last_closed)
    else:
        advance_after()
        result = pending_outbox[-1]

    if active is not None and detail.get('fixture_day') != active.isoformat():
        pending = _assess(active, view, now)
        if pending['covered']:
            remember_fixtures(active, pending)
    persist_state(result)
    return result


def read(session: Session, now: datetime) -> dict:
    """Read the committed pointer and its last assessed view without moving it."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('read requires an aware clock')
    now = now.astimezone(UTC)
    row = session.get(DailyProgress, 1)
    if row is None:
        return _result(None, None, now, reason='not_reconciled',
                       message='等待后台核实赛程，尚未开放新的预测日。')
    detail = row.detail if isinstance(row.detail, dict) else {}
    saved = detail.get('state')
    if isinstance(saved, dict):
        result = deepcopy(saved)
        result.update(checked_at=now.isoformat(), active_day=_iso(row.active_day),
                      closed_through=_iso(row.closed_through), last_closed=deepcopy(detail.get('last_closed')))
        return result
    return _result(row.active_day, row.closed_through, now, reason='not_reconciled',
                   message='等待后台核实赛程，尚未开放新的预测日。', last_closed=detail.get('last_closed'))
