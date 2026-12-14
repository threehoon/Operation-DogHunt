#!/usr/bin/env python3
"""Report an existing isolated NBA lab day from saved data, without network requests."""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))

from app.services.strategy_lab.day import offsets_summary, report  # noqa: E402
from app.services.strategy_lab.sampling import plan  # noqa: E402
from app.services.strategy_lab.sandbox import read_history  # noqa: E402
from app.services.strategy_lab.settle import evaluate  # noqa: E402


def day_view(day, sampling_plan, history, settlement=None):
    view = report(day, sampling_plan, history, settlement)
    return dict(view, offsets=offsets_summary(view), schedule_coverage=sampling_plan['coverage'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--day', required=True, help='Eastern day YYYY-MM-DD')
    parser.add_argument('--dir', type=Path, required=True)
    parser.add_argument('--schedule', type=Path, required=True)
    parser.add_argument('--scores', type=Path)
    args = parser.parse_args()

    schedule = json.loads(args.schedule.read_text())
    history = read_history(args.dir)
    settlement = None
    if args.scores:
        scores = {int(k): v for k, v in json.loads(args.scores.read_text()).items()}
        settlement = evaluate(history, scores, datetime.now(timezone.utc).isoformat())
    print(json.dumps(day_view(args.day, plan(args.day, schedule, None), history, settlement),
                     ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
