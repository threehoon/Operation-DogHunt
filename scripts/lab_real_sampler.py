#!/usr/bin/env python3
"""Capture one authorized Eastern NBA day and settle it in an isolated directory."""

import argparse
from datetime import date, datetime, timedelta, timezone
import fcntl
import json
import os
import re
from pathlib import Path
import time

from lab_real_day import day_view

from app.integrations import balldontlie
from app.integrations.odds import odds_tool
from app.services.odds.injuries import load_injuries
from app.services.odds.schedule import TEAM_BY_ABBR, normalize_games
from app.services.odds.season import load_season
from app.services.odds.team_stats import load_team_stats
from app.services.strategy_lab.capture import WINDOW
from app.services.strategy_lab.sampling import ET, checked_day, instant, plan, stamp
from app.services.strategy_lab.sandbox import Sandbox
from app.services.strategy_lab.settle import Settler

ODDS_COST = 2  # Two markets in one region.
SCHEDULE_INTERVAL = timedelta(minutes=30)
SETTLEMENT_INTERVAL = timedelta(minutes=10)


def now():
    return datetime.now(timezone.utc)


def record(directory, name, data):
    path = directory / f'{name}-{now():%Y%m%dT%H%M%S%fZ}.json'
    with path.open('x', encoding='utf-8') as out:
        json.dump(data, out, ensure_ascii=False, separators=(',', ':'))
    return path.name


def log(event, **fields):
    print(json.dumps(dict(event=event, at=stamp(now()), **fields), ensure_ascii=False), flush=True)


def schedule_snapshot(key, day, *, before_request=None):
    requested = now()
    value = date.fromisoformat(day)
    days = [(value - timedelta(days=n)).isoformat() for n in range(5, -1, -1)]
    raw = balldontlie.fetch_games(key, days, before_request=before_request)
    games = normalize_games(raw)
    by_id = {g['id']: g for g in games}
    for item in raw:
        if item['date'] != day or item['id'] in by_id:
            continue
        home = TEAM_BY_ABBR.get(item['home_team']['abbreviation'])
        away = TEAM_BY_ABBR.get(item['visitor_team']['abbreviation'])
        if not home or not away or not item.get('postponed'):
            raise ValueError('The published schedule contains an unmapped fixture')
        games.append(dict(id=item['id'], date=day, home=home, away=away, status='Postponed'))
    completed = stamp(now())
    snapshot = dict(provider='BALLDONTLIE', dates=days, fetched_at=stamp(requested),
                    capture_completed_at=completed, games=games)
    return snapshot, raw


def register(sandbox, sampling_plan, filename, completed):
    for row in sampling_plan['games']:
        game = {k: row.get(k) for k in ('game_id', 'home', 'away', 'date_et', 'start_utc', 'schedule_status')}
        sandbox.register(game, filename, completed)


def scores_for(raw, sampling_plan, as_of, previous):
    expected = {g['game_id']: g for g in sampling_plan['games']}
    score_map = dict(previous)
    for item in raw:
        game = expected.get(item['id'])
        if not game or item['date'] != game['date_et']:
            continue
        teams = tuple(TEAM_BY_ABBR.get(item[key]['abbreviation']) for key in ('home_team', 'visitor_team'))
        if teams != (game['home'], game['away']):
            raise ValueError('Score identity differs from saved fixture')
        status = str(item.get('status', '')).lower()
        final = (item.get('status_state') == 'final' or
                 not item.get('status_state') and bool(re.fullmatch(r'final(?:/\d*ot)?', status)))
        points = [item.get('home_team_score'), item.get('visitor_team_score')] if final else None
        state = ('postponed' if item.get('postponed') else 'cancelled' if status in ('canceled', 'cancelled')
                 else 'final' if final else 'in_progress')
        if state != 'final':
            points = None
        old = previous.get(item['id'])
        if old and (old['status'], old['score']) == (state, points):
            continue
        score_map[item['id']] = dict(status=state, score=points, observed_at=stamp(as_of),
                                     revision=old['revision'] + 1 if old else 1)
    return score_map


def odds_snapshot(key):
    requested = now()
    events, quota = odds_tool.fetch(key, requested)
    completed = stamp(now())
    return dict(provider='The Odds API', sport='basketball_nba', region='us', markets=['spreads', 'totals'],
                odds_format='decimal', requested_at=stamp(requested), fetched_at=completed,
                capture_completed_at=completed, raw_events=events, quota=quota)


