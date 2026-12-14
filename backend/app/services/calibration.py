"""按把握档位的命中率：把聊天归档里的分析卡和赛季最终比分配起来，看「高把握」是不是真的更准。

只读，不改账本、不改提示词。数据不够或档位看不出区分度时只给 warnings，由人决定要不要改档位定义。

口径：
- 样本来自 `data/traces/*.json` 里的 `analysis_cards`。旧卡分高/中/低三档；V2 倾向和观望单列，观望不计胜负走。
- 比分来自 `data/season/*/season.json` 最新一份的完赛比赛；同一 (event_id, 市场) 只算最新的赛前完整回答，来源时间也必须早于开赛。
- 让分的 `point` 是球队视角的让分点（热门为负、受让为正，与 `match_analysis.lean` 一致），所以这一边赢盘的条件是
  `自己得分 - 对方得分 + point > 0`；差值正好是 0 记走盘。
- 总分按 `Over`/`Under` 与卡片的总分线判定（Over 看 `实际总分 - point`，Under 反过来）。
- 误差（MAE）旧卡用预计区间中点，V2 用 estimate（含观望）；paired_mae 只对比同时有估计与共识的场次。
"""

import json
import logging
from datetime import datetime
from math import isfinite
from pathlib import Path
from statistics import mean

from app.core import applog
from app.services.odds.season import SEASON_ROOT, load_season
from app.services.spread_pilot.snapshots import eastern_day, timestamp

logger = logging.getLogger(__name__)

CONFIDENCE_ORDER = ("高", "中", "低")
V2 = "match_analysis_v2"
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
        if game.get("status") and not str(game["status"]).lower().startswith("final"):
            continue
        if type(home_score) is not int or type(away_score) is not int or home_score + away_score <= 0:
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


def _number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value):
        return float(value)
    return None


def _row(card: dict, market: str, lean: dict, final: tuple[int, int], answered: datetime, event: str) -> dict | None:
    v2 = card.get("version") == V2
    spread = market == "spread"
    actual = final[0] - final[1] if spread else sum(final)
    confidence, side = lean.get("confidence"), lean.get("side")
    if v2 and lean.get("status") == "pass":
        if side != "Pass" or confidence != "未评级":
            return None
        result = "pass"
    else:
        if v2 and (lean.get("status") != "lean" or confidence != "低"):
            return None
        point = _number(lean.get("point"))
        sides = (card["home"], card["away"]) if spread else TOTAL_SIDES
        if confidence not in CONFIDENCE_ORDER or point is None or side not in sides:
            return None
        if spread:
            margin = (actual if side == card["home"] else -actual) + point
        else:
            margin = actual - point if side == "Over" else point - actual
        result = _verdict(round(margin, 6))

    estimate = _number(lean.get("estimate")) if v2 else _midpoint(lean.get("expected"))
    consensus = _number(card.get("consensus_home_point" if spread else "consensus_total"))
    if spread and consensus is not None:
        consensus = -consensus  # 主队让分点转成主队净胜分，不随选边翻转。
    return {
        "event_id": card.get("event_id") or event, "market": market, "confidence": confidence,
        "result": result, "answered_at": answered, "v2": v2,
        "error": abs(estimate - actual) if estimate is not None else None,
        "consensus_error": abs(consensus - actual) if consensus is not None else None,
    }


def _answered_at(record: dict) -> datetime | None:
    """旧归档允许只记开始时间；显式失败、损坏或倒序的时间不能靠文件时间补齐。"""
    if record.get("outcome", "ok") not in ("done", "ok") or record.get("reply_complete", True) is not True:
        return None
    try:
        started = timestamp(record.get("started_at"))
        ended = timestamp(record["ended_at"]) if "ended_at" in record else started
    except (ValueError, OverflowError):
        return None
    return ended if started <= ended else None


def _sources_before(sources: object, start: datetime, answered: datetime | None = None) -> bool:
    """卡片的来源是时间串；归档的盘口来源还包含快照元数据。空值表示该项资料缺失。"""
    if sources is None:
        return True
    if not isinstance(sources, dict):
        return False
    for key, value in sources.items():
        if key in ("history_files", "carried"):
            continue
        stamps = (value.get("fetched_at"), value.get("capture_completed_at")) if isinstance(value, dict) else (value,)
        for at in stamps:
            if at is not None:
                when = timestamp(at)
                if when >= start or (answered is not None and when > answered):
                    return False
    return True


