"""全场让分试点：网页侧的候选清单与三个写入动作。

规则本身（估计、判断、锁定资格、结算）全部留在 method/prediction/ledger，
这里只负责按「本地快照档案 + 账本」把它们端给网页，并把机器可读的阻塞原因
翻成一句用户能看懂的中文。
"""

import sqlite3
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path

from app.integrations.odds import PROJECT_ROOT

from . import ledger
from .method import CUTOFF, LOCK_WINDOW, QUOTE_WINDOW, VERSION
from .planning import PlanUnavailable, build_plan, effective_tipoff
from .prediction import FreezeUnavailable, prepare, prospective_issues
from .settlement import resolve
from .snapshots import Snapshot, eastern_day, final_scores, find_event, list_events, load_snapshot, same_match, season_games, timestamp

LOCK_CLOSES = CUTOFF - LOCK_WINDOW  # 开赛前 45 分钟：锁定窗口关闭

BLOCKED_TEXT = {
    "outside_lock_window": "不在锁定窗口（开赛前 60–45 分钟）",
    "sources_not_reread": "分析时间被截断，需要按截止时刻重新取数",
    "odds_capture_unknown": "盘口快照缺少采集完成时间",
    "odds_capture_outside_window": "盘口快照不在开赛前 75–60 分钟的采集窗口内",
    "season_capture_missing": "赛程快照未在分析截止前完成",
    "game_not_confirmed": "赛程快照没确认这场是常规赛",
    "no_saved_odds_snapshot": "还没有保存过盘口快照，先去比赛页更新盘口",
    "no_saved_season_snapshot": "还没有保存过赛程快照。可到比赛页更新盘口，等后台赛程保存后再刷新。",
    "event_unavailable": "这一场在盘口快照里读不出来",
    "sources_stale": "没有可用于这场的赛前快照。截止后再更新盘口也不能补采；请核对已保存的快照。",
    "candidate_sources_changed": "候选所用的快照已变化，未锁定。请刷新候选，核对盘口后再锁定。",
    "plan_missing": "今天还没保存清单，先点「保存今日清单」再锁定；同一天锁定后就补不回来了",
    "already_frozen": "这场已经锁定过了，原记录没有改动",
    "plan_not_available": "今天还不能保存清单：赛程不完整或无法确认比赛日期、开赛时间。",
    "plan_schedule_missing": "赛程快照尚未覆盖今天（美东）或缺少有效采集时间。可到比赛页更新盘口，等后台赛程保存后再刷新候选。",
    "plan_window_closed": "已有比赛进入锁定窗口，今天不能再补建清单。",
    "plan_already_saved": "这个比赛日已经有清单了，原清单没有改动",
    "plan_after_freeze": "这一天已经锁定过比赛，按规则不能再补建清单；清单外的记录只作诊断",
    "no_ledger": "还没有台账，先锁定一场比赛",
    "not_frozen": "这一场还没有锁定记录，先锁定再等赛后结算",
    "score_not_ready": "本地还没有这场可用于结算的赛后比分快照。到比赛页更新盘口会在后台取比分，更新后再刷新台账。",
    "settle_refused": "这一场现在还不能结算",
}


def explain(codes: list[str]) -> str:
    """把阻塞原因拼成一句中文；未知原因原样带上，方便排查。"""
    if not codes:
        return "现在不能锁定"
    return "；".join(BLOCKED_TEXT.get(code, code) for code in codes)


def _snapshots(root: Path, filename: str) -> list[Snapshot]:
    snapshots = []
    for path in sorted(root.glob(f"*/{filename}")):
        try:
            snapshots.append(load_snapshot(path))
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return sorted(snapshots, key=lambda snapshot: snapshot.observed, reverse=True)


def _odds_snapshots(root: Path | None) -> list[Snapshot]:
    return _snapshots(root or PROJECT_ROOT / "data" / "odds", "snapshot.json")


def _season_snapshots(root: Path | None) -> list[Snapshot]:
    return _snapshots(root or PROJECT_ROOT / "data" / "season", "season.json")


