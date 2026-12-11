"""Append-only command surface over a local SQLite ledger."""

import json
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager, closing
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Literal

from .method import CUTOFF
from .planning import (build_plan, check_plan_deadline, compare_plan, effective_tipoff, index_odds, plan_precedes_cutoff, planned_game,
                       sample_status)
from .prediction import check_freeze_deadline, prospective_record
from .settlement import resolve, summarize
from .snapshots import Snapshot, timestamp

_SCHEMA = """
CREATE TABLE IF NOT EXISTS prediction (
    book TEXT NOT NULL,
    version TEXT NOT NULL,
    event_id TEXT NOT NULL,
    game_day TEXT NOT NULL,
    home TEXT NOT NULL,
    away TEXT NOT NULL,
    score_game_id INTEGER,
    payload TEXT NOT NULL,
    PRIMARY KEY (book, version, event_id),
    UNIQUE (book, version, game_day, home, away),
    UNIQUE (book, version, score_game_id)
);
CREATE TABLE IF NOT EXISTS settlement (
    book TEXT NOT NULL,
    version TEXT NOT NULL,
    event_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (book, version, event_id),
    FOREIGN KEY (book, version, event_id) REFERENCES prediction(book, version, event_id)
);
CREATE TABLE IF NOT EXISTS day_plan (
    book TEXT NOT NULL,
    version TEXT NOT NULL,
    game_day TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (book, version, game_day)
);
"""


def _dump(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, allow_nan=False)


@contextmanager
def _connect(path: Path, *, transaction: Literal["IMMEDIATE", "EXCLUSIVE"] | None = None,
             create: bool = False) -> Iterator[sqlite3.Connection]:
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    mode = "rwc" if create else "rw" if transaction else "ro"
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        if create:
            db.executescript(_SCHEMA)
        with db:
            if transaction:
                db.execute(f"BEGIN {transaction}")
            yield db


def _has_plans(db: sqlite3.Connection) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'day_plan'").fetchone() is not None


def _load_plan(db: sqlite3.Connection, book: str, version: str, game_day: str) -> dict | None:
    if not _has_plans(db):
        return None
    row = db.execute("SELECT payload FROM day_plan WHERE book = ? AND version = ? AND game_day = ?",
                     (book, version, game_day)).fetchone()
    return json.loads(row[0]) if row is not None else None


def saved_plan(path: Path, day: date, book: str, version: str) -> dict | None:
    if not path.exists():
        return None
    with _connect(path) as db:
        return _load_plan(db, book, version, day.isoformat())


def frozen_event_ids(path: Path, book: str, version: str) -> set[str]:
    """已经锁定的场次；文件不存在说明还没有台账，按空集处理。"""
    if not path.exists():
        return set()
    with _connect(path) as db:
        rows = db.execute("SELECT event_id FROM prediction WHERE book = ? AND version = ?",
                          (book, version)).fetchall()
    return {row[0] for row in rows}


def freeze(path: Path, prepared: dict, clock: Callable[[], datetime]) -> dict:
    # Acquire the commit lock up front so a reader cannot delay commit past the deadline.
    prospective_record(prepared, clock())
    with _connect(path, transaction="EXCLUSIVE", create=True) as db:
        plan = _load_plan(db, prepared["book"], prepared["method_version"], prepared["game_day"])
        game = planned_game(plan, prepared["score_game_id"], prepared["home"], prepared["away"])
        cutoff = effective_tipoff(game, timestamp(prepared["starts_at"])) - CUTOFF
        if timestamp(prepared["cutoff_at"]) != cutoff:
            raise ValueError("freeze cutoff differs from the saved day plan; prepare again using the plan")
        record = prospective_record(prepared, clock())
        if plan is not None and game is not None and not plan_precedes_cutoff(plan, cutoff):
            raise ValueError("day plan must be saved before the effective freeze window opens")
        record["planned_starts_at"] = game["starts_at"] if game is not None else None
        try:
            db.execute("INSERT INTO prediction VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
                record["book"], record["method_version"], record["event_id"], record["game_day"],
                record["home"], record["away"], record["score_game_id"], _dump(record),
            ))
        except sqlite3.IntegrityError as exc:
            raise ValueError("prediction already frozen for this book, method and game; existing record untouched") from exc
        check_freeze_deadline(prepared, clock())
    return record


def _find(db: sqlite3.Connection, book: str, version: str, event_id: str) -> tuple[dict, dict | None]:
    row = db.execute("""
        SELECT p.payload, s.payload FROM prediction p
        LEFT JOIN settlement s USING (book, version, event_id)
        WHERE p.book = ? AND p.version = ? AND p.event_id = ?
    """, (book, version, event_id)).fetchone()
    if row is None:
        raise ValueError("no frozen prediction for this book, method and event")
    return json.loads(row[0]), json.loads(row[1]) if row[1] is not None else None


def show(path: Path, book: str, version: str, event_id: str) -> dict:
    with _connect(path) as db:
        prediction, settlement = _find(db, book, version, event_id)
    return {"prediction": prediction, "settlement": settlement}


