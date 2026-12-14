"""Resolve wager games using already-saved local snapshots only."""

import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app.schemas.wagers import ODDS_REF, REF_PATTERN, BoardOptions, CandidateGame, GameOptions, TimeSource
from app.services.odds.board import SNAPSHOT_ROOT, STALE_SECONDS, parse_time
from app.services.odds.schedule import SCHEDULE_ROOT, TEAM_BY_ABBR
from app.services.odds.season import SEASON_ROOT, season_start_year

TEAM_CODE = {name: code for code, name in TEAM_BY_ABBR.items()}


def eastern_day(value: datetime) -> date:
    return value.astimezone(ZoneInfo("America/New_York")).date()


def _timestamp(value: object) -> datetime | None:
    try:
        return parse_time(value) if isinstance(value, str) else None
    except (ValueError, OverflowError):
        return None


def _for_day(value: object, day: date) -> datetime | None:
    timestamp = _timestamp(value)
    try:
        return timestamp if timestamp is not None and eastern_day(timestamp) == day else None
    except OverflowError:
        return None


def _date_text(value: object) -> bool:
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _snapshot_rows(root: Path, filename: str, rows_key: str):
    """Readable snapshots, newest first, with the capture time kept for freshness checks."""
    try:
        paths = list(root.glob(f"*/{filename}"))
    except OSError:
        return []
    snapshots = []
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        if not isinstance(data, dict) or not isinstance(data.get(rows_key), list):
            continue
        fetched = _timestamp(data.get("fetched_at"))
        captured = _timestamp(data.get("capture_completed_at")) if "capture_completed_at" in data else fetched
        if fetched is not None and captured is not None and captured >= fetched:
            snapshots.append((captured, path, data))
    snapshots.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return snapshots


def _snapshots(root: Path, filename: str, rows_key: str):
    return [row[2] for row in _snapshot_rows(root, filename, rows_key)]


def _schedule_rows(day: date) -> tuple[list, bool]:
    for snapshot in _snapshots(SCHEDULE_ROOT, "schedule.json", "games"):
        dates = snapshot.get("dates")
        if isinstance(dates, list) and all(_date_text(value) for value in dates) and day.isoformat() in dates:
            return snapshot["games"], True
    for snapshot in _snapshots(SEASON_ROOT, "season.json", "games"):
        if type(snapshot.get("season")) is int and snapshot["season"] == season_start_year(day):
            return snapshot["games"], False
    return [], False


def _teams(home: object, away: object) -> tuple[str, str] | None:
    if not isinstance(home, str) or not isinstance(away, str) or home == away:
        return None
    if home not in TEAM_CODE or away not in TEAM_CODE:
        return None
    return TEAM_CODE[home], TEAM_CODE[away]


def _odds_times(day: date) -> dict[tuple[str, str], list[datetime]]:
    snapshots = _snapshots(SNAPSHOT_ROOT, "snapshot.json", "raw_events")
    if not snapshots:
        return {}
    # Preserve distinct event IDs even when the teams and kickoff are equal.
    events: dict[str, set[tuple[tuple[str, str], datetime]]] = {}
    for row in snapshots[0]["raw_events"]:
        if not isinstance(row, dict) or row.get("sport_key") != "basketball_nba":
            continue
        event_id = row.get("id")
        teams = _teams(row.get("home_team"), row.get("away_team"))
        start = _for_day(row.get("commence_time"), day)
        if isinstance(event_id, str) and event_id and start is not None and teams is not None:
            events.setdefault(event_id, set()).add((teams, start))
    matches: dict[tuple[str, str], list[datetime]] = {}
    for event in events.values():
        for teams, start in event:
            # A conflicting duplicate must make that matchup ambiguous as well.
            matches.setdefault(teams, []).extend([start] * len(event))
    return matches