def latest_season_snapshot(root: Path | None = None) -> Snapshot | None:
    return next(iter(_season_snapshots(root)), None)


def _identity(event: dict) -> tuple[str, str, datetime]:
    return event["home_team"], event["away_team"], timestamp(event.get("commence_time"))


def _pregame_season(seasons: list[Snapshot], day: date, home: str, away: str,
                    as_of: datetime, planned: dict | None) -> Snapshot | None:
    day_text = day.isoformat()
    pinned_id = planned["score_game_id"] if planned is not None else None
    for season in seasons:
        if season.observed > as_of or season.completed_at is None:
            continue
        try:
            games = season_games(season, day)
        except ValueError:
            continue  # Not a usable regular-season snapshot for this day.
        match = same_match(games, day_text, home, away)
        if pinned_id is not None:
            pinned = next((game for game in games if game["id"] == pinned_id), None)
            if (pinned is not None and pinned is not match) or (match is not None and match["id"] != pinned_id):
                raise ValueError("pregame score snapshot conflicts with the scheduled game identity")
        if match is None:
            continue  # Incomplete source; an earlier snapshot may confirm the game.
        if final_scores(match) is not None:
            raise ValueError("pregame score snapshot already marks the scheduled game final")
        return season
    return None


def _prepare_candidate(odds: list[Snapshot], seasons: list[Snapshot], event_id: str,
                       book: str, now: datetime, plan: dict | None) -> dict:
    # The latest listing must still identify the same contest. A later scheduled
    # tipoff on that listing must not invalidate an earlier legal capture.
    home, away, latest_start = _identity(find_event(odds[0], event_id))
    day = eastern_day(latest_start)
    planned = next((game for game in (plan["games"] if plan else [])
                    if (game["home"], game["away"]) == (home, away)), None)
    latest_cutoff = effective_tipoff(planned, latest_start) - CUTOFF
    for snapshot in odds:
        if snapshot.completed_at is None or snapshot.observed > min(latest_cutoff, now):
            continue
        try:
            old_home, old_away, old_start = _identity(find_event(snapshot, event_id))
        except ValueError:
            continue
        if (old_home, old_away, eastern_day(old_start)) != (home, away, day):
            continue
        cutoff = effective_tipoff(planned, old_start) - CUTOFF
        if cutoff > latest_cutoff or not cutoff - QUOTE_WINDOW <= snapshot.observed <= cutoff:
            continue
        season = _pregame_season(seasons, day, home, away, min(cutoff, now), planned)
        if season is not None:
            return prepare(snapshot, season, event_id, book, now, plan=plan)

    # Keep the timing/source diagnostics, but never let the fallback bypass a
    # pinned ID or its earlier cutoff just because a snapshot lacks that game.
    season = _pregame_season(seasons, day, home, away, min(latest_cutoff, now), planned)
    prepared = prepare(odds[0], season, event_id, book, now, plan=plan)
    if timestamp(prepared["cutoff_at"]) != latest_cutoff:
        raise ValueError("unable to confirm the cutoff from the saved day plan")
    return prepared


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
    odds_archive = _odds_snapshots(odds_root)
    season_archive = _season_snapshots(season_root)
    odds = next(iter(odds_archive), None)
    season = next(iter(season_archive), None)
    today = eastern_day(now)
    today_plan = ledger.saved_plan(ledger_path, today, book, VERSION)
    plan_blocked = None
    if today_plan is None:
        if season is None:
            plan_blocked = "no_saved_season_snapshot"
        else:
            try:
                build_plan(season, today, book, VERSION, now)
            except PlanUnavailable as exc:
                plan_blocked = exc.reason
            except ValueError:
                plan_blocked = "plan_not_available"
    through = season.data.get("through") if season is not None else None
    payload = {
        "book": book,
        "method_version": VERSION,
        "now": now.isoformat(),
        "today": today.isoformat(),
        "odds": odds.reference() if odds is not None else None,
        "season": season.reference() if season is not None else None,
        "odds_day": eastern_day(odds.observed).isoformat() if odds is not None else None,
        "season_day": eastern_day(season.observed).isoformat() if season is not None else None,
        "season_through": through if isinstance(through, str) else None,
        "plan_saved": today_plan is not None,
        "plan_blocked": plan_blocked,
        "plan_blocked_text": BLOCKED_TEXT[plan_blocked] if plan_blocked else None,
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
    plans: dict[date, dict | None] = {today: today_plan}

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
            prepared = _prepare_candidate(odds_archive, season_archive, event["event_id"], book, now, plan)
        except ValueError:
            # 没有可按截止时刻读取的快照，保留窗口和诊断，不提示截止后重采。
            prepared = None
        if prepared is None:
            entry.update(_window(starts_at))
            entry["phase"] = ("frozen" if event["event_id"] in frozen else
                              "closed" if now > starts_at - LOCK_CLOSES else "blocked")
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
            "sources": prepared["sources"],
        })
        payload["events"].append(entry)
    return payload