def reserve_attempt(directory, cap, target):
    # Charge an attempt before calling the supplier, including a timeout with an unknown charge.
    attempts = directory / 'odds-attempts.jsonl'
    previous = attempts.read_text().splitlines() if attempts.exists() else []
    if target in {json.loads(line)['target'] for line in previous}:
        return False
    if (len(previous) + 1) * ODDS_COST > cap:
        return False
    with attempts.open('a', encoding='utf-8') as out:
        out.write(json.dumps(dict(at=stamp(now()), target=target)) + '\n')
        out.flush()
        os.fsync(out.fileno())
    return True


def pending_targets(sandbox):
    return sorted({instant(s['target']) for s in sandbox.history()['slots'] if s['state'] == 'pending'})


def capture(directory, sandbox, day, schedule_key, odds_key, cap):
    next_schedule = now()
    snapshot, board, sampling_plan = None, None, saved(directory, 'plan')
    fixed = dict(season=load_season(), injuries=load_injuries(), team_stats=load_team_stats())
    errors = 0
    while True:
        clock = now()
        if clock >= next_schedule:
            deadline = settlement_deadline(day, sampling_plan)
            check_deadline(deadline)
            try:
                snapshot, _ = schedule_snapshot(schedule_key, day, before_request=lambda: check_deadline(deadline))
            except balldontlie.ScheduleError as exc:
                errors += 1
                log('schedule_error', message=str(exc), consecutive=errors)
                if errors >= 2:
                    raise
                next_schedule = clock + timedelta(minutes=2)
                time.sleep(15)
                continue
            errors = 0
            next_schedule = now() + SCHEDULE_INTERVAL
            candidate = plan(day, snapshot, board)
            if not candidate['games']:
                raise ValueError('No published games on requested Eastern date')
            filename = record(directory, 'schedule', snapshot)
            is_first = sampling_plan is None and not sandbox.history()['versions']
            sampling_plan = preserve_started(candidate, sampling_plan, now())
            register(sandbox, sampling_plan, filename, instant(snapshot['capture_completed_at']))
            file = record(directory, 'plan', sampling_plan)
            log('schedule', file=filename, plan=file, games=len(sampling_plan['games']))
            if is_first and any(t < now() for t in planned_targets(sampling_plan)):
                raise ValueError('Cannot begin a full-day capture after its first target')
        targets = pending_targets(sandbox)
        if not targets:
            return sampling_plan
        clock = now()
        due = [target for target in targets if target - WINDOW <= clock <= target]
        if due:
            check_deadline(settlement_deadline(day, sampling_plan))
            # Group overlapping windows when the single board lies inside both windows.
            target = due[0]
            capture_time = instant(board['capture_completed_at']) if board else None
            if not capture_time or not target - WINDOW <= capture_time <= target:
                if reserve_attempt(directory, cap, stamp(target)):
                    check_deadline(settlement_deadline(day, sampling_plan))
                    try:
                        board = odds_snapshot(odds_key)
                    except odds_tool.FetchError as exc:
                        board = None
                        log('odds_error', message=str(exc), target=stamp(target))
                    else:
                        filename = record(directory, 'odds', board)
                        log('odds', file=filename, target=stamp(target), quota=board['quota'])
                else:
                    log('odds_skipped', target=stamp(target), reason='budget_or_previously_attempted')
        if due or targets[0] < clock:
            if day > '2026-12-14':
                # Future cohorts use only earlier boards from this authorized
                # day and re-read local auxiliary sources at each opportunity.
                prior = [json.loads(path.read_bytes()) for path in sorted(directory.glob('odds-*.json'))]
                current = dict(season=load_season(), injuries=load_injuries(), team_stats=load_team_stats())
                sandbox.tick(lambda game, at: dict(current, odds=board, schedule=snapshot,
                                                    odds_history=prior), per_market=True)
            else:
                sandbox.tick(lambda game, at: dict(fixed, odds=board, schedule=snapshot))
            view = day_view(day, sampling_plan, sandbox.history())
            log('capture', coverage=view['coverage'], offsets=view['offsets'])
        else:
            wake = min(targets[0] - WINDOW, next_schedule)
            time.sleep(max(0.1, min(30, (wake - now()).total_seconds())))


