"""重算聊天近况，复核聊天方向。估分、情景、原卡与正式策略仍由 match_analysis 负责。"""
from __future__ import annotations

import re
from datetime import date, datetime
from itertools import groupby
from statistics import fmean, median

from app.schemas.chat import ChatResponse
from app.services.chat import evidence, outlook, player_form
from app.services.chat.pace import recent_windows
from app.services.forecast.conversation import public_decisions
from app.services.match_analysis import _fresh_quote
from app.services.match_analysis.forecast import Fit, MIN_GAMES
from app.services.odds.board import finite_number, parse_time
from app.services.odds.schedule import us_date
from app.services.odds.season import season_start_year

MARKETS = {"spread": "让分", "total": "大小分"}
_RECORD = re.compile(r"^(?:最终)?(?:结论[：:]\s*)?(让分|大小分|总分)\s*[：:]\s*(.*)$")
_PICK = re.compile(r"^(?:明确推荐|推荐|倾向|观望\s*[，,、]\s*倾向)")


def _record_line(line):
    return re.sub(r'^[-*•]\s+', '', line.replace('**', '').strip())


class RecordBuffer:
    """正常正文继续逐字显示。行首可能是记录时留到整条回复复核，兼容分段到达的前缀。"""

    def __init__(self):
        self.sent = 0
        self.pending = ""
        self._at_start = True
        self._holding = False

    def feed(self, text: str) -> str:
        if self._holding:
            return ""
        ready = []
        for line in (self.pending + text).splitlines(keepends=True):
            self.pending = ""
            if self._at_start:
                token = _record_line(line).strip("*-•").strip()
                if _RECORD.match(token) or token.startswith(tuple(outlook.LABELS.values())) or token.startswith(("结论：", "结论:", "最终结论：", "最终结论:")):
                    self.pending = line
                    self._holding = True
                    break
                if not line.endswith(("\n", "\r")) and any(
                    prefix.startswith(token) or token.startswith(prefix + " ")
                    for prefix in (*outlook.LABELS.values(), "最终让分", "最终大小分", "最终总分", "让分", "大小分", "总分", "结论", "最终结论")
                ):
                    self.pending = line
                    break
            ready.append(line)
            self._at_start = line.endswith(("\n", "\r"))
        visible = "".join(ready)
        self.sent += len(visible)
        return visible


def _check(card: dict, market: str, now: datetime, stale: bool) -> dict:
    """同一玩法只比较同一门槛。保留最不利的一项，不按同源情景投票。"""
    row = card.get(market) or {}
    sources = card.get("sources") or {}
    result = {"view_allowed": False, "comparison": "unpriced",
              "method": "PRE-02" if market == "spread" else "PRE-01"}
    tip = parse_time(card["commence_time"])
    if now >= tip:
        return dict(result, comparison="archive", hold="比赛已经开打，原报价只作赛前记录")
    point = finite_number(row.get("point"))
    estimate = finite_number(row.get("estimate"))
    if point is None or not row.get("book"):
        return dict(result, hold="没有同一平台的配对报价")
    away = row.get("status") == "lean" and row.get("side") == card["away"]
    threshold = -point if market == "spread" and not away else point
    result.update(threshold=threshold, book=row["book"])
    if estimate is not None:
        result["gap"] = round(estimate - threshold, 3)
    if stale or not _fresh_quote(sources.get(market + "_quote"), sources.get("odds"), now, tip):
        # 保留历史门槛供分析，拦截使用旧报价的正式方向。
        return dict(result, comparison="saved_only", hold="报价已过期或时间无法核实")
    result["comparison"] = "current"
    if estimate is None:
        return dict(result, hold="还没有足够的赛前比分来估算")
    result["view_allowed"] = True
    if estimate == threshold:
        return dict(result, hold="估算值刚好压线")
    cases = row.get("scenarios") or []
    if not cases or any(finite_number(c.get("value")) is None for c in cases):
        return dict(result, hold="还没法核对相反的比赛走势")
    worst = (min if estimate > threshold else max)(cases, key=lambda c: c["value"])
    result["stress"] = {"label": worst["label"], "value": worst["value"]}
    if (estimate - threshold) * (worst["value"] - threshold) <= 0:
        return dict(result, hold=f"换用“{worst['label']}”的假设，估算从 {estimate:g} 变成 "
                    f"{worst['value']:g}，碰到或越过了 {threshold:g} 这条线")
    sides = ("home", "away") if market == "spread" else ("over", "under")
    return dict(result, candidate=sides[0] if estimate > threshold else sides[1], conditional=row["status"] == "pass")


