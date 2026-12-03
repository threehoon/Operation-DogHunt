"""全场让分试点：网页侧的候选清单与三个写入动作。

规则本身（估计、判断、锁定资格、结算）全部留在 method/prediction/ledger，
这里只负责按「最新快照 + 账本」把它们端给网页，并把机器可读的阻塞原因
翻成一句用户能看懂的中文。
"""

import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from app.integrations.odds import PROJECT_ROOT

from . import ledger
from .method import CUTOFF, LOCK_WINDOW, QUOTE_WINDOW, VERSION
from .prediction import prepare, prospective_issues
from .snapshots import Snapshot, eastern_day, find_event, list_events, load_snapshot, timestamp

LOCK_CLOSES = CUTOFF - LOCK_WINDOW  # 开赛前 45 分钟：锁定窗口关闭

BLOCKED_TEXT = {
    "outside_lock_window": "不在锁定窗口（开赛前 60–45 分钟）",
    "sources_not_reread": "分析时间被截断，需要按截止时刻重新取数",
    "odds_capture_unknown": "盘口快照缺少采集完成时间",
    "odds_capture_outside_window": "盘口快照不在开赛前 75–60 分钟的采集窗口内",
    "season_capture_missing": "赛程快照未在分析截止前完成",
    "game_not_confirmed": "赛程快照没确认这场是常规赛",
    "no_saved_odds_snapshot": "还没有保存过盘口快照，先去比赛页更新盘口",
    "no_saved_season_snapshot": "还没有保存过赛程快照，先去比赛页更新赛程",
    "event_unavailable": "这一场在盘口快照里读不出来",
    "sources_stale": "最新快照已经晚于这场开赛前 60 分钟的分析截止，先去比赛页更新盘口或赛程",
    "plan_missing": "今天还没保存清单，先点「保存今日清单」再锁定；同一天锁定后就补不回来了",
    "already_frozen": "这场已经锁定过了，原记录没有改动",
    "plan_not_available": "今天还不能保存清单：赛程快照没覆盖今天，或第一场已进锁定窗口",
    "plan_already_saved": "这个比赛日已经有清单了，原清单没有改动",
    "plan_after_freeze": "这一天已经锁定过比赛，按规则不能再补建清单；清单外的记录只作诊断",
    "no_ledger": "还没有台账，先锁定一场比赛",
    "not_frozen": "这一场还没有锁定记录，先锁定再等赛后结算",
    "score_not_ready": "赛程快照还没覆盖到这场的结果，先去比赛页更新赛程",
    "settle_refused": "这一场现在还不能结算",
}


def explain(codes: list[str]) -> str:
    """把阻塞原因拼成一句中文；未知原因原样带上，方便排查。"""
    if not codes:
        return "现在不能锁定"
    return "；".join(BLOCKED_TEXT.get(code, code) for code in codes)


def _newest(paths, loader):
    newest: Snapshot | None = None
    for path in sorted(paths):
        try:
            snapshot = loader(path)
        except (OSError, ValueError, TypeError, KeyError):
            continue
        if newest is None or snapshot.observed > newest.observed:
            newest = snapshot
    return newest


def latest_odds_snapshot(root: Path | None = None) -> Snapshot | None:
    return _newest((root or PROJECT_ROOT / "data" / "odds").glob("*/snapshot.json"), load_snapshot)


def latest_season_snapshot(root: Path | None = None) -> Snapshot | None:
    return _newest((root or PROJECT_ROOT / "data" / "season").glob("*/season.json"), load_snapshot)


def _phase(prepared: dict, now: datetime, issues: list[str]) -> str:
    if now > timestamp(prepared["lock_closes_at"]):
        return "closed"
    if not issues:
        return "ready"
    if now < timestamp(prepared["cutoff_at"]):
        return "waiting"
    return "blocked"


def _entry(event: dict, game_day: date) -> dict:
    return {
        "event_id": event["event_id"], "home": event["home"], "away": event["away"],
        "starts_at": event["starts_at"], "game_day": game_day.isoformat(),
        "phase": "blocked", "blocked": [], "blocked_text": [], "plan_saved": False,
        "cutoff_at": None, "capture_opens_at": None, "lock_closes_at": None,
        "estimate": None, "quote": None, "decision": None,
    }


def _window(starts_at: datetime) -> dict:
    """prepare 读不出来时，仍按开赛时间把三个窗口时点填上，界面才不至于空着。"""
    cutoff = starts_at - CUTOFF
    return {"cutoff_at": cutoff.isoformat(),
            "capture_opens_at": (cutoff - QUOTE_WINDOW).isoformat(),
            "lock_closes_at": (starts_at - LOCK_CLOSES).isoformat()}


