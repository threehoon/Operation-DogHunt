"""Build a pregame denominator and reconcile it against the prediction ledger."""

from datetime import date, datetime

from .method import CUTOFF, LOCK_WINDOW, QUOTE_WINDOW
from .snapshots import Snapshot, eastern_day, final_scores, find_event, list_events, season_games, selected_quote, timestamp


class PlanUnavailable(ValueError):
    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


def build_plan(snapshot: Snapshot, day: date, book: str, version: str, now: datetime) -> dict:
    day_text = day.isoformat()
    if eastern_day(now) != day:
        raise ValueError("plan needs a verified season snapshot for the current Eastern game day")
    if (snapshot.completed_at is None or snapshot.completed_at > now
            or snapshot.data.get("through") != day_text or eastern_day(snapshot.completed_at) != day):
        raise PlanUnavailable("plan_schedule_missing", "plan needs a verified season snapshot for the current Eastern game day")
    games = []
    matchups = set()
    for game in season_games(snapshot, day):
        if game["date"] != day_text:
            continue
        if final_scores(game) is not None:
            raise ValueError(f"cannot plan a day with a final game: {game['id']}")
        try:
            tip = timestamp(game.get("status"))
        except ValueError as exc:
            raise ValueError(f"game {game['id']} has no confirmed tipoff in the season snapshot") from exc
        if eastern_day(tip) != day:
            raise ValueError(f"tipoff date differs from the schedule date for game {game['id']}")
        cutoff = tip - CUTOFF
        matchup = game["home"], game["away"]
        if matchup in matchups:
            raise ValueError("ambiguous schedule: multiple games for the same home and away teams")
        matchups.add(matchup)
        games.append({
            "score_game_id": game["id"], "home": game["home"], "away": game["away"],
            "starts_at": tip.isoformat(), "capture_opens_at": (cutoff - QUOTE_WINDOW).isoformat(),
            "cutoff_at": cutoff.isoformat(), "lock_closes_at": (cutoff + LOCK_WINDOW).isoformat(),
        })
    games.sort(key=lambda game: (timestamp(game["starts_at"]), game["score_game_id"]))
    plan = {"game_day": day_text, "book": book, "method_version": version,
            "planned_at": now.isoformat(), "source": snapshot.reference(), "games": games}
    check_plan_deadline(plan, now)
    return plan


def check_plan_deadline(plan: dict, now: datetime) -> None:
    if eastern_day(now).isoformat() != plan["game_day"] or timestamp(plan["source"]["capture_completed_at"]) > now:
        raise ValueError("plan needs a verified season snapshot for the current Eastern game day")
    if plan["games"]:
        first = plan["games"][0]  # build_plan sorts games by tipoff.
        if now >= timestamp(first["cutoff_at"]):
            raise PlanUnavailable("plan_window_closed", f"plan must be saved before the first freeze window opens: game {first['score_game_id']}")


def planned_game(plan: dict | None, score_game_id: int | None, home: str, away: str) -> dict | None:
    if plan is None or score_game_id is None:
        return None
    identity = score_game_id, home, away
    return next((g for g in plan["games"] if (g["score_game_id"], g["home"], g["away"]) == identity), None)


def effective_tipoff(game: dict | None, odds_tipoff: datetime) -> datetime:
    return min(timestamp(game["starts_at"]), odds_tipoff) if game is not None else odds_tipoff


def plan_precedes_cutoff(plan: dict, cutoff: datetime) -> bool:
    return timestamp(plan["planned_at"]) < cutoff


def index_odds(snapshots: list[Snapshot], now: datetime) -> list[tuple[Snapshot, list[dict]]]:
    indexed = []
    for snapshot in sorted(snapshots, key=lambda item: (item.observed, item.sha256)):
        if snapshot.observed > now:
            raise ValueError("reconciliation odds snapshot was observed after now")
        if snapshot.data.get("odds_format") != "decimal":
            raise ValueError("expected odds_format=decimal")
        indexed.append((snapshot, list_events(snapshot)))
    return indexed


