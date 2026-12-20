"""从两份赛前累计快照估算一段比赛的回合与效率。仅供聊天解释，不修正预测卡。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from math import ceil
from pathlib import Path

from app.services.odds.board import finite_number, parse_time
from app.services.odds.schedule import us_date
from app.services.odds.team_stats import MIN_TEAM_GAMES, STALE_HOURS, TEAM_STATS_ROOT, season_end_year


def _stamp(record, cutoff):
    try:
        fetched = parse_time(record["fetched_at"])
        completed = parse_time(record.get("capture_completed_at", record["fetched_at"]))
        if fetched <= completed <= cutoff:
            return fetched
    except (KeyError, ValueError, TypeError, AttributeError):
        pass
    return None


def valid_snapshot(record, events, now):
    """效率提供方的年份为赛季结束年。已开赛对阵也不接纳赛后采集的赛前事实。"""
    if not isinstance(record, dict) or record.get("season_type") != "regular" or not _stamp(record, now):
        return False
    completed = parse_time(record.get("capture_completed_at", record["fetched_at"]))
    for event in events:
        tip = parse_time(event.commence_time)
        if record.get("season") != season_end_year(tip) or completed >= tip:
            return False
    return True


def _matches(stats, games, stamp):
    """赛季累计平均分仅精确到一位。用原始终场校验场数、胜负及两端得分。"""
    if not isinstance(stats, dict) or not isinstance(games, list) or not games:
        return False
    n = len(games)
    wins = sum(x > y for _, x, y, _ in games)
    if (n < MIN_TEAM_GAMES or games[-1][0] > us_date(stamp).isoformat()
            or (stats.get("games"), stats.get("wins"), stats.get("losses")) != (n, wins, n-wins)):
        return False
    pace = finite_number(stats.get("pace"))
    if pace is None or pace <= 0:
        return False
    for i, field in enumerate(("pts", "opp_pts"), 1):
        mean = finite_number(stats.get(field))
        if mean is None or abs(mean - sum(g[i] for g in games)/n) > 0.050001:
            return False
    return True


def _window(games, new, old, fetched, previous):
    n, k = len(games), old["games"]
    sample = games[k:]
    possessions = round(new["pace"]*n - old["pace"]*k, 1)
    pace = possessions / (n-k)
    # 两端赛季均值各可能差 0.05，差分会放大误差。这里只界定取整误差。
    rounding = 0.05*(n+k)/(n-k)
    if pace <= rounding:
        return None
    scored = sum(g[1] for g in sample)/(n-k)
    allowed = sum(g[2] for g in sample)/(n-k)
    before = sum(g[1] for g in games[:k])/k
    at_old_rate = before * pace / old["pace"]
    return dict(method="cumulative-difference-v1", fetched_at=fetched, prior_fetched_at=previous,
                games=n-k, prior_games=k, from_et=sample[0][0], through_et=sample[-1][0],
                overtime_games=sum(g[3] for g in sample), possessions=possessions, pace=round(pace, 1),
                pace_rounding_bound=ceil((rounding+abs(round(pace, 1)-pace))*10)/10, prior_pace=old["pace"],
                scored=round(scored, 1), prior_scored=round(before, 1), allowed=round(allowed, 1),
                off_rating=round(100*scored/pace, 1), def_rating=round(100*allowed/pace, 1),
                prior_off_rating=round(100*before/old["pace"], 1),
                scoring_change=dict(pace=round(at_old_rate-before, 1), efficiency=round(scored-at_old_rate, 1)))


def _versions(root):
    for path in sorted((root or TEAM_STATS_ROOT).glob("*/team_stats.json"), reverse=True)[:32]:
        try:
            yield json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue


def recent_windows(current: dict | None, games: dict, year: int, now: datetime, tip: datetime,
                   root: Path | None = None, *, versions=None) -> dict:
    """按队取最接近近五场的完整 5–10 场窗口。旧文件没有完成时刻时按采集时刻核对。"""
    if (not isinstance(current, dict) or not isinstance(current.get("teams"), dict)
            or current.get("provider") != "DunkAPI" or current.get("season_type") != "regular"
            or current.get("season") != year or not current.get("method") or now >= tip):
        return {}
    stamp = _stamp(current, now)
    if not stamp or now-stamp > timedelta(hours=STALE_HOURS):
        return {}
    stats = current["teams"]
    eligible = {t: rows for t, rows in games.items() if _matches(stats.get(t), rows, current["fetched_at"])}
    if not eligible:
        return {}
    windows = {}
    for prev in _versions(root) if versions is None else versions:
        if (not isinstance(prev, dict) or not isinstance(prev.get("teams"), dict)
                or any(prev.get(f) != current[f] for f in ("provider", "season_type", "season", "method"))):
            continue
        prior = _stamp(prev, stamp)
        if not prior or prior >= stamp:
            continue
        for team, rows in eligible.items():
            old = prev["teams"].get(team)
            k = old.get("games") if isinstance(old, dict) else None
            if type(k) is not int or k < MIN_TEAM_GAMES or not 5 <= len(rows)-k <= 10:
                continue
            if (len(rows)-k >= windows.get(team, {}).get("games", 11)
                    or us_date(prev["fetched_at"]).isoformat() > rows[k][0]
                    or not _matches(old, rows[:k], prev["fetched_at"])):
                continue
            if result := _window(rows, stats[team], old, current["fetched_at"], prev["fetched_at"]):
                windows[team] = result
    return windows