def freeze(ledger_path: Path, book: str, event_id: str, clock: Callable[[], datetime], *,
           odds_root: Path | None = None, season_root: Path | None = None,
           expected_sources: tuple[str, str] | None = None) -> dict:
    now = clock()
    odds_archive = _odds_snapshots(odds_root)
    if not odds_archive:
        raise LookupError("no_saved_odds_snapshot")
    try:
        event = find_event(odds_archive[0], event_id)
    except ValueError:
        raise LookupError("event_unavailable") from None
    game_day = eastern_day(timestamp(event.get("commence_time")))
    plan = ledger.saved_plan(ledger_path, game_day, book, VERSION)
    try:
        prepared = _prepare_candidate(odds_archive, _season_snapshots(season_root), event_id, book, now, plan)
    except ValueError:
        raise LookupError("sources_stale") from None
    issues = prospective_issues(prepared, now)
    if issues:
        raise LookupError(issues[0][0])
    if plan is None:
        # 没清单也能锁，但这条记录不算正式样本，且当天补不回清单：网页上先拦住。
        raise LookupError("plan_missing")
    if expected_sources is not None:
        odds_source, season_source = (prepared["sources"][key] for key in ("odds", "season"))
        if expected_sources != (odds_source["sha256"], season_source["sha256"]):
            raise LookupError("candidate_sources_changed")
    try:
        return ledger.freeze(ledger_path, prepared, clock)
    except FreezeUnavailable as exc:
        raise LookupError(exc.reason) from None
    except ValueError as exc:
        if "already frozen" in str(exc):
            raise LookupError("already_frozen") from None
        raise


def settlement_readiness(records: list[dict], now: datetime, *, season_root: Path | None = None) -> dict:
    pending = [row["prediction"] for row in records if row["settlement"] is None]
    season = latest_season_snapshot(season_root) if pending else None
    status = {}
    for record in pending:
        if now <= timestamp(record["starts_at"]):
            code = "before_tipoff"
        elif season is None or not timestamp(record["starts_at"]) < season.observed <= now:
            code = "no_recent_snapshot"
        else:
            try:
                code = "ready" if resolve(record, season, now) is not None else "awaiting_final"
            except ValueError:
                code = "needs_review"
        status[record["event_id"]] = code
    return {"score_status": status, "score_snapshot_at": season.observed.isoformat() if season else None}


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


def save_plan(ledger_path: Path, book: str, day: date, clock: Callable[[], datetime], *,
              season_root: Path | None = None) -> dict:
    season = latest_season_snapshot(season_root)
    if season is None:
        raise LookupError("no_saved_season_snapshot")
    try:
        return ledger.plan_day(ledger_path, season, day, book, VERSION, clock)
    except PlanUnavailable as exc:
        raise LookupError(exc.reason) from None
    except ValueError as exc:
        message = str(exc)
        if "cannot plan after" in message:
            raise LookupError("plan_after_freeze") from None
        if "already" in message:
            raise LookupError("plan_already_saved") from None
        raise LookupError("plan_not_available") from None