def _odds_evidence(game: dict, book: str, indexed: list[tuple[Snapshot, list[dict]]]) -> dict:
    tip = timestamp(game["starts_at"])
    day = eastern_day(tip)
    evidence = []
    for snapshot, events in indexed:
        matches = [event for event in events
                   if (event["home"], event["away"]) == (game["home"], game["away"])
                   and eastern_day(timestamp(event["starts_at"])) == day]
        candidate = matches[0] if len(matches) == 1 else None
        odds_tip = timestamp(candidate["starts_at"]) if candidate is not None else None
        cutoff = (effective_tipoff(game, odds_tip) if odds_tip is not None else tip) - CUTOFF
        in_window = cutoff - QUOTE_WINDOW <= snapshot.observed <= cutoff
        if eastern_day(snapshot.observed) != day and not in_window:
            continue
        event_id = candidate["event_id"] if candidate is not None else None
        if not matches:
            reason = "event_missing_from_snapshot"
        elif event_id is None or sum(event["event_id"] == event_id for event in events) != 1:
            reason = "odds_event_ambiguous"
        elif not in_window:
            reason = "odds_outside_capture_window"
        elif snapshot.completed_at is None:
            reason = "odds_capture_completion_unknown"
        else:
            _, reason = selected_quote(snapshot, find_event(snapshot, event_id), book)
        evidence.append({"source": snapshot.reference(), "event_id": event_id,
                         "status": reason or "usable_quote",
                         "odds_starts_at": candidate["starts_at"] if candidate is not None else None,
                         "tipoff_differs_from_plan": odds_tip is not None and odds_tip != tip,
                         "cutoff_at": cutoff.isoformat()})
    usable = any(item["status"] == "usable_quote" for item in evidence)
    if usable:
        status = "usable_quote_found"
    elif not evidence:
        status = "no_odds_evidence_supplied_for_game"
    else:
        status = "no_usable_quote_in_supplied_snapshots"
    return {"status": status, "snapshots": evidence, "usable_quote_found": usable}


def _fits_plan(plan: dict, game: dict, record: dict) -> bool:
    cutoff = effective_tipoff(game, timestamp(record["starts_at"])) - CUTOFF
    frozen = timestamp(record["frozen_at"])
    odds_capture = record["sources"]["odds"]["capture_completed_at"]
    season = record["sources"]["season"]
    season_capture = season["capture_completed_at"] if season else None
    return (plan_precedes_cutoff(plan, cutoff) and cutoff <= frozen <= cutoff + LOCK_WINDOW
            and odds_capture is not None and cutoff - QUOTE_WINDOW <= timestamp(odds_capture) <= cutoff
            and season_capture is not None and timestamp(season_capture) <= cutoff)


def sample_status(plan: dict | None, record: dict) -> str:
    game = planned_game(plan, record["score_game_id"], record["home"], record["away"])
    if plan is None or game is None:
        return "unplanned"
    return "official" if _fits_plan(plan, game, record) else "time_conflict"


def compare_plan(plan: dict, records: list[tuple[dict, dict | None]],
                 indexed: list[tuple[Snapshot, list[dict]]], now: datetime) -> dict:
    if timestamp(plan["planned_at"]) > now:
        raise ValueError("reconciliation clock precedes the saved plan")
    by_id = {record["score_game_id"]: (record, settlement) for record, settlement in records
             if record["score_game_id"] is not None}
    matched = set()
    counts = dict.fromkeys(("planned", "frozen", "settled", "awaiting_freeze", "missed_freeze", "frozen_time_conflict"), 0)
    counts["planned"] = len(plan["games"])
    games = []
    for game in plan["games"]:
        row = dict(game)
        linked = by_id.get(game["score_game_id"])
        if linked and (linked[0]["home"], linked[0]["away"]) == (game["home"], game["away"]):
            record, settlement = linked
            matched.add(record["event_id"])
            row.update(event_id=record["event_id"], frozen_at=record["frozen_at"],
                       frozen_starts_at=record["starts_at"], decision=record["decision"])
            if sample_status(plan, record) == "official":
                counts["frozen"] += 1
                counts["settled"] += settlement is not None
                row["status"] = "settled" if settlement is not None else "frozen_pending_settlement"
            else:
                counts["frozen_time_conflict"] += 1
                row["status"] = "frozen_time_conflict"
        else:
            status = "missed_freeze" if now > timestamp(game["lock_closes_at"]) else "awaiting_freeze"
            counts[status] += 1
            row.update(status=status, odds_evidence=_odds_evidence(game, plan["book"], indexed))
        games.append(row)
    outside = [{"event_id": record["event_id"], "score_game_id": record["score_game_id"],
                "home": record["home"], "away": record["away"], "settled": settlement is not None}
               for record, settlement in records if record["event_id"] not in matched]
    counts["unplanned_frozen"] = len(outside)
    return {**plan, "checked_at": now.isoformat(), "games": games, "counts": counts,
            "freeze_coverage_of_planned": round(counts["frozen"] / counts["planned"], 4) if counts["planned"] else None,
            "unplanned_frozen": outside}
