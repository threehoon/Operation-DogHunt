"""Read explicit local snapshots; keep source timestamps and fingerprints."""

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.services.odds.board import parse_time
from app.services.odds.schedule import TEAM_BY_ABBR
from app.services.odds.season import season_start_year

from .method import QUOTE_WINDOW

TEAMS = frozenset(TEAM_BY_ABBR.values())


@dataclass(frozen=True)
class Snapshot:
    data: dict
    observed: datetime
    filename: str
    sha256: str
    completed_at: datetime | None = None

    def reference(self) -> dict:
        return {"snapshot": self.filename, "fetched_at": self.data["fetched_at"], "sha256": self.sha256,
                "capture_completed_at": self.completed_at.isoformat() if self.completed_at is not None else None}


def timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("expected a timestamp with timezone")
    return parse_time(value)


def eastern_day(value: datetime) -> date:
    try:
        eastern = ZoneInfo("America/New_York")
    except ZoneInfoNotFoundError:
        raise ValueError("NBA spread pilot requires America/New_York timezone data") from None
    return value.astimezone(eastern).date()


def load_snapshot(path: Path) -> Snapshot:
    raw = path.read_bytes()
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("snapshot must contain a JSON object")
    fetched = timestamp(data.get("fetched_at"))
    completed = timestamp(data["capture_completed_at"]) if "capture_completed_at" in data else None
    if completed is not None and completed < fetched:
        raise ValueError("capture completion precedes the snapshot fetch time")
    return Snapshot(data, completed or fetched, f"{path.parent.name}/{path.name}", hashlib.sha256(raw).hexdigest(), completed)


def _rows(value: object, field: str) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ValueError(f"invalid snapshot list: {field}")
    return value


def _team(value: object) -> bool:
    return isinstance(value, str) and value in TEAMS


def _nba_rows(snapshot: Snapshot) -> list[dict]:
    data = snapshot.data
    if data.get("sport") != "basketball_nba" or data.get("provider") != "The Odds API":
        raise ValueError("expected an NBA snapshot from The Odds API")
    return _rows(data.get("raw_events"), "raw_events")


def _validate_event(event: dict) -> dict:
    home, away = event.get("home_team"), event.get("away_team")
    if not isinstance(event.get("id"), str) or not event["id"]:
        raise ValueError("invalid NBA event ID")
    if not _team(home) or not _team(away) or home == away:
        raise ValueError("invalid NBA event teams")
    return event


def list_events(snapshot: Snapshot) -> list[dict]:
    events = []
    for event in _nba_rows(snapshot):
        if event.get("sport_key") != "basketball_nba":
            continue
        _validate_event(event)
        events.append({
            "event_id": event["id"], "starts_at": timestamp(event.get("commence_time")).isoformat(),
            "home": event["home_team"], "away": event["away_team"],
            "books": [b["key"] for b in _rows(event.get("bookmakers", []), "bookmakers")
                      if isinstance(b.get("key"), str)],
        })
    return events


def find_event(snapshot: Snapshot, event_id: str) -> dict:
    matches = [e for e in _nba_rows(snapshot) if e.get("id") == event_id]
    if len(matches) != 1 or matches[0].get("sport_key") != "basketball_nba":
        raise ValueError("NBA event not found uniquely in the odds snapshot")
    return _validate_event(matches[0])


def _number(value: object) -> float | None:
    if type(value) in (float, int):
        try:
            number = float(value)
        except OverflowError:
            return None
        if math.isfinite(number):
            return number
    return None


def selected_quote(snapshot: Snapshot, event: dict, book: str) -> tuple[dict | None, str | None]:
    books = [b for b in _rows(event.get("bookmakers", []), "bookmakers") if b.get("key") == book]
    if len(books) != 1:
        return None, "book_missing_or_ambiguous"
    markets = [m for m in _rows(books[0].get("markets", []), "markets") if m.get("key") == "spreads"]
    if len(markets) != 1:
        return None, "spread_missing_or_ambiguous"
    market = markets[0]
    try:
        updated = timestamp(market.get("last_update"))
    except ValueError:
        return None, "spread_update_time_missing_or_invalid"
    if not snapshot.observed - QUOTE_WINDOW <= updated <= snapshot.observed:
        return None, "spread_update_not_fresh_at_capture"
    rows = _rows(market.get("outcomes", []), "outcomes")
    prices, points = [], []
    for team in (event["home_team"], event["away_team"]):
        matches = [row for row in rows if row.get("name") == team]
        if len(matches) != 1:
            return None, "spread_not_two_sided"
        price, point = _number(matches[0].get("price")), _number(matches[0].get("point"))
        if price is None or not 1 < price <= 100 or point is None or abs(point) > 100 or point * 2 % 1:
            return None, "spread_invalid_line_or_decimal_price"
        prices.append(price)
        points.append(point)
    if points[0] != -points[1] or len(rows) != 2:
        return None, "spread_not_complementary"
    return {
        "updated_at": updated.isoformat(), "home_handicap": points[0], "away_handicap": points[1],
        "market_home_margin": -points[0], "home_price": prices[0], "away_price": prices[1],
    }, None


def season_games(snapshot: Snapshot, game_day: date) -> list[dict]:
    data = snapshot.data
    if (data.get("provider") != "BALLDONTLIE" or data.get("season_type") != "regular"
            or data.get("season") != season_start_year(game_day)):
        raise ValueError("expected the matching NBA regular-season BALLDONTLIE snapshot")
    rows = _rows(data.get("games"), "games")
    ids: set[int] = set()
    for g in rows:
        game_id = g.get("id")
        day_value = g.get("date")
        if (type(game_id) is not int or game_id <= 0 or game_id in ids or not isinstance(day_value, str)
                or not _team(g.get("home")) or not _team(g.get("away")) or g["home"] == g["away"]):
            raise ValueError("invalid or duplicate season game")
        row_day = date.fromisoformat(day_value)
        if row_day.isoformat() != day_value or season_start_year(row_day) != data["season"]:
            raise ValueError("invalid season game date")
        ids.add(game_id)
    return rows


def final_scores(game: dict) -> tuple[int, int] | None:
    # The normalizer only attaches scores to final games; reject incomplete/impossible values.
    home, away = game.get("home_score"), game.get("away_score")
    if type(home) is int and type(away) is int and 0 < home <= 300 and 0 < away <= 300 and home != away:
        return home, away
    return None


def same_match(rows: list[dict], day: str, home: str, away: str) -> dict | None:
    matches = [g for g in rows if (g["date"], g["home"], g["away"]) == (day, home, away)]
    if len(matches) > 1:
        raise ValueError("ambiguous score-provider game: multiple matches on the same date")
    return matches[0] if matches else None
