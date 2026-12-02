"""Settle against the locked handicap and compare estimates on the same games."""

from datetime import date, datetime
from decimal import Decimal
from statistics import mean

from .snapshots import Snapshot, final_scores, same_match, season_games, timestamp


def resolve(record: dict, snapshot: Snapshot, now: datetime) -> dict | None:
    if not timestamp(record["starts_at"]) < snapshot.observed <= now:
        raise ValueError("settlement needs a score snapshot observed after tipoff and no later than now")
    rows = season_games(snapshot, date.fromisoformat(record["game_day"]))
    game = same_match(rows, record["game_day"], record["home"], record["away"])
    pinned_id = record["score_game_id"]
    if game is None:
        return None
    if pinned_id != game["id"]:
        raise ValueError("final score game ID differs from the pregame match")
    scores = final_scores(game)
    if scores is None:
        return None
    home_score, away_score = scores
    margin = home_score - away_score
    quote, decision = record["quote"], record["decision"]
    result, units, market_result = "no_action", None, None
    if quote is not None:
        covered = margin + quote["home_handicap"]
        market_result = "home" if covered > 0 else "away" if covered < 0 else "push"
        if decision["status"] == "lean":
            side = decision["side"]
            if market_result == "push":
                result, units = "push", 0.0
            elif market_result == side:
                result, units = "win", float(Decimal(str(quote[f"{side}_price"])) - 1)
            else:
                result, units = "loss", -1.0
    return {
        "source": snapshot.reference(), "score_game_id": game["id"], "settled_at": now.isoformat(),
        "home_score": home_score, "away_score": away_score, "actual_home_margin": margin,
        "market_result": market_result, "result": result, "simulated_units": units,
    }


def summarize(rows: list[tuple[dict, dict | None]], book: str, version: str) -> dict:
    settled = [(r, s) for r, s in rows if s is not None]
    paired = [(r, s) for r, s in settled if r["quote"] is not None and r["estimate"] is not None]
    actions = [s for _, s in settled if s["simulated_units"] is not None]
    wins, losses, pushes = (sum(s["result"] == outcome for s in actions) for outcome in ("win", "loss", "push"))
    units = sum((Decimal(str(s["simulated_units"])) for s in actions), Decimal(0))
    locked_leans = sum(r["decision"]["status"] == "lean" for r, _ in rows)
    return {
        "cohort": "prospective", "method_version": version, "book": book,
        "counts": {
            "locked": len(rows), "settled": len(settled), "pending": len(rows) - len(settled),
            "insufficient_data": sum(r["decision"]["status"] == "insufficient_data" for r, _ in rows),
            "pass": sum(r["decision"]["status"] == "pass" for r, _ in rows), "lean": locked_leans,
        },
        "paired_mae": {
            "games": len(paired),
            "method": round(mean(abs(r["estimate"]["home_margin"] - s["actual_home_margin"]) for r, s in paired), 4) if paired else None,
            "unadjusted": round(mean(abs(r["estimate"]["base_home_margin"] - s["actual_home_margin"]) for r, s in paired), 4) if paired else None,
            "market": round(mean(abs(r["quote"]["market_home_margin"] - s["actual_home_margin"]) for r, s in paired), 4) if paired else None,
        },
        "direction": {
            "settled_leans": len(actions), "wins": wins, "losses": losses, "pushes": pushes,
            "win_rate_excluding_pushes": round(wins / (wins + losses), 4) if wins + losses else None,
            "lean_coverage_of_locked": round(locked_leans / len(rows), 4) if rows else None,
        },
        "simulation": {
            "units_per_lean": 1, "net_units": round(float(units), 4) if actions else None,
            "return_on_staked_units": round(float(units / len(actions)), 4) if actions else None,
        },
    }