def preserve_started(candidate, previous, clock):
    if not previous:
        return candidate
    current = {g['game_id']: g for g in candidate['games']}
    for row in previous['games']:
        new = current.get(row['game_id'])
        status = str(new['schedule_status']).lower() if new else ''
        tip = instant(row['start_utc'])
        if not new or (tip and tip <= clock and not new['start_utc']
                       and status not in ('postponed', 'cancelled', 'canceled')):
            current[row['game_id']] = row
    return dict(candidate, games=list(current.values()))


def planned_targets(sampling_plan):
    return [instant(t) for row in sampling_plan['games'] for t in row['targets_utc'].values()]


def saved(directory, prefix, default=None):
    paths = sorted(directory.glob(f'{prefix}-*.json'))
    return json.loads(paths[-1].read_text()) if paths else default


def settlement_deadline(day, sampling_plan):
    # Bound old jobs even after temporary files have been removed.
    end = datetime.fromisoformat(day).replace(tzinfo=ET) + timedelta(days=1)
    latest = end.astimezone(timezone.utc)
    if sampling_plan is not None:
        if sampling_plan['date_et'] != day:
            raise ValueError('Saved plan belongs to another date')
        tips = [instant(g['start_utc']) for g in sampling_plan['games'] if g['start_utc']]
        if tips:
            latest = min(max(tips), latest)
    return latest + timedelta(hours=5)


def check_deadline(deadline):
    if now() >= deadline:
        raise ValueError('Settlement deadline reached with unfinished or missing games')


def settle_day(directory, sandbox, day, schedule_key, sampling_plan):
    if not any(g['start_utc'] for g in sampling_plan['games']):
        raise ValueError('No timed games to settle')
    deadline = settlement_deadline(day, sampling_plan)
    ready = deadline - timedelta(hours=2, minutes=30)
    settler = Settler(directory, now)
    previous = {int(k): v for k, v in saved(directory, 'scores', {}).items()}
    errors = 0
    while now() < ready:
        time.sleep(min(30, max(0, (ready - now()).total_seconds())))
    while True:
        check_deadline(deadline)
        try:
            snapshot, raw = schedule_snapshot(schedule_key, day, before_request=lambda: check_deadline(deadline))
        except balldontlie.ScheduleError as exc:
            errors += 1
            log('schedule_error', message=str(exc), consecutive=errors)
            if errors >= 2:
                raise
        else:
            errors = 0
            scores = scores_for(raw, sampling_plan, instant(snapshot['capture_completed_at']), previous)
            if scores != previous:
                record(directory, 'scores', scores)
                previous = scores
            history = sandbox.history()
            settlement = settler.apply(history, scores)
            view = day_view(day, sampling_plan, history, settlement)
            unfinished = [g['game_id'] for g in sampling_plan['games']
                          if scores.get(g['game_id'], {}).get('status') not in ('final', 'cancelled', 'postponed')]
            finished = not unfinished
            filename = record(directory, 'day-report', dict(view, unfinished=unfinished, settlement=settlement))
            log('settlement', file=filename, coverage=view['coverage'], unfinished=unfinished)
            if finished:
                return
        time.sleep(max(0, min(SETTLEMENT_INTERVAL, deadline - now()).total_seconds()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--day', required=True)
    parser.add_argument('--dir', type=Path, required=True)
    parser.add_argument('--odds-cap', type=int, required=True)
    args = parser.parse_args()
    day = checked_day(args.day)
    if args.odds_cap < ODDS_COST:
        parser.error('odds cap must cover at least one request')
    os.umask(0o077)
    if not args.dir.is_dir():
        check_deadline(settlement_deadline(day, None))
        args.dir.mkdir(parents=True, exist_ok=True)
    with (args.dir / 'sampler.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        report = saved(args.dir, 'day-report')
        if report is not None:
            if report['date_et'] != day:
                raise ValueError('Day report belongs to another date')
            # End polling even when evidence is insufficient for research.
            if report['unfinished'] == []:
                return
        check_deadline(settlement_deadline(day, saved(args.dir, 'plan')))
        schedule_key = balldontlie.load_key()
        if not schedule_key:
            raise ValueError('BALLDONTLIE key unavailable')
        odds_key = odds_tool.load_key()
        sandbox = Sandbox(args.dir, now)
        sampling_plan = capture(args.dir, sandbox, day, schedule_key, odds_key, args.odds_cap)
        settle_day(args.dir, sandbox, day, schedule_key, sampling_plan)


if __name__ == '__main__':
    main()