def _pace_test(payload: dict, key: str, total: dict) -> None:
    """沿用卡片的攻防交叉效率。只改变回合数，避免把得分下降重复扣两次。"""
    section = payload.get("team_efficiency") or {}
    if section.get("stale") or "threshold" not in total:
        return
    event = (section.get("events") or {}).get(key) or {}
    paces = [finite_number((event.get(side) or {}).get("pace")) for side in ("home", "away")]
    cases = payload["analysis"][key]["total"].get("scenarios") or []
    value = next((finite_number(c.get("value")) for c in cases
                  if str(c.get("label")).startswith("攻防交叉 · ")), None)
    if not value or value <= 0 or any(p is None or p <= 0 for p in paces):
        return
    rate = value / fmean(paces)
    test = dict(cross_total=value, break_even_pace=round(total["threshold"]/rate, 1))
    comparison = payload.get("recent_comparison") or {}
    windows = [(comparison.get(side) or {}).get("pace_window") for side in ("home", "away")]
    if all(w and not w["overtime_games"] for w in windows):
        recent = fmean(w["possessions"]/w["games"] for w in windows)
        test.update(recent_mean_pace=round(recent, 1), at_recent_pace=round(rate*recent, 1))
    total["fixed_efficiency"] = test


def review(payload: dict, now: datetime) -> dict:
    """每轮重算，避免把追问的时点写入原始快照。"""
    result = {
        key: {"date_et": us_date(card["commence_time"]).isoformat(),
              "checks": card.get("checks", []),
              **{m: _check(card, m, now, bool(payload.get("stale"))) for m in MARKETS}}
        for key, card in (payload.get("analysis") or {}).items()
        if card.get("version") == "match_analysis_v2"
    }
    if len(payload.get("events") or []) == 1:
        for key, item in result.items():
            _pace_test(payload, key, item["total"])
            for market in MARKETS:
                check = item[market]
                check["references"] = outlook.references(payload, key, check, market)
                if check["comparison"] != "archive" and check["references"]:
                    check["support"] = evidence.support(payload, key, market, check["references"])
    return result


def _views(payload, lines, checks, key):
    """只收明确的正文观点，校验同平台同线，绝不传给正式战绩解析。"""
    views, seen, expired = {}, set(), []
    for market, label in MARKETS.items():
        prefix = re.compile(rf"^我的{label}判断\s*[:：]\s*(.*)$")
        rows = [match[1] for line in lines if (match := prefix.fullmatch(_record_line(line).rstrip("。")))]
        if rows:
            seen.add(market)
        item = checks[market]
        if item["comparison"] in ("saved_only", "archive") and any(
                not row.startswith("暂不判断") for row in rows):
            expired.append(market)
        if len(rows) != 1 or not item["view_allowed"]:
            continue
        detail = rows[0].strip()
        card = payload["analysis"][key][market]
        if detail == "暂不判断":
            views[market] = {"side": None}
            continue
        picks = public_decisions(payload, f"最终{label}：倾向{detail}")
        if not picks:
            continue
        pick = picks[0]
        book = (payload.get("selection") or {}).get("bookmaker_key") or pick.get("book")
        line = -item["threshold"] if pick["side"] == "home" else item["threshold"]
        if pick["line"] == line and book == card.get("book"):
            views[market] = dict(side=pick["side"], line=line, book=book)
    return views, seen, expired