def _game_ref(day: date, provider_id: int, teams: tuple[str, str],
              start: datetime | None, source: TimeSource | None) -> str:
    iso_start = start.isoformat().replace("+00:00", "Z") if start is not None else None
    data = [day.isoformat(), *teams, iso_start, source]
    digest = hashlib.sha256(json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()[:16]
    return f"bdl:{day.isoformat()}:{provider_id}:{digest}"


def _odds_candidates(raw_events: list) -> list[CandidateGame]:
    """Every unambiguous NBA event in one snapshot, newest kickoff last."""
    events: dict[str, set[tuple[tuple[str, str], datetime]]] = {}
    for row in raw_events:
        if not isinstance(row, dict) or row.get("sport_key") != "basketball_nba":
            continue
        event_id = row.get("id")
        if not isinstance(event_id, str) or ODDS_REF.fullmatch(f"odds:{event_id}") is None:
            continue
        teams = _teams(row.get("home_team"), row.get("away_team"))
        start = _timestamp(row.get("commence_time"))
        if teams is not None and start is not None:
            events.setdefault(event_id, set()).add((teams, start))
    games = []
    for event_id, seen in events.items():
        # Reusing one ID for two different games makes that reference unusable.
        if len(seen) != 1:
            continue
        ((home, away), start) = next(iter(seen))
        try:
            day = eastern_day(start)
        except OverflowError:
            continue
        games.append(CandidateGame(game_ref=f"odds:{event_id}", game_date=day, home_team=home, away_team=away,
                                   commence_time=start, time_source="odds"))
    games.sort(key=lambda game: (game.commence_time, game.game_ref))
    return games


def _latest_odds() -> dict | None:
    """The newest snapshot only; a broken newest file must not be replaced by older data."""
    try:
        paths = sorted(SNAPSHOT_ROOT.glob("*/snapshot.json"), reverse=True)
    except OSError:
        return None
    if not paths:
        return None
    try:
        data = json.loads(paths[0].read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("raw_events"), list):
        return None
    return data


def board_options(now: datetime | None = None) -> BoardOptions:
    """Games of the odds board, so a wager can be recorded against the same match."""
    snapshot = _latest_odds()
    if snapshot is None:
        return BoardOptions(status="unavailable", fetched_at=None, stale=True, games=[])
    fetched = _timestamp(snapshot.get("fetched_at"))
    games = _odds_candidates(snapshot["raw_events"])
    if fetched is None:
        return BoardOptions(status="unavailable", fetched_at=None, stale=True, games=[])
    age = ((now or datetime.now(timezone.utc)) - fetched).total_seconds()
    stale = age > STALE_SECONDS or age < -60
    return BoardOptions(status="available" if games else "empty", fetched_at=fetched, stale=stale, games=games)


def _odds_game(event_id: str) -> tuple[CandidateGame, datetime] | None:
    reference = f"odds:{event_id}"
    for captured, _, snapshot in _snapshot_rows(SNAPSHOT_ROOT, "snapshot.json", "raw_events"):
        found = [game for game in _odds_candidates(snapshot["raw_events"]) if game.game_ref == reference]
        if found:
            return found[0], captured
    return None


def list_games(day: date) -> GameOptions:
    rows, covered = _schedule_rows(day)
    matches: dict[int, set[tuple[tuple[str, str], datetime | None]]] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("date") != day.isoformat():
            continue
        provider_id = row.get("id")
        teams = _teams(row.get("home"), row.get("away"))
        if type(provider_id) is not int or not 0 < provider_id < 10**58 or teams is None:
            continue
        start = _for_day(row.get("starts_at"), day) or _for_day(row.get("status"), day)
        matches.setdefault(provider_id, set()).add((teams, start))

    candidates = [(provider_id, *next(iter(game))) for provider_id, game in matches.items() if len(game) == 1]
    odds = _odds_times(day) if any(start is None for _, _, start in candidates) else {}
    games = []
    for provider_id, teams, start in candidates:
        source: TimeSource | None = "schedule" if start is not None else None
        times = odds.get(teams, [])
        if start is None and len(times) == 1:
            start, source = times[0], "odds"
        games.append(CandidateGame(
            game_ref=_game_ref(day, provider_id, teams, start, source), game_date=day,
            home_team=teams[0], away_team=teams[1], commence_time=start, time_source=source,
        ))
    games.sort(key=lambda game: (game.commence_time or datetime.max.replace(tzinfo=timezone.utc), game.game_ref))
    return GameOptions(game_date=day, games=games, availability="available" if games else "empty" if covered else "unavailable",
                       board=board_options())


def resolve_reference(reference: str) -> CandidateGame | None:
    match = REF_PATTERN.fullmatch(reference)
    if match is not None:
        day = date.fromisoformat(match[1])
        return next((game for game in list_games(day).games if game.game_ref == reference), None)
    odds = ODDS_REF.fullmatch(reference)
    found = None if odds is None else _odds_game(odds[1])
    return None if found is None else found[0]


def odds_stale(reference: str, now: datetime | None = None) -> bool:
    """True when an odds reference only resolves from a snapshot too old to record a new wager."""
    match = ODDS_REF.fullmatch(reference)
    found = None if match is None else _odds_game(match[1])
    if found is None:
        return False
    age = ((now or datetime.now(timezone.utc)) - found[1]).total_seconds()
    return age > STALE_SECONDS or age < -60
