"""离线回测：只用本地比分与历史盘口快照，不访问外部服务、不调用模型。

用途是给方法改动一把固定的尺子：改 spread-v1 之前和之后跑同一个命令，
比较平均绝对误差（MAE）、偏置和对盘口的分歧命中率。样本少时结论只能当参考，
所以结果里始终带场次数，不给出"准确率"这类会被误读的单一数字。
"""

import json
from datetime import date, datetime, timedelta, timezone
from statistics import mean
from pathlib import Path

from app.services.odds.season import MIN_TEAM_GAMES, load_season

from .method import VERSION, estimate

# 朴素基线：不看任何数据，假设主队恒定赢这么多。方法打不过它就没有信息量。
NAIVE_HOME_MARGIN = 2.5
DEFAULT_THRESHOLDS = (2.0, 3.0, 4.0)
EASTERN = timezone(timedelta(hours=-5), "EST")


def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)


def _eastern_day(stamp: str) -> date:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(EASTERN).date()


def finals(games: list[dict]) -> list[dict]:
    """只回测有比分的已结束比赛；未完赛的行不能当答案。"""
    return [g for g in games if isinstance(g.get("home_score"), int) and isinstance(g.get("away_score"), int)]


def _score_errors(rows: list[dict]) -> dict:
    if not rows:
        return {"games": 0, "mae": None, "bias": None, "rmse": None}
    errors = [r["model_home_margin"] - r["actual_home_margin"] for r in rows]
    return {
        "games": len(rows),
        "mae": _round(mean(abs(e) for e in errors)),
        "bias": _round(mean(errors)),
        "rmse": _round((mean(e * e for e in errors)) ** 0.5),
    }


def evaluate(games: list[dict], quotes: list[dict] | None = None, thresholds=DEFAULT_THRESHOLDS) -> dict:
    """对每场已结束比赛做 as-of 估计，再和比分（以及可选的盘口）对账。"""
    rows: list[dict] = []
    skipped: dict[str, int] = {}
    for game in finals(games):
        result, reason = estimate(games, game["date"], game["home"], game["away"])
        if result is None:
            skipped[reason or "unknown"] = skipped.get(reason or "unknown", 0) + 1
            continue
        rows.append({
            "date": game["date"],
            "home": game["home"],
            "away": game["away"],
            "model_home_margin": result["home_margin"],
            "actual_home_margin": game["home_score"] - game["away_score"],
        })

    model = _score_errors(rows)
    naive_mae = _round(mean(abs(NAIVE_HOME_MARGIN - r["actual_home_margin"]) for r in rows)) if rows else None
    report = {
        "method": VERSION,
        "settled_games": len(finals(games)),
        "model": model,
        "naive": {"home_margin": NAIVE_HOME_MARGIN, "mae": naive_mae},
        "skipped": skipped,
        "market": None,
    }
    if not quotes:
        return report

    matched = []
    for quote in quotes:
        for row in rows:
            same_day = abs((date.fromisoformat(row["date"]) - quote["day"]).days) <= 1
            if same_day and row["home"] == quote["home"] and row["away"] == quote["away"]:
                matched.append({**row, "market_home_margin": quote["market_home_margin"]})
                break

    if not matched:
        report["market"] = {"games": 0}
        return report

    market_errors = [m["market_home_margin"] - m["actual_home_margin"] for m in matched]
    model_errors = [m["model_home_margin"] - m["actual_home_margin"] for m in matched]
    market = {
        "games": len(matched),
        "market_mae": _round(mean(abs(e) for e in market_errors)),
        "model_mae": _round(mean(abs(e) for e in model_errors)),
        "mean_edge": _round(mean(m["model_home_margin"] - m["market_home_margin"] for m in matched)),
        "thresholds": [],
    }
    for threshold in thresholds:
        bets = [m for m in matched if abs(m["model_home_margin"] - m["market_home_margin"]) >= threshold]
        wins = sum(
            1 for m in bets
            if (m["model_home_margin"] - m["market_home_margin"] > 0)
            == (m["actual_home_margin"] - m["market_home_margin"] > 0)
        )
        market["thresholds"].append({
            "edge_points": threshold,
            "bets": len(bets),
            "wins": wins,
            "hit_rate": _round(wins / len(bets), 3) if bets else None,
        })
    report["market"] = market
    return report


