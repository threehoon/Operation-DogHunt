"""Run with python -m app.services.spread_pilot from backend/."""

import argparse
import json
import sqlite3
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from app.core.config import DEFAULT_SPREAD_PILOT_LEDGER_PATH

from . import ledger
from .backtest import default_quotes, default_season, evaluate, render, season_games_from, snapshot_quotes
from .method import VERSION
from .prediction import prepare
from .snapshots import eastern_day, find_event, list_events, load_snapshot, timestamp


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Offline NBA full-game spread pilot; no external calls")
    parser.add_argument("--ledger", type=Path, default=DEFAULT_SPREAD_PILOT_LEDGER_PATH, help="local SQLite ledger path")
    sub = parser.add_subparsers(dest="command", required=True)
    events = sub.add_parser("events", help="list events in a saved odds file")
    events.add_argument("--odds", required=True, type=Path)
    backtest = sub.add_parser("backtest", help="offline score and market backtest of the method; no external calls")
    backtest.add_argument("--season", type=Path, help="season.json, snapshot folder or data root (default: latest saved)")
    backtest.add_argument("--odds", action="append", type=Path, default=[], help="saved odds snapshot.json; repeat as needed (default: all saved)")
    backtest.add_argument("--no-market", action="store_true", help="skip the market comparison even when odds files are saved")
    backtest.add_argument("--json", action="store_true", help="print the raw report instead of a readable summary")
    for command, help_text in (
        ("preview", "read-only as-of estimate, including diagnostic use of old snapshots"),
        ("freeze", "enroll a game and lock its pregame analysis in the official ledger"),
        ("show", "read a frozen prediction and its settlement"),
        ("settle", "resolve a frozen prediction from a saved season score file"),
        ("report", "report all locked games for one book and method"),
        ("plan", "save the current Eastern day's regular-season slate before the first freeze window"),
        ("reconcile", "compare the saved slate with the prediction and settlement ledger"),
    ):
        child = sub.add_parser(command, help=help_text)
        child.add_argument("--book", required=True, help="exact saved bookmaker key, e.g. fanduel")
        if command in ("preview", "freeze", "show", "settle"):
            child.add_argument("--event", required=True, help="event ID from the odds snapshot")
        if command in ("plan", "reconcile"):
            child.add_argument("--day", type=date.fromisoformat, required=True, help="Eastern game date (YYYY-MM-DD)")
        if command == "plan":
            child.add_argument("--season", required=True, type=Path, help="pregame regular-season snapshot")
        if command == "reconcile":
            child.add_argument("--odds", action="append", type=Path, default=[], help="saved odds evidence; repeat as needed")
        if command in ("preview", "freeze"):
            child.add_argument("--odds", required=True, type=Path)
            child.add_argument("--season", type=Path, help="saved regular-season scores")
        if command == "settle":
            child.add_argument("--season", required=True, type=Path, help="post-tipoff regular-season score snapshot")
        if command in ("settle", "show", "report", "reconcile"):
            child.add_argument("--version", default=VERSION, help="locked method version")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "backtest":
            games = season_games_from(args.season) if args.season else (default_season() or {}).get("games", [])
            quotes = [] if args.no_market else (snapshot_quotes(args.odds) if args.odds else default_quotes())
            report = evaluate(games, quotes)
            print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) if args.json else render(report))
            return 0
        if args.command == "events":
            odds = load_snapshot(args.odds)
            result = {"source": odds.reference(), "events": list_events(odds)}
        elif args.command in ("preview", "freeze"):
            odds = load_snapshot(args.odds)
            season = load_snapshot(args.season) if args.season else None
            event = find_event(odds, args.event)
            day = eastern_day(timestamp(event.get("commence_time")))
            plan = ledger.saved_plan(args.ledger, day, args.book, VERSION)
            prepared = prepare(odds, season, args.event, args.book, _now(), plan=plan)
            result = (ledger.freeze(args.ledger, prepared, _now) if args.command == "freeze"
                      else {**prepared, "cohort": "preview_not_enrolled"})
        elif args.command == "settle":
            result = ledger.settle(args.ledger, args.book, args.version, args.event, load_snapshot(args.season), _now)
        elif args.command == "show":
            result = ledger.show(args.ledger, args.book, args.version, args.event)
        elif args.command == "plan":
            result = ledger.plan_day(args.ledger, load_snapshot(args.season), args.day, args.book, VERSION, _now)
        elif args.command == "reconcile":
            snapshots = [load_snapshot(path) for path in args.odds]
            result = ledger.reconcile_day(args.ledger, args.day, args.book, args.version, snapshots, _now)
        else:
            result = ledger.report(args.ledger, args.book, args.version)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"spread-pilot: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