def candidates(ledger_path: Path, book: str, now: datetime, *,
               odds_root: Path | None = None, season_root: Path | None = None) -> dict:
    """按最新盘口快照列出今日可锁定/已锁定/还早/已错过的比赛。"""
    odds = latest_odds_snapshot(odds_root)
    season = latest_season_snapshot(season_root)
    today = eastern_day(now)
    payload = {
        "book": book,
        "method_version": VERSION,
        "now": now.isoformat(),
        "today": today.isoformat(),
        "odds": odds.reference() if odds is not None else None,
        "season": season.reference() if season is not None else None,
        "odds_day": eastern_day(odds.observed).isoformat() if odds is not None else None,
        "season_day": eastern_day(season.observed).isoformat() if season is not None else None,
        "plan_saved": False,
        "reasons": [],
        "reasons_text": [],
        "events": [],
    }
    if odds is None:
        payload["reasons"].append("no_saved_odds_snapshot")
    if season is None:
        payload["reasons"].append("no_saved_season_snapshot")
    payload["reasons_text"] = [BLOCKED_TEXT.get(code, code) for code in payload["reasons"]]
    if odds is None:
        return payload

    frozen = ledger.frozen_event_ids(ledger_path, book, VERSION)
    plans: dict[date, dict | None] = {}

    def plan_for(day: date) -> dict | None:
        if day not in plans:
            plans[day] = ledger.saved_plan(ledger_path, day, book, VERSION)
        return plans[day]

    for event in list_events(odds):
        starts_at = timestamp(event["starts_at"])
        game_day = eastern_day(starts_at)
        if game_day < today:
            continue  # 早于今天的比赛再锁定也来不及，列出来只会挤掉今天的候选。
        entry = _entry(event, game_day)
        plan = plan_for(game_day)
        entry["plan_saved"] = plan is not None
        try:
            prepared = prepare(odds, season, event["event_id"], book, now, plan=plan)
        except ValueError:
            # 快照比这场分析截止还新（比如开赛后刷新过盘口），这场没法按规则算：
            # 窗口关了就报已过期，窗口内则要把人引到「更新快照」上。
            prepared = None
        if prepared is None:
            entry.update(_window(starts_at))
            entry["phase"] = "closed" if now > starts_at - LOCK_CLOSES else "blocked"
            if entry["phase"] == "blocked":
                entry["blocked"] = ["sources_stale"]
                entry["blocked_text"] = [BLOCKED_TEXT["sources_stale"]]
            payload["events"].append(entry)
            continue
        issues = prospective_issues(prepared, now)
        codes = [code for code, _ in issues]
        phase = _phase(prepared, now, codes)
        if event["event_id"] in frozen:
            phase, codes = "frozen", []
        elif phase == "ready" and plan is None:
            phase, codes = "blocked", ["plan_missing"]
        entry.update({
            "phase": phase,
            "blocked": codes,
            "blocked_text": [BLOCKED_TEXT.get(code, code) for code in codes],
            "cutoff_at": prepared["cutoff_at"],
            "capture_opens_at": prepared["capture_opens_at"],
            "lock_closes_at": prepared["lock_closes_at"],
            "estimate": prepared["estimate"],
            "quote": prepared["quote"],
            "decision": prepared["decision"],
        })
        payload["events"].append(entry)
    payload["plan_saved"] = plan_for(today) is not None
    return payload


def freeze(ledger_path: Path, book: str, event_id: str, now: datetime, *,
           odds_root: Path | None = None, season_root: Path | None = None) -> dict:
    odds = latest_odds_snapshot(odds_root)
    if odds is None:
        raise LookupError("no_saved_odds_snapshot")
    season = latest_season_snapshot(season_root)
    try:
        event = find_event(odds, event_id)
    except ValueError:
        raise LookupError("event_unavailable") from None
    game_day = eastern_day(timestamp(event["commence_time"]))
    plan = ledger.saved_plan(ledger_path, game_day, book, VERSION)
    try:
        prepared = prepare(odds, season, event_id, book, now, plan=plan)
    except ValueError:
        raise LookupError("sources_stale") from None
    issues = prospective_issues(prepared, now)
    if issues:
        raise LookupError(issues[0][0])
    if plan is None:
        # 没清单也能锁，但这条记录不算正式样本，且当天补不回清单：网页上先拦住。
        raise LookupError("plan_missing")
    try:
        return ledger.freeze(ledger_path, prepared, lambda: now)
    except ValueError as exc:
        if "already frozen" in str(exc):
            raise LookupError("already_frozen") from None
        raise


def settle(ledger_path: Path, book: str, event_id: str, now: datetime, *,
           season_root: Path | None = None) -> dict:
    if not ledger_path.exists():
        raise LookupError("no_ledger")
    season = latest_season_snapshot(season_root)
    if season is None:
        raise LookupError("no_saved_season_snapshot")
    try:
        return ledger.settle(ledger_path, book, VERSION, event_id, season, lambda: now)
    except ValueError as exc:
        message = str(exc)
        if "no frozen prediction" in message:
            raise LookupError("not_frozen") from None
        if "score snapshot" in message:
            raise LookupError("score_not_ready") from None
        raise LookupError("settle_refused") from None


def save_plan(ledger_path: Path, book: str, day: date, now: datetime, *,
              season_root: Path | None = None) -> dict:
    season = latest_season_snapshot(season_root)
    if season is None:
        raise LookupError("no_saved_season_snapshot")
    try:
        return ledger.plan_day(ledger_path, season, day, book, VERSION, lambda: now)
    except ValueError as exc:
        message = str(exc)
        if "cannot plan after" in message:
            raise LookupError("plan_after_freeze") from None
        if "already" in message:
            raise LookupError("plan_already_saved") from None
        raise LookupError("plan_not_available") from None
