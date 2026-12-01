"""Append-only command surface over a local SQLite ledger."""

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager, closing
from datetime import date, datetime
from pathlib import Path

from .method import CUTOFF
from .planning import build_plan, compare_plan, effective_tipoff, index_odds, planned_game
from .prediction import prospective_record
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
def _connect(path: Path, *, write: bool = False, create: bool = False) -> Iterator[sqlite3.Connection]:
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    mode = "rwc" if create else "rw" if write else "ro"
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        if create:
            db.executescript(_SCHEMA)
        with db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db


def _load_plan(db: sqlite3.Connection, book: str, version: str, game_day: str) -> dict | None:
    if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'day_plan'").fetchone() is None:
        return None
    row = db.execute("SELECT payload FROM day_plan WHERE book = ? AND version = ? AND game_day = ?",
                     (book, version, game_day)).fetchone()
    return json.loads(row[0]) if row is not None else None


def saved_plan(path: Path, day: date, book: str, version: str) -> dict | None:
    if not path.exists():
        return None
    with _connect(path) as db:
        return _load_plan(db, book, version, day.isoformat())


def freeze(path: Path, prepared: dict, clock: Callable[[], datetime]) -> dict:
    # Recheck after obtaining SQLite's writer lock, not just when computation started.
    prospective_record(prepared, clock())
    with _connect(path, write=True, create=True) as db:
        plan = _load_plan(db, prepared["book"], prepared["method_version"], prepared["game_day"])
        game = planned_game(plan, prepared["score_game_id"], prepared["home"], prepared["away"])
        cutoff = effective_tipoff(game, timestamp(prepared["starts_at"])) - CUTOFF
        if timestamp(prepared["cutoff_at"]) != cutoff:
            raise ValueError("freeze cutoff differs from the saved day plan; prepare again using the plan")
        record = prospective_record(prepared, clock())
        if game is not None and timestamp(plan["planned_at"]) > timestamp(record["frozen_at"]):
            raise ValueError("freeze clock precedes the saved day plan")
        record["planned_starts_at"] = game["starts_at"] if game is not None else None
        try:
            db.execute("INSERT INTO prediction VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
                record["book"], record["method_version"], record["event_id"], record["game_day"],
                record["home"], record["away"], record["score_game_id"], _dump(record),
            ))
        except sqlite3.IntegrityError as exc:
            raise ValueError("prediction already frozen for this book, method and game; existing record untouched") from exc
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
    with _connect(path, write=True) as db:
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


def report(path: Path, book: str, version: str) -> dict:
    if not path.exists():
        return summarize([], book, version)
    with _connect(path) as db:
        return summarize(_records(db, book, version), book, version)


def plan_day(path: Path, snapshot: Snapshot, day: date, book: str, version: str,
             clock: Callable[[], datetime]) -> dict:
    build_plan(snapshot, day, book, version, clock())
    key = book, version, day.isoformat()
    with _connect(path, write=True, create=True) as db:
        plan = build_plan(snapshot, day, book, version, clock())
        if db.execute("SELECT 1 FROM prediction WHERE book = ? AND version = ? AND game_day = ? LIMIT 1", key).fetchone():
            raise ValueError("cannot plan after predictions have already been frozen for this book, method and day")
        try:
            db.execute("INSERT INTO day_plan VALUES (?, ?, ?, ?)", (*key, _dump(plan)))
        except sqlite3.IntegrityError as exc:
            raise ValueError("day plan already saved for this book, method and day; existing plan untouched") from exc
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
