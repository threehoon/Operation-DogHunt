"""Frozen spread-v1 rules. A positive margin always means home by that many."""

from datetime import timedelta
from statistics import mean

from app.services.odds.season import MIN_TEAM_GAMES, ratings

VERSION = "spread-v1"
CUTOFF = timedelta(minutes=60)
QUOTE_WINDOW = timedelta(minutes=15)
LOCK_WINDOW = timedelta(minutes=15)
EDGE_POINTS = 2.0
RECENT_GAMES = 5
RECENT_WEIGHT = 0.25
MAX_ADJUSTMENT = 2.0


def estimate(games: list[dict], before: str, home: str, away: str) -> tuple[dict | None, str | None]:
    # Callers only pass validated, observed finals. Keep selection independent of line and price.
    eligible = sorted(
        (g for g in games if g["date"] < before), key=lambda g: (g["date"], g["id"])
    )
    solved = ratings(eligible, before)
    if solved is None:
        return None, "too_few_league_games"
    teams, team_rating = solved["teams"], solved["rating"]
    if any(teams.get(team, {}).get("games", 0) < MIN_TEAM_GAMES for team in (home, away)):
        return None, "too_few_team_games"

    home_edge = solved["home_edge"]
    base = round(team_rating[home] - team_rating[away] + home_edge, 2)

    def recent(team: str) -> tuple[float, list[int]]:
        sample = [g for g in eligible if team in (g["home"], g["away"])][-RECENT_GAMES:]
        residuals = []
        for g in sample:
            expected = team_rating[g["home"]] - team_rating[g["away"]] + home_edge
            residual = (g["home_score"] - g["away_score"]) - expected
            residuals.append(residual if g["home"] == team else -residual)
        return round(mean(residuals), 2), [g["id"] for g in sample]

    home_residual, home_games = recent(home)
    away_residual, away_games = recent(away)
    adjustment = round(max(-MAX_ADJUSTMENT, min(MAX_ADJUSTMENT, RECENT_WEIGHT * (home_residual - away_residual))), 2)
    return {
        "home_margin": round(base + adjustment, 2),
        "base_home_margin": base,
        "factors": {
            "league_home_edge": home_edge,
            "home_rating": round(team_rating[home], 4),
            "away_rating": round(team_rating[away], 4),
            "home_season_games": teams[home]["games"],
            "away_season_games": teams[away]["games"],
            "home_recent_game_ids": home_games,
            "away_recent_game_ids": away_games,
            "home_recent_residual": home_residual,
            "away_recent_residual": away_residual,
            "recent_adjustment": adjustment,
            "league_games": solved["games"],
            "excludes_games_on_or_after": before,
            "injuries": "not_modeled",
            "rest": "not_modeled",
        },
    }, None


def assess(prediction: dict | None, quote: dict | None, missing: list[str]) -> dict:
    if prediction is None or quote is None:
        return {"status": "insufficient_data", "reasons": missing}
    edge = round(prediction["home_margin"] - quote["market_home_margin"], 2)
    if abs(edge) < EDGE_POINTS:
        return {"status": "pass", "edge_home_points": edge, "minimum_gap": EDGE_POINTS}
    return {
        "status": "lean", "side": "home" if edge > 0 else "away",
        "edge_home_points": edge, "minimum_gap": EDGE_POINTS,
    }