def snapshot_quotes(paths: list[Path]) -> list[dict]:
    """把保存的让分快照折成每场一条主队盘口；同一场只留最早的一份。"""
    quotes: dict[str, dict] = {}
    for path in paths:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        per_event: dict[str, dict] = {}
        for row in data.get("rows", []):
            if row.get("market") != "spreads" or not isinstance(row.get("point"), (int, float)):
                continue
            event_id = row.get("event_id")
            if not event_id:
                continue
            entry = per_event.setdefault(event_id, {
                "home": row.get("home_team"), "away": row.get("away_team"),
                "commence_time": row.get("commence_time"), "points": [],
            })
            if row.get("selection") == row.get("home_team"):
                entry["points"].append(row["point"])
        for event_id, entry in per_event.items():
            if not entry["points"] or event_id in quotes:
                continue
            points = sorted(entry["points"])
            median = points[len(points) // 2] if len(points) % 2 else (points[0] + points[-1]) / 2
            quotes[event_id] = {
                "home": entry["home"], "away": entry["away"],
                "day": _eastern_day(entry["commence_time"]),
                "market_home_margin": -median,  # 主队让分取反 = 市场预计主队净胜分
            }
    return list(quotes.values())


def season_games_from(path: Path) -> list[dict]:
    """允许直接给 season.json、快照目录或数据根目录。"""
    resolved = Path(path)
    if resolved.is_dir():
        candidates = sorted(resolved.glob("*/season.json")) or ([resolved / "season.json"] if (resolved / "season.json").exists() else [])
        if not candidates:
            raise ValueError(f"no season.json under {resolved}")
        resolved = candidates[-1]
    if not resolved.exists():
        raise ValueError(f"season file not found: {resolved}")
    data = json.loads(resolved.read_text(encoding="utf-8"))
    games = data.get("games")
    if not isinstance(games, list):
        raise ValueError(f"season file has no games list: {resolved}")
    return games


def render(report: dict) -> str:
    lines = [f"方法 {report['method']}｜已结束比赛 {report['settled_games']} 场"]
    model = report["model"]
    if not model["games"]:
        lines.append("没有可回测场次（样本不足）。")
        return "\n".join(lines)
    naive = report["naive"]
    lines.append(f"可回测 {model['games']} 场；跳过 {report['skipped'] or 0} 场")
    lines.append(f"模型 MAE {model['mae']} 分，偏置 {model['bias']:+.2f}，RMSE {model['rmse']}")
    if naive["mae"] is not None:
        gap = round(naive["mae"] - model["mae"], 2)
        verdict = "有信息量" if gap >= 1.0 else "几乎没有信息量"
        lines.append(f"朴素基线 MAE {naive['mae']} 分（主队恒定赢 {naive['home_margin']} 分）；模型仅好 {gap} 分 → {verdict}")
    market = report.get("market")
    if market and market.get("games"):
        lines.append(
            f"对有盘口的 {market['games']} 场：市场 MAE {market['market_mae']} 分，"
            f"模型 MAE {market['model_mae']} 分，平均分歧 {market['mean_edge']:+.2f} 分"
        )
        for item in market["thresholds"]:
            if item["bets"]:
                lines.append(
                    f"  分歧 ≥{item['edge_points']} 分下注 {item['bets']} 场，命中 {item['wins']} 场"
                    f"（{item['hit_rate'] * 100:.0f}%）"
                )
            else:
                lines.append(f"  分歧 ≥{item['edge_points']} 分下注 0 场")
        lines.append("注意：样本少于 100 场时命中率波动很大，只能当方向参考。")
    elif market is not None:
        lines.append("给的盘口快照没有能对上已结束比赛的场次。")
    return "\n".join(lines)


def default_quotes() -> list[dict]:
    from app.integrations.odds import PROJECT_ROOT

    return snapshot_quotes(sorted((PROJECT_ROOT / "data" / "odds").glob("*/snapshot.json")))


def default_season() -> dict | None:
    return load_season()