def finalize(reply: ChatResponse, payload: dict, summary: dict, now: datetime) -> ChatResponse:
    """只核对单场文末记录。失效时明确撤回并解释，不把正文猜成预测或替用户换边。"""
    events = payload.get("events") or []
    if len(events) != 1 or not reply.reply.strip() or "```" in reply.reply:
        return reply
    key = events[0]["id"]
    checks = review(payload, now).get(key)
    if not checks:
        return reply
    lines = reply.reply.splitlines(keepends=True)
    views, seen, expired = _views(payload, lines, checks, key)
    projections, declared = outlook.read([_record_line(line) for line in lines], checks, payload, now)
    invalid = declared.difference(projections)
    if invalid:
        for i, raw in enumerate(lines):
            if any(re.match(rf"^{outlook.LABELS[m]}\s*[:：]", _record_line(raw)) for m in invalid):
                lines[i] = ""
    for market in declared:
        if (projections.get(market) or {}).get("comparison") != "current":
            views.pop(market, None)
    if projections:
        summary["outlook"] = dict(event_id=key, **projections)
        summary["player_coverage"] = None
        if panel := evidence.panel(payload, key, now):
            summary["outlook"]["evidence"] = panel
            summary["player_coverage"] = player_form.coverage(payload["recent_comparison"])
        for i, raw in enumerate(lines):
            for market, projection in projections.items():
                if re.match(rf"^{outlook.LABELS[market]}\s*[:：]", _record_line(raw)):
                    lines[i] = re.sub(r"^([^|｜]*[|｜]\s*(?:把握)?)(?:按数据|[高中低])(?=\s*[|｜])",
                                      rf"\g<1>{projection['confidence']}", raw, count=1)
        reply = outlook.AnalysisResponse(**reply.model_dump(exclude={"outlook"}), outlook=summary["outlook"])
        for market, projection in projections.items():
            if projection["comparison"] == "current" and market not in seen and projection["side"]:
                views[market] = {k: projection[k] for k in ("side", "line", "book")}
    for market in seen.intersection(projections):
        if views.get(market, {}).get("side") != projections[market]["side"]:
            views.pop(market, None)
    if views:
        summary["analysis_views"] = views
    start = len(lines)
    changes = {}
    records = []
    while start:
        line = _record_line(lines[start - 1])
        if not line:
            start -= 1
            continue
        match = _RECORD.fullmatch(line)
        if not match:
            break
        detail = match[2].strip().rstrip("。")
        if not _PICK.match(detail) and detail not in ("观望", "不推荐", "资料不足", "无倾向"):
            if not line.startswith("最终"):
                break  # 普通段落标题。
            detail = "观望"
            line = f"最终{match[1]}：观望"
        market = "spread" if match[1] == "让分" else "total"
        # 页面和归档共用同一条纯文本记录。保留原换行，避免误改正文的强调格式。
        raw = lines[start - 1]
        lines[start - 1] = line.rstrip("。") + raw[len(raw.rstrip("\r\n")):]
        records.append((start - 1, market, detail))
        start -= 1
    published = {p["market"]: p for p in public_decisions(payload, "".join(lines))} if declared else {}
    for index, market, detail in records:
        if not _PICK.match(detail):
            continue
        item = checks[market]
        if market in declared:
            projection = projections.get(market)
            reason = outlook.decision_error(item, projection, published.get(market, {}))
            if not reason and market in seen and views.get(market, {}).get("side") != projection["side"]:
                reason = "正文方向与综合预测不一致"
        else:
            reason = item.get("hold")
        if market not in declared and not reason:
            # 未显式选场时沿用这项原卡所用的平台，不跨平台拼报价。
            row = payload["analysis"][key][market]
            selection = payload.get("selection") or {"bookmaker_key": row["book"]}
            picks = public_decisions({**payload, "selection": selection}, lines[index])
            pick = picks[0] if picks else {}
            expected_line = -item["threshold"] if market == "spread" and item["candidate"] == "home" else item["threshold"]
            if (selection.get("bookmaker_key") != row["book"]
                    or pick.get("side") != item["candidate"] or pick.get("line") != expected_line
                    or pick.get("decision") != "lean"):
                reason = "给出的方向、级别或报价与本场依据对不上"
            elif item["conditional"] and not detail.startswith("观望"):
                reason = "这项判断还有前提，不能直接选边"
        if market not in declared and not reason and market in seen and views.get(market, {}).get("side") != item["candidate"]:
            reason = "本场分析与程序方向不一致"
        if sum(m == market for _, m, _ in records) > 1:
            reason = "同一玩法给出了多条结论"
        if reason:
            changes[market] = reason
    boxes = (payload.get("injuries") or {}).get("previous_boxes", [])
    single = any(box.get("status") == "matched" and box.get("single_source") and box.get("players") for box in boxes)
    note = ""
    if invalid and not changes:
        if any(checks[m]["comparison"] == "archive" for m in invalid):
            note = "比赛已开打，仅作赛前回顾。"
        else:
            note = "、".join(MARKETS[m] for m in MARKETS if m in invalid) + "估分未能核对，未计入预测。"
    if single and "仅单源" not in reply.reply and re.search(r"分钟|上一场|上场|上轮|末战|上役", reply.reply):
        note += "上一场的出场记录仅单源，不能据此确认本场一定出战。"
        summary["single_source_note"] = True
    # 生成过程中可能跨过报价时限，保留估分时只说明当前报价无法核实。
    saved = [m for m, row in projections.items() if row["comparison"] == "saved_only"]
    no_current_quote = "暂无可核实的当前报价"
    if saved and not expired and not changes and no_current_quote not in reply.reply:
        note += "和".join(MARKETS[m] for m in saved) + no_current_quote + "。"
    if expired:
        summary["expired_views"] = expired
        labels = "和".join(MARKETS[m] for m in expired)
        note += f"上面的{labels}判断只适用于存档线。"
        if checks[expired[0]]["comparison"] == "archive":
            note += "比赛已开打，仅作赛前回顾。"
        elif not changes and "比赛与盘口" not in reply.reply:
            note += "报价已过期或时间无法核实，当前价格请到比赛与盘口更新。"
    if not changes:
        if note:
            if records:
                lines.insert(records[-1][0], note + "\n\n")
            else:
                lines.append("\n\n" + note)
        normalized = "".join(lines)
        return reply if normalized == reply.reply else reply.model_copy(update={"reply": normalized})
    summary["withdrawn"] = changes
    # 保留所有已经流出的正文（包括原始换行），每项最多留一条结果。
    intro = "".join(lines[:records[-1][0]])
    reasons = dict.fromkeys(changes[m] for m in MARKETS if m in changes)
    notice = " ".join("和".join(MARKETS[m] for m in MARKETS if changes.get(m) == reason)
                      + f"正式记录先不选边，{reason}。" for reason in reasons)
    final = {}
    for index, market, _ in reversed(records):
        final[market] = f"最终{MARKETS[market]}：观望" if market in changes else lines[index].strip()
    return reply.model_copy(update={"reply": intro + note + notice + "\n\n" + "\n".join(final.values())})


