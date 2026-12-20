"""单场聊天主判。只读原始卡，观点、存档线比较和正式倾向各自核验。"""
from __future__ import annotations

import re
from decimal import Decimal

from app.schemas.chat import ChatResponse
from app.services.chat import evidence
from app.services.odds.board import finite_number, parse_time


class AnalysisResponse(ChatResponse):
    """只用于已完成的聊天。上游模型响应与固定策略的共享输入结构保持原样。"""
    outlook: dict | None = None


LABELS = {"spread": "分差主判", "total": "总分主判"}
_ROW = re.compile(r"([+-]?\d{1,3}(?:\.\d+)?)\s*分?\s*\|\s*(?:把握)?(按数据|[高中低])\s*\|([^|]+)\|([^|]+)(?:\|([^|]+))?")
_TRANSLATE = str.maketrans("＋－−｜", "+--|")


def references(payload, key, item, market):
    """有报价用原卡，无报价也可独立估分。限制数值来源，不从盘口反推。"""
    row = payload["analysis"][key].get(market) or {}
    stale = (payload.get("team_efficiency") or {}).get("stale")
    sources = {"赛季": row.get("estimate")}
    for case in row.get("scenarios") or ():
        label = case.get("label", "")
        if label == "近况攻守交叉":
            sources["近况"] = case.get("value")
        elif stale and label.startswith(("攻防交叉 · ", "慢队节奏 · ", "快队节奏 · ")):
            continue
        elif label.startswith("攻防交叉 · "):
            sources["攻防效率"] = case.get("value")
        elif label.startswith(("慢队节奏 · ", "快队节奏 · ", "同档防守对手")):
            sources[label] = case.get("value")
    if market == "total":
        sources["近期节奏"] = item.get("fixed_efficiency", {}).get("at_recent_pace")
    if len(payload.get("events") or ()) == 1:
        comparison = payload.get("recent_comparison") or {}
        sources.setdefault("近况", (comparison.get("unpriced") or {}).get(market))
    return {k: float(v) for k, v in sources.items() if finite_number(v) is not None}


def comparison_for(payload, market, item, now):
    """核实主判使用的双边线。完整但过期的报价可供假设，绝不记为当前方向。"""
    from app.services.forecast.archive import _quote_exclusion

    status = item["comparison"]
    if status not in ("current", "saved_only"):
        return status
    if status == "current" and not item["view_allowed"]:
        return "unpriced"
    book = item["book"]
    if (payload.get("selection") or {}).get("bookmaker_key", book) != book:
        return "unpriced"
    event = payload["events"][0]
    stamp = payload.get("capture_completed_at") or payload.get("fetched_at")
    try:
        captured = parse_time(stamp)
        spread = market == "spread"
        line = -item["threshold"] if spread else item["threshold"]
        if captured > now:
            return "unpriced"
        args = (event, market, "home" if spread else "over", book, Decimal(str(line)), now, captured)
        issue = _quote_exclusion(*args)
        if issue == "stale_quote" and not _quote_exclusion(*args, allow_stale=True):
            return "saved_only"
        if issue:
            return "unpriced"
        return status
    except (ValueError, TypeError, AttributeError, OverflowError):
        return "unpriced"


def read(lines, checks, payload, now):
    """只接收唯一、格式完整且落在本场可解释参照范围内的一项综合预测。"""
    result, seen = {}, set()
    for market, label in LABELS.items():
        prefix = re.compile(rf"^{label}\s*[:：]\s*(.*)$")
        rows = [m[1] for line in lines if (m := prefix.fullmatch(line))]
        if not rows:
            continue
        seen.add(market)
        item = checks[market]
        refs = item.get("references", {})
        if len(rows) != 1 or not refs or item["comparison"] == "archive":
            continue
        match = _ROW.fullmatch(rows[0].translate(_TRANSLATE))
        if not match:
            continue
        number, confidence, basis, reversal, reason = (s.strip() for s in match.groups(""))
        estimate = float(number)
        if not basis or not reversal or not min(refs.values()) <= estimate <= max(refs.values()):
            continue
        support = evidence.support(payload, payload["events"][0]["id"], market, refs, estimate)
        # 只在有分档依据时限制上调。旧四列格式无新版样本时继续按当时的口径展示。
        graded = (payload.get("recent_comparison") or {}).get("method") == "rolling-fit-v2"
        if confidence == "按数据" or graded or reason:
            level = support["level"]
            if confidence == "按数据":
                if level != item["support"]["level"]:
                    reason = support["reason"]
                confidence = level
            elif not reason or "低中高".index(confidence) > "低中高".index(level):
                confidence, reason = level, support["reason"]
        comparison = comparison_for(payload, market, item, now)
        threshold = item.get("threshold") if comparison != "unpriced" else None
        side, line = None, None
        if threshold is not None and estimate != threshold:
            sides = ("home", "away") if market == "spread" else ("over", "under")
            side = sides[0] if estimate > threshold else sides[1]
            line = -threshold if side == "home" else threshold
        result[market] = dict(estimate=estimate, confidence=confidence, basis=basis, reversal=reversal,
                              comparison=comparison, side=side, line=line, book=item.get("book"))
        if support:
            result[market]["support"] = support
        if reason:
            result[market]["confidence_reason"] = reason
        elif support and confidence == support["level"]:
            result[market]["confidence_reason"] = support["reason"]
    return result, seen


def decision_error(item, projection, pick):
    """允许与程序不同，只有明确倾向且与综合预测吻合才作为正式记录。"""
    if item["comparison"] != "current":
        return item["hold"]
    if projection and projection["comparison"] != "current":
        return "没有核实同平台的有效双边报价"
    if not projection or not projection["side"]:
        return "缺少唯一可核对的综合估分，或估分刚好压线"
    if (pick.get("decision") != "lean" or pick.get("side") != projection["side"]
            or pick.get("line") != projection["line"]):
        return "方向、级别或报价与综合预测不一致"
    return None
