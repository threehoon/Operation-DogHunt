"""按把握档位的命中率：把聊天归档里的分析卡和赛季最终比分配起来，看「高把握」是不是真的更准。

只读，不改账本、不改提示词。数据不够或档位看不出区分度时只给 warnings，由人决定要不要改档位定义。

口径：
- 样本来自 `data/traces/*.json` 里的 `analysis_cards`，每张卡有让分与总分两个 `Lean`，各带 `confidence`（高/中/低）。
- 比分来自 `data/season/*/season.json` 最新一份里已出比分的比赛；同一 (event_id, 市场) 只算最新的一次聊天，避免同一场被问几次就算几次。
- 让分的 `point` 是球队视角的让分点（热门为负、受让为正，与 `match_analysis.lean` 一致），所以这一边赢盘的条件是
  `自己得分 - 对方得分 + point > 0`；差值正好是 0 记走盘。
- 总分按 `Over`/`Under` 与卡片的总分线判定（Over 看 `实际总分 - point`，Under 反过来）。
- 误差（MAE）用卡片预计区间的中点比实际值：让分比主队净胜分，总分比两队总分。
"""

import json
import logging
from pathlib import Path
from statistics import mean

from datetime import datetime, timezone

from app.core import applog
from app.services.odds.season import SEASON_ROOT, load_season
from app.services.spread_pilot.snapshots import eastern_day, timestamp

logger = logging.getLogger(__name__)

CONFIDENCE_ORDER = ("高", "中", "低")
MARKETS = {"spread": "让分", "total": "总分"}
# 总体少于这么多条只提醒、不给结论。
MIN_SAMPLE = 10
# 比较高低档位区分度时，每档至少这么多条。
MIN_BUCKET = 3
TOTAL_SIDES = ("Over", "Under")


def _finals(season: dict | None) -> dict[tuple[str, str, str], tuple[int, int]]:
    """(日期, 主队, 客队) → (主队得分, 客队得分)；只收已完成的比赛。"""
    scores: dict[tuple[str, str, str], tuple[int, int]] = {}
    games = season.get("games") if isinstance(season, dict) else None
    if not isinstance(games, list):
        return scores
    for game in games:
        if not isinstance(game, dict):
            continue
        day, home, away = game.get("date"), game.get("home"), game.get("away")
        home_score, away_score = game.get("home_score"), game.get("away_score")
        if not isinstance(day, str) or not isinstance(home, str) or not isinstance(away, str):
            continue
        if not isinstance(home_score, int) or not isinstance(away_score, int):
            continue
        scores[(day, home, away)] = (home_score, away_score)
    return scores


def _verdict(margin: float) -> str:
    if margin > 0:
        return "win"
    if margin < 0:
        return "loss"
    return "push"


def _midpoint(value: object) -> float | None:
    if not isinstance(value, list) or len(value) != 2:
        return None
    low, high = value
    if not isinstance(low, (int, float)) or not isinstance(high, (int, float)):
        return None
    return (float(low) + float(high)) / 2


def _spread(side: object, point: object, home: str, away: str,
            scores: tuple[int, int]) -> tuple[float, float] | None:
    """返回 (判定用的分差, 用于算误差的实际值)。"""
    if not isinstance(side, str) or not isinstance(point, (int, float)) or side not in (home, away):
        return None
    home_score, away_score = scores
    own, other = (home_score, away_score) if side == home else (away_score, home_score)
    return own - other + float(point), home_score - away_score


def _total(side: object, point: object, scores: tuple[int, int]) -> tuple[float, float] | None:
    if not isinstance(side, str) or side not in TOTAL_SIDES or not isinstance(point, (int, float)):
        return None
    actual = float(sum(scores))
    margin = actual - float(point) if side == "Over" else float(point) - actual
    return margin, actual


def _row(card: dict, market: str, confidence: str, verdict: tuple[float, float] | None,
         lean: dict, started: datetime, event: object = None) -> dict | None:
    if verdict is None:
        return None
    margin, actual = verdict
    mid = _midpoint(lean.get("expected"))
    return {
        "event_id": card.get("event_id") or event, "market": market, "confidence": confidence,
        "result": _verdict(round(margin, 6)), "error": None if mid is None else abs(mid - actual),
        "started_at": started, "book": lean.get("book"),
    }


def _started(record: dict, path: Path) -> datetime:
    """哪次聊天更新：优先记录里的开始时间，缺失或写坏了退回文件修改时间。

    退回 mtime 只适合本机正常写入的归档；整个目录被复制或恢复后 mtime 会一起变成复制时刻，
    那时「最新」可能选错，但时间字段正常的轨迹不受影响。
    """
    value = record.get("started_at")
    if isinstance(value, str) and value:
        try:
            return timestamp(value)
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)


