"""One local daily tick, or poll until this ET day ends. No remote calls or model tracks."""
import argparse
from datetime import datetime, timedelta, UTC
import json
from time import sleep

from app.services.odds.board import SNAPSHOT_ROOT
from app.services.odds.schedule import load_schedule
from app.services.odds.season import load_season
from app.services.odds.injuries import load_injuries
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
    return dict(schedule=schedule, odds=boards[0] if boards else None, odds_history=boards[1:],
                injuries=load_injuries(), team_stats=load_team_stats(), season=load_season())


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
