"""Daily protocol: consume supplied source snapshots only. Never reuse research locks."""
from datetime import UTC, datetime, timedelta

from app.services.forecast.identity import compatible
from app.services.odds.injuries import complete, current, primary_record
from app.services.strategy_lab import capture as rules, sampling
from app.services.strategy_lab.sampling import BOOK, ET, stamp

PROTOCOL = 'daily-v1'
OFFSETS = (240, 60, 15)
PRIMARY = 60


def usable_report(report, event, at):
    return current(report, event, at) and all(
        isinstance(p['player'], str) and p['player'].strip()
        for team in report['teams'].values() for p in team['players'])


def select_injuries(event, at, snapshots, inputs, sources):
    """日常快照按场选择官方表。旧归档没有官方表字段，按原口径重放。"""
    if 'official_reports' not in snapshots:
        return
    report = (snapshots['official_reports'] or {}).get(event.id)
    backup = inputs.get('injuries')
    if not usable_report(report, event, at):
        if backup:
            inputs['injuries'] = primary_record({}, backup)
        return
    # 未提交的一侧不能在赛后复盘中被备用名单填成已提交。
    official = {key: report[key] for key in
                ('status', 'published_at', 'fetched_at', 'game_date', 'matchup', 'teams')}
    inputs['injuries'] = primary_record({event.id: official}, None)
    if backup and not complete(report):
        if 'injuries' in sources:
            sources['injuries_backup'] = sources['injuries']
        inputs['injuries']['backup'] = backup
    sources['injuries'] = dict(provider='NBA', fetched_at=report['published_at'],
                               capture_completed_at=report['fetched_at'], sha256=report.get('sha256'),
                               submitted={side: report['teams'][getattr(event, side + '_team')]['submitted']
                                          for side in ('home', 'away')})


def plan(day: str, schedule: dict) -> dict:
    """Reuse source validation, then derive independent deadlines directly from tip."""
    slate = sampling.plan(day, schedule, None)
    if slate['coverage']['status'] != 'covered_local_schedule':
        raise ValueError('unverified daily schedule')
    completed = sampling.completion_bound(schedule)
    games = []
    for row in slate['games']:
        start = rules.moment(row['start_utc']) if row['start_utc'] else None
        targets = {str(m): stamp(start - timedelta(minutes=m)) for m in OFFSETS if start}
        games.append(dict(row, targets_utc=targets, schedule_not_proven_by_offsets_minutes=[
            int(m) for m, target in targets.items() if rules.moment(target) < completed]))
    return dict(date_et=day, protocol=PROTOCOL, primary_minutes=PRIMARY, book=BOOK,
                schedule_completed_at=stamp(completed), games=games)


def capture(game: dict, offset: int, at: datetime, snapshots: dict) -> dict:
    """Validate the same two-sided board as P0-06, using the daily clock.

    The input timestamp is independent of each engine's eventual completion.
    A differently timed odds event cannot silently replace the scheduled game.
    """
    evidence = dict(protocol=PROTOCOL, offset_minutes=offset, book=BOOK, sources={}, quotes={}, inputs={},
                    history={'status': 'unavailable', 'reason': 'not_evaluated'})
    try:
        rules.require(type(offset) is int and offset in OFFSETS, 'invalid_daily_offset')
        rules.require(isinstance(at, datetime) and at.utcoffset() is not None, 'invalid_clock')
        at = at.astimezone(UTC)
        tip = rules.moment(game['start_utc'])
        target = tip - timedelta(minutes=offset)
        rules.require(game['date_et'] == tip.astimezone(ET).date().isoformat() and
                      type(game['game_id']) is int and game['game_id'] > 0 and game['away'] != game['home'] and
                      game['targets_utc'].get(str(offset)) == stamp(target), 'invalid_daily_target')
        evidence.update(game_id=game['game_id'], as_of=stamp(at), target_utc=stamp(target),
                        schedule_start_utc=stamp(tip))
        rules.require(target - rules.WINDOW <= at <= target, 'outside_sampling_window')
        for name in rules.PROVIDERS:
            meta = evidence['sources'][name] = {}
            rec = snapshots.get(name)
            try:
                end = rules.source_time(name, rec, at, meta)
                if name == 'odds':
                    board = rules.odds_input(rec, game, at, end, target - rules.WINDOW, evidence)
                    evidence['captured_at'] = stamp(end)
                    rules.require(compatible(tip, rules.moment(evidence['odds_start_utc'])), 'odds_start_mismatch')
                else:
                    evidence['inputs'][name] = rules.team_sources(name, rec, game, end, tip, meta)
                meta['reason'] = None
            except (ValueError, KeyError, TypeError, OverflowError, AttributeError) as exc:
                meta['reason'] = str(exc) if isinstance(exc, rules.Invalid) else 'invalid_source'
                if name in ('odds', 'schedule'):
                    raise rules.Invalid(f"{name}:{meta['reason']}") from exc
        event = board.events[0]
        select_injuries(event, at, snapshots, evidence['inputs'], evidence['sources'])
        card = rules.market_prediction(board, game, evidence, at, snapshots.get('odds_history'))
        payload = dict(status='available', provider=board.provider, stale=False,
                       fetched_at=snapshots['odds']['fetched_at'], capture_completed_at=evidence['captured_at'],
                       selection=dict(event_id=event.id, bookmaker_key=BOOK), events=[event.model_dump(mode='json')],
                       analysis={event.id: card}, sources=evidence['sources'])
        return dict(state='locked', reason=None, evidence=evidence, payload=payload)
    except (ValueError, KeyError, TypeError, OverflowError, AttributeError) as exc:
        reason = str(exc) if isinstance(exc, rules.Invalid) else 'invalid_daily_input'
        return dict(state='missing', reason=reason, evidence=evidence, payload=None)