def _summary(rows):
    if not rows:
        return {"games": 0}
    margins = [x-y for x, y, _ in rows]
    values = [(x-expected[0], y-expected[1]) for x, y, expected in rows if expected]
    result = dict(games=len(rows), scored=round(fmean(r[0] for r in rows), 1),
                  allowed=round(fmean(r[1] for r in rows), 1), margin=round(fmean(margins), 1),
                  median_margin=median(margins), adjusted_games=len(values))
    if values:
        gaps = [diff-conceded for diff, conceded in values]
        result.update(scored_vs_expected=round(fmean(x for x, _ in values), 1),
                      allowed_vs_expected=round(fmean(y for _, y in values), 1),
                      margin_vs_expected=round(fmean(gaps), 1),
                      median_vs_expected=round(median(gaps), 1),
                      above_expected=sum(g > 0 for g in gaps))
        if len(gaps) >= 5:
            result["trimmed_vs_expected"] = round(fmean(sorted(gaps)[1:-1]), 1)
    return result


def _reconcile_window(schedule, logs, day, now, tip):
    """用当时可见的赛程核对最近十场及明确的加时标记。缺失终场不能拿更早的比赛替代。"""
    if not schedule:
        return True
    try:
        fetched = parse_time(schedule['fetched_at'])
        completed = parse_time(schedule.get('capture_completed_at', schedule['fetched_at']))
        if not fetched <= completed <= now or completed >= tip:
            return True
        for row in schedule['games']:
            if row['date'] >= str(day) or not str(row.get('status', '')).lower().startswith('final'):
                continue
            for side in ('home', 'away'):
                team = row[side]
                if team not in logs:
                    continue
                recent = logs[team][-10:]
                if len(recent) == 10 and row['date'] < recent[0]['date']:
                    continue
                other = 'home' if side == 'away' else 'away'
                match = next((g for g in recent if g['date'] == row['date'] and g['opponent'] == row[other]
                              and g['home'] == (side == 'home')), None)
                if (match is None or match['scored'] != row.get(side+'_score', match['scored'])
                        or match['allowed'] != row.get(other+'_score', match['allowed'])):
                    return False
                if (not match['overtime'] and 'home_score' in row and 'away_score' in row
                        and re.fullmatch(r'Final/\d*OT', row['status'], re.I)):
                    match.update(overtime=True, overtime_source='BALLDONTLIE')
        return True
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def recent_comparison(payload: dict, season: dict | None, now: datetime, team_stats: dict | None = None,
                      *, pace_versions=None, schedule=None) -> dict | None:
    """单场逐日重算，历史偏差不回填正式估计。"""
    events = payload.get("events") or []
    if len(events) != 1 or not season or not isinstance(season.get("games"), list):
        return None
    event = events[0]
    try:
        tip = parse_time(event["commence_time"])
        fetched = parse_time(season["fetched_at"])
        captured = parse_time(season.get("capture_completed_at") or season["fetched_at"])
        as_at = us_date(season["fetched_at"])
        day = us_date(event["commence_time"])
    except (KeyError, AttributeError, TypeError, ValueError):
        return None
    year = season_start_year(day)
    if (season.get("season") != year or season.get("season_type", "regular") != "regular"
            or not (fetched <= captured <= now and captured < tip)):
        return None
    teams = (event["home_team"], event["away_team"])
    games, overtime = {}, {}
    for game in season["games"]:
        if not isinstance(game, dict) or game.get("postseason") or not re.fullmatch(
                r"Final(?:/\d*OT)?", str(game.get("status")), re.I):
            continue
        try:
            played = date.fromisoformat(game.get("date"))
        except (TypeError, ValueError):
            continue
        h, a = game.get("home"), game.get("away")
        x, y = game.get("home_score"), game.get("away_score")
        if not (date(year, 8, 1) <= played < day and played <= as_at
                and isinstance(h, str) and isinstance(a, str) and h and a and h != a
                and type(x) is int and type(y) is int and min(x, y) > 0 and x != y):
            continue
        games[played.isoformat(), h, a] = (x, y)
        overtime[played.isoformat(), h, a] = "/" in game["status"]
    model = Fit()
    rows = {team: [] for team in teams}
    finals = {team: [] for team in teams}
    split = {team: [] for team in teams}
    logs = {team: [] for team in teams}
    errors = {market: [] for market in MARKETS}
    for _, group in groupby(sorted(games), key=lambda key: key[0]):
        daily = [(*key, *games[key]) for key in group]
        for played, home, away, x, y in daily:
            evidence.measure(model, home, away, x, y, errors)
            if home not in rows and away not in rows:
                continue
            expected = model.predict(home, away)
            for index, team in enumerate((home, away)):
                if team in rows:
                    row = (x, y, expected) if not index else (y, x, expected[::-1] if expected else None)
                    rows[team].append(row)
                    finals[team].append((played, row[0], row[1], overtime[played, home, away]))
                    previous = logs[team][-1]["date"] if logs[team] else None
                    b2b = bool(previous and (date.fromisoformat(played)-date.fromisoformat(previous)).days == 1)
                    logs[team].append(dict(date=played, home=not index, opponent=home if index else away,
                                           scored=row[0], allowed=row[1], overtime=overtime[played, home, away],
                                           back_to_back=b2b))
                    if teams[index] == team:
                        split[team].append(row)
        model.update(daily)
    if not any(rows.values()) or not _reconcile_window(schedule, logs, day, now, tip):
        return None
    boxes = {}
    for team in teams:
        recent = logs[team][-10:]
        if len({g['date'] for g in recent}) < len(recent):
            return None
        boxes[team] = player_form.load_window(team, recent[::-1], now) if now < tip else {}
        for i, game in enumerate(recent, -len(recent)):
            if not game['overtime'] and player_form.overtime_confirmed(game, boxes[team].get(game['date'])):
                game['overtime'] = True
                game['overtime_source'] = 'CBS Sports'
            if game['overtime']:
                finals[team][i] = (*finals[team][i][:3], True)
    windows = recent_windows(team_stats, finals, year+1, now, tip, versions=pace_versions)
    result = dict(fetched_at=season["fetched_at"], before_et=day.isoformat(), method="rolling-fit-v2",
                  league_games=model.games, errors={k: evidence.errors_summary(v) for k, v in errors.items()})
    for side, team in zip(("home", "away"), teams):
        history = rows[team]
        paired = list(zip(history, logs[team], strict=True))
        result[side] = dict(team=team, season=_summary(history), games_log=logs[team][-10:][::-1],
                            last5=_summary(history[-5:]), previous5=_summary(history[-10:-5]),
                            last10=_summary(history[-10:]), same_venue=_summary(split[team]),
                            no_ot=_summary([r for r, g in paired[-10:] if not g["overtime"]]),
                            back_to_back=_summary([r for r, g in paired if g["back_to_back"]]),
                            head_to_head=_summary([r for r, g in paired if g["opponent"] in teams]))
        if team in windows:
            result[side]["pace_window"] = windows[team]
        if now < tip and (form := player_form.summarize(team, result[side]['games_log'], now, boxes=boxes[team])):
            result[side]['player_form'] = form
    if all(len(model.rows.get(t, ())) >= MIN_GAMES for t in teams):
        result["unpriced"] = evidence.cross(*(model.recent(t) for t in teams))
    if all(len(rows[t]) >= 10 for t in teams):
        result["split_estimates"] = {
            window: evidence.cross(*[(result[s][window]["scored"], result[s][window]["allowed"])
                                     for s in ("home", "away")])
            for window in ("last5", "previous5")
        }
    return result