def _card_rows(card: object, started: datetime, scores: dict[tuple[str, str, str], tuple[int, int]],
               event: object = None) -> list[dict]:
    if not isinstance(card, dict):
        return []
    home, away = card.get("home"), card.get("away")
    if not isinstance(home, str) or not isinstance(away, str):
        return []
    try:
        day = eastern_day(timestamp(card.get("commence_time")))
    except ValueError:
        return []
    final = scores.get((day.isoformat(), home, away))
    if final is None:
        return []
    rows = []
    for market in MARKETS:
        lean = card.get(market)
        if not isinstance(lean, dict):
            continue
        confidence = lean.get("confidence")
        if confidence not in CONFIDENCE_ORDER:
            continue
        if market == "spread":
            verdict = _spread(lean.get("side"), lean.get("point"), home, away, final)
        else:
            verdict = _total(lean.get("side"), lean.get("point"), final)
        row = _row(card, market, confidence, verdict, lean, started, event)
        if row is not None:
            rows.append(row)
    return rows


def _samples(trace_dir: Path, scores: dict[tuple[str, str, str], tuple[int, int]]) -> tuple[list[dict], dict]:
    """同一 (event_id, 市场) 只留最新的一条轨迹，避免同一场被反复提问重复计入。"""
    counts = {"traces": 0, "unreadable": 0, "samples": 0, "duplicates": 0}
    seen: dict[tuple[object, str], dict] = {}
    for path in sorted(Path(trace_dir).glob("*.json")):
        counts["traces"] += 1
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            counts["unreadable"] += 1
            continue
        if not isinstance(record, dict):
            continue
        cards = record.get("analysis_cards")
        if not isinstance(cards, dict):
            continue
        started = _started(record, path)
        for key, card in cards.items():
            for row in _card_rows(card, started, scores, key):
                key = (row["event_id"], row["market"])
                counts["samples"] += 1
                old = seen.get(key)
                if old is not None:
                    counts["duplicates"] += 1
                    if old["started_at"] >= row["started_at"]:
                        continue
                seen[key] = row
    return list(seen.values()), counts


def _bucket(rows: list[dict]) -> dict:
    wins = sum(row["result"] == "win" for row in rows)
    losses = sum(row["result"] == "loss" for row in rows)
    errors = [row["error"] for row in rows if row["error"] is not None]
    return {
        "samples": len(rows), "wins": wins, "losses": losses,
        "pushes": sum(row["result"] == "push" for row in rows),
        "hit_rate": round(wins / (wins + losses), 4) if wins + losses else None,
        "mae": round(mean(errors), 3) if errors else None,
    }


def _market(picks: list[dict]) -> dict:
    """一个市场的合计与三个档位；没样本的档位也照样给零值，前端不用判空。"""
    return {
        **_bucket(picks),
        "buckets": {name: _bucket([row for row in picks if row["confidence"] == name])
                    for name in CONFIDENCE_ORDER},
    }


def _warnings(settled: int, markets: dict[str, dict]) -> list[str]:
    out = []
    if settled < MIN_SAMPLE:
        out.append(f"能配到最终比分的样本只有 {settled} 条，少于 {MIN_SAMPLE} 条时先别据此改提示词。")
    for market, label in MARKETS.items():
        high, low = markets[market]["buckets"]["高"], markets[market]["buckets"]["低"]
        # 总体样本就不够时，下面那句已经说清楚了，别再逐市场重复三遍。
        if settled >= MIN_SAMPLE and high["samples"] < MIN_BUCKET:
            out.append(
                f"{label}：高把握还只有 {high['samples']} 条可结算，不到 {MIN_BUCKET} 条，先别看档位区别。"
            )
        if high["samples"] < MIN_BUCKET or low["samples"] < MIN_BUCKET:
            continue
        if high["hit_rate"] is None or low["hit_rate"] is None:
            continue
        if high["hit_rate"] <= low["hit_rate"]:
            out.append(
                f"{label}：高把握命中率 {high['hit_rate']:.0%}（{high['samples']} 条）没有超过低把握"
                f" {low['hit_rate']:.0%}（{low['samples']} 条），现有样本上看不出档位区分度。"
            )
    return out


def report(trace_dir: Path | None = None, season_root: Path | None = None) -> dict:
    """返回按市场与档位的命中率、误差和提示；没有样本时各项为空而不是报错。"""
    directory = Path(trace_dir) if trace_dir is not None else applog.trace_dir()
    root = Path(season_root) if season_root is not None else SEASON_ROOT
    season = load_season(root)
    scores = _finals(season)
    rows, counts = _samples(directory, scores)
    settled = len(rows)
    markets = {market: _market([row for row in rows if row["market"] == market]) for market in MARKETS}
    result = {
        "cohort": "chat_traces",
        "season": season.get("season") if isinstance(season, dict) else None,
        "season_fetched_at": season.get("fetched_at") if isinstance(season, dict) else None,
        "counts": {
            **counts,
            "settled": settled,
            "games": len({row["event_id"] for row in rows}),
            "missing_expected": sum(1 for row in rows if row["error"] is None),
        },
        "markets": markets,
        "warnings": _warnings(settled, markets),
    }
    if settled:
        logger.info("命中率校准：%s 条已结算样本。", settled)
    return result
