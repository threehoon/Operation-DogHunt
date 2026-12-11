"""Read-only as-of analysis and the shared prospective enrollment rules."""

from datetime import datetime

from .method import CUTOFF, LOCK_WINDOW, QUOTE_WINDOW, VERSION, assess, estimate
from .planning import effective_tipoff, planned_game
from .snapshots import Snapshot, eastern_day, final_scores, find_event, same_match, season_games, selected_quote, timestamp


def prepare(odds: Snapshot, season: Snapshot | None, event_id: str, book: str, now: datetime,
            *, plan: dict | None = None) -> dict:
    event = find_event(odds, event_id)
    if odds.data.get("odds_format") != "decimal":
        raise ValueError("expected odds_format=decimal")
    start = timestamp(event.get("commence_time"))
    day = eastern_day(start)
    home, away = event["home_team"], event["away_team"]
    games, score_game = [], None
    if season is not None and season.observed <= min(now, start - CUTOFF):
        games = season_games(season, day)
        score_game = same_match(games, day.isoformat(), home, away)
    scheduled = planned_game(plan, score_game["id"] if score_game else None, home, away)
    cutoff = effective_tipoff(scheduled, start) - CUTOFF
    as_of = min(now, cutoff)
    if odds.observed > as_of:
        raise ValueError("odds snapshot was not observed by the analysis cutoff")
    prediction = None
    season_ref = season.reference() if season is not None else None
    if season is None:
        issue = "no_season_snapshot"
    elif season.observed > as_of:
        issue = "season_snapshot_after_analysis_cutoff"
        score_game = None
    else:
        if score_game is not None and final_scores(score_game) is not None:
            raise ValueError("season snapshot already marks the candidate event final at the pregame cutoff")
        # A trusted snapshot can still contain an anomalous future row. Exclude the
        # observation's calendar day as well as the analysis and game days.
        before = min(eastern_day(as_of), day, eastern_day(season.observed))
        finals = [g for g in games if final_scores(g) is not None]
        prediction, issue = estimate(finals, before.isoformat(), home, away)
    quote, quote_issue = selected_quote(odds, event, book)
    in_window = cutoff - QUOTE_WINDOW <= odds.observed <= cutoff
    capture_issues = []
    if not in_window:
        capture_issues.append("odds_outside_capture_window")
    elif odds.completed_at is None:
        capture_issues.append("odds_capture_completion_unknown")
    if season is not None and season.observed <= as_of:
        if season.completed_at is None:
            capture_issues.append("season_capture_completion_unknown")
        if score_game is None:
            capture_issues.append("regular_season_game_unconfirmed")
    eligible_quote = quote if in_window and odds.completed_at is not None else None
    reasons = [x for x in (issue, quote_issue) if x]
    decision_estimate = None if capture_issues else prediction
    return {
        "method_version": VERSION, "market": "full_game_spread", "book": book,
        "event_id": event_id, "starts_at": start.isoformat(), "game_day": day.isoformat(),
        "planned_starts_at": scheduled["starts_at"] if scheduled is not None else None,
        "home": home, "away": away, "score_game_id": score_game["id"] if score_game else None,
        "as_of": as_of.isoformat(), "cutoff_at": cutoff.isoformat(),
        "capture_opens_at": (cutoff - QUOTE_WINDOW).isoformat(),
        "lock_closes_at": (cutoff + LOCK_WINDOW).isoformat(),
        "sources": {"odds": odds.reference(), "season": season_ref},
        "estimate": prediction, "quote": eligible_quote,
        "decision": assess(decision_estimate, eligible_quote, reasons + capture_issues),
        "diagnostic": {"quote": quote, "comparison": assess(prediction, quote, reasons)}
        if capture_issues else None,
    }


_OUTSIDE_WINDOW = ("outside_lock_window", "freeze only between 60 and 45 minutes before tipoff")


def _in_lock_window(cutoff: datetime, now: datetime) -> bool:
    return cutoff <= now <= cutoff + LOCK_WINDOW


def check_freeze_deadline(prepared: dict, now: datetime) -> None:
    if not _in_lock_window(timestamp(prepared["cutoff_at"]), now):
        raise FreezeUnavailable(*_OUTSIDE_WINDOW)


def prospective_issues(prepared: dict, now: datetime) -> list[tuple[str, str]]:
    """锁定合规判据的唯一出处：CLI 抛错与网页提示都从这里取，避免两处规则漂移。"""
    cutoff = timestamp(prepared["cutoff_at"])
    odds_completion = prepared["sources"]["odds"]["capture_completed_at"]
    season = prepared["sources"]["season"]
    checks = (
        (not _in_lock_window(cutoff, now), *_OUTSIDE_WINDOW),
        (timestamp(prepared["as_of"]) != cutoff, "sources_not_reread",
         "re-read sources after the analysis cutoff before freezing"),
        (not odds_completion, "odds_capture_unknown",
         "freeze needs a verified odds capture completion time"),
        (odds_completion is not None and not cutoff - QUOTE_WINDOW <= timestamp(odds_completion) <= cutoff,
         "odds_capture_outside_window",
         "freeze needs an odds capture between 75 and 60 minutes before tipoff"),
        (not season or not season["capture_completed_at"] or timestamp(season["capture_completed_at"]) > cutoff,
         "season_capture_missing",
         "freeze needs a verified season capture completed by the cutoff"),
        (prepared["score_game_id"] is None, "game_not_confirmed",
         "freeze needs this regular-season game confirmed by the pregame season snapshot"),
    )
    return [(code, message) for failed, code, message in checks if failed]


class FreezeUnavailable(ValueError):
    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


def prospective_record(prepared: dict, now: datetime) -> dict:
    issues = prospective_issues(prepared, now)
    if issues:
        raise FreezeUnavailable(*issues[0])
    return {**{k: v for k, v in prepared.items() if k != "diagnostic"},
            "cohort": "prospective", "frozen_at": now.isoformat()}