def settle(path: Path, book: str, version: str, event_id: str, snapshot: Snapshot, clock: Callable[[], datetime]) -> dict:
    with _connect(path, transaction="IMMEDIATE") as db:
        record, existing = _find(db, book, version, event_id)
        if existing is not None:
            return {"status": "already_settled", "settlement": existing}
        result = resolve(record, snapshot, clock())
        if result is None:
            return {"status": "pending", "settlement": None}
        db.execute("INSERT INTO settlement VALUES (?, ?, ?, ?)", (book, version, event_id, _dump(result)))
    return {"status": "settled", "settlement": result}


def _records(db: sqlite3.Connection, book: str, version: str, game_day: str | None = None) -> list[tuple[dict, dict | None]]:
    sql = """
        SELECT p.payload, s.payload FROM prediction p
        LEFT JOIN settlement s USING (book, version, event_id)
        WHERE p.book = ? AND p.version = ?
    """
    params = (book, version)
    if game_day is not None:
        sql += " AND p.game_day = ?"
        params += (game_day,)
    rows = db.execute(sql + " ORDER BY p.event_id", params)
    return [(json.loads(p), json.loads(s) if s is not None else None) for p, s in rows]


def _read_cohort(path: Path, book: str, version: str) -> tuple[dict[str, dict], list[tuple[dict, dict | None]]]:
    if not path.exists():
        return {}, []
    with _connect(path) as db:
        db.execute("BEGIN")
        rows = _records(db, book, version)
        plans = {}
        if _has_plans(db):
            result = db.execute("SELECT game_day, payload FROM day_plan WHERE book = ? AND version = ? ORDER BY game_day DESC",
                                (book, version))
            plans = {day: json.loads(payload) for day, payload in result}
    return plans, rows


def _official_rows(plans: dict[str, dict], rows: list[tuple[dict, dict | None]]) -> list[tuple[dict, dict | None]]:
    return [(record, settlement) for record, settlement in rows
            if sample_status(plans.get(record["game_day"]), record) == "official"]


def report(path: Path, book: str, version: str) -> dict:
    plans, rows = _read_cohort(path, book, version)
    return summarize(_official_rows(plans, rows), book, version)


def dashboard(path: Path, book: str, version: str) -> dict:
    plans, rows = _read_cohort(path, book, version)
    now = datetime.now(timezone.utc)
    by_day = defaultdict(list)
    for record, settlement in rows:
        by_day[record["game_day"]].append((record, settlement))
    days = []
    planned = 0
    for day, plan in plans.items():
        verdict = compare_plan(plan, by_day[day], [], now)
        days.append({"game_day": day, "counts": verdict["counts"], "games": verdict["games"]})
        planned += verdict["counts"]["planned"]
    records = []
    official = []
    diagnostic = Counter()
    for record, settlement in sorted(rows, key=lambda row: timestamp(row[0]["starts_at"]), reverse=True):
        status = sample_status(plans.get(record["game_day"]), record)
        if status == "official":
            official.append((record, settlement))
        else:
            diagnostic[status] += 1
        records.append({"sample_status": status, "prediction": record, "settlement": settlement})
    frozen = len(official)
    return {"book": book, "method_version": version, "records": records, "days": days,
            "summary": summarize(official, book, version),
            "freeze_coverage": {"planned": planned, "frozen": frozen,
                                "rate": round(frozen / planned, 4) if planned else None},
            "diagnostics": {"unplanned": diagnostic["unplanned"],
                            "time_conflict": diagnostic["time_conflict"]}}


def plan_day(path: Path, snapshot: Snapshot, day: date, book: str, version: str,
             clock: Callable[[], datetime]) -> dict:
    plan = build_plan(snapshot, day, book, version, clock())
    key = book, version, day.isoformat()
    with _connect(path, transaction="EXCLUSIVE", create=True) as db:
        now = clock()
        check_plan_deadline(plan, now)
        plan["planned_at"] = now.isoformat()
        if db.execute("SELECT 1 FROM prediction WHERE book = ? AND version = ? AND game_day = ? LIMIT 1", key).fetchone():
            raise ValueError("cannot plan after predictions have already been frozen for this book, method and day")
        try:
            db.execute("INSERT INTO day_plan VALUES (?, ?, ?, ?)", (*key, _dump(plan)))
        except sqlite3.IntegrityError as exc:
            raise ValueError("day plan already saved for this book, method and day; existing plan untouched") from exc
        check_plan_deadline(plan, clock())
    return plan


def reconcile_day(path: Path, day: date, book: str, version: str, snapshots: list[Snapshot],
                  clock: Callable[[], datetime]) -> dict:
    now = clock()
    no_plan = "no saved plan for this book, method and Eastern game day"
    if not path.exists():
        raise ValueError(no_plan)
    with _connect(path) as db:
        db.execute("BEGIN")  # Plan, predictions and settlements must share one read view.
        plan = _load_plan(db, book, version, day.isoformat())
        if plan is None:
            raise ValueError(no_plan)
        records = _records(db, book, version, day.isoformat())
    return compare_plan(plan, records, index_odds(snapshots, now), now)
