"""One local daily tick, or poll until this ET day ends. No remote calls or model tracks."""
import argparse
from datetime import datetime, timedelta, UTC
import json
from time import sleep

from app.core.config import get_settings
from app.services.odds.board import SNAPSHOT_ROOT, build_board, read_extras
from app.services.odds.schedule import load_schedule
from app.services.odds.season import load_season
from app.services.odds.injuries import load_injuries, load_reports
from app.services.odds.team_stats import load_team_stats
from app.services.odds.signals import HISTORY_LIMIT
from app.services.forecast import worker, protocol
from app.services.strategy_lab.sampling import checked_day


def inputs():
    schedule = load_schedule()
    if not schedule:
        raise ValueError('missing local schedule')
    files = sorted(SNAPSHOT_ROOT.glob('*/snapshot.json'), reverse=True)
    boards = []
    for path in files[:HISTORY_LIMIT+1]:
        try:
            boards.append(json.loads(path.read_bytes()))
        except (OSError, ValueError):
            boards.append(None)
    latest = boards[0] if boards else None
    now = datetime.now(UTC)
    extras = read_extras()
    step = extras.steps.get('injuries') if extras and extras.status == 'running' else None
    pending = extras.started_at if step and step.status == 'pending' else None
    try:
        events = build_board(latest, now).events if latest else []
    except (KeyError, TypeError, ValueError, AttributeError):
        events = []
    return dict(schedule=schedule, odds=latest, odds_history=boards[1:],
                official_reports=load_reports(events, now) if events else {}, injuries_pending_since=pending,
                injuries=load_injuries() if get_settings().injury_fallback else None,
                team_stats=load_team_stats(), season=load_season())


def run(day, snapshots, *, clock=worker._clock):
    return worker.tick(day, snapshots, versions=dict(algorithm='match_analysis_v2', collector='verified-history-v2'),
                       clock=clock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--day', required=True)
    parser.add_argument('--watch', action='store_true', help='Poll only this day, ending at ET midnight')
    args = parser.parse_args()
    day = checked_day(args.day)
    until = datetime.fromisoformat(day).replace(tzinfo=protocol.ET) + timedelta(days=1)
    while datetime.now(UTC) < until:
        report = run(day, inputs())
        print(json.dumps(report, default=str), flush=True)
        if not args.watch:
            return
        sleep(30)


if __name__ == '__main__':
    main()