def _card_rows(card: object, answered: datetime, scores: dict[tuple[str, str, str], tuple[int, int]],
               event: str, sources: object) -> list[dict]:
    if not isinstance(card, dict):
        return []
    home, away = card.get("home"), card.get("away")
    if not isinstance(home, str) or not isinstance(away, str):
        return []
    try:
        start = timestamp(card.get("commence_time"))
        cutoff = answered if card.get('version') == V2 else None
        if answered >= start or not _sources_before(sources, start, cutoff) or not _sources_before(card.get("sources"), start, cutoff):
            return []
        factors = card.get("factors", [])
        if not isinstance(factors, list) or any(
            not _sources_before({'factor': f.get('fetched_at')}, start, cutoff) for f in factors if isinstance(f, dict)
        ):
            return []
        day = eastern_day(start)
    except (ValueError, OverflowError):
        return []
    final = scores.get((day.isoformat(), home, away))
    if final is None:
        return []
    rows = []
    for market in MARKETS:
        lean = card.get(market)
        if not isinstance(lean, dict):
            continue
        row = _row(card, market, lean, final, answered, event)
        if row is not None:
            rows.append(row)
    return rows


def _samples(trace_dir: Path, scores: dict[tuple[str, str, str], tuple[int, int]]) -> tuple[list[dict], dict]:
    """同一 (event_id, 市场) 只留最新的一条轨迹，避免同一场被反复提问重复计入。"""
    counts = {"traces": 0, "unreadable": 0, "samples": 0}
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
        answered = _answered_at(record)
        if answered is None:
            continue
        for event, card in cards.items():
            if isinstance(card, dict) and card.get('version') == V2:
                if record.get('reply_complete') is not True or not record.get('ended_at'):
                    continue
            for row in _card_rows(card, answered, scores, event, record.get("sources")):
                key = (row["event_id"], row["market"])
                if not row["v2"]:
                    counts["samples"] += 1
                old = seen.get(key)
                # 时间精度无法区分先后时保留观望，不按文件名挑出倾向。
                if old is None or answered > old["answered_at"] or (
                    answered == old["answered_at"] and row["result"] == "pass"
                ):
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


def _v2_market(rows: list[dict]) -> dict:
    passes = sum(row["result"] == "pass" for row in rows)
    leans = len(rows) - passes
    paired = [row for row in rows if row["error"] is not None and row["consensus_error"] is not None]
    return {
        **_bucket(rows), "passes": passes, "leans": leans,
        "coverage": round(leans / len(rows), 4) if rows else None,
        "paired_mae": {
            "games": len(paired),
            "estimate": round(mean(row["error"] for row in paired), 3) if paired else None,
            "consensus": round(mean(row["consensus_error"] for row in paired), 3) if paired else None,
        },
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
    # 先跨版本按比赛、玩法去重，再分开统计；否则新的观望会被旧倾向顶替。
    latest, counts = _samples(directory, scores)
    rows = [row for row in latest if not row["v2"]]
    v2 = [row for row in latest if row["v2"]]
    settled = len(rows)
    markets = {market: _market([row for row in rows if row["market"] == market]) for market in MARKETS}
    result = {
        "cohort": "chat_traces",
        "season": season.get("season") if isinstance(season, dict) else None,
        "season_fetched_at": season.get("fetched_at") if isinstance(season, dict) else None,
        "counts": {
            **counts,
            # 旧报表只显示旧卡；被新版覆盖的旧卡同样算作去重。
            "duplicates": counts["samples"] - settled,
            "settled": settled,
            "games": len({row["event_id"] for row in rows}),
            "missing_expected": sum(1 for row in rows if row["error"] is None),
        },
        "markets": markets,
        "v2": {
            "version": V2,
            "markets": {market: _v2_market([row for row in v2 if row["market"] == market]) for market in MARKETS},
        },
        "warnings": _warnings(settled, markets),
    }
    if settled:
        logger.info("命中率校准：%s 条已结算样本。", settled)
    return result
