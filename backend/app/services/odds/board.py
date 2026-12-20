"""查询快照不访问外部服务；手动刷新一次取数，新建快照并保留旧文件。"""

import json
import logging
import math
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock, Thread
from time import monotonic

from app.core import applog
from app.integrations.odds import PROJECT_ROOT, odds_tool
from app.schemas.odds import OddsBoard, OddsBookmaker, OddsEvent, OddsExtras, OddsMarket, OddsOutcome
from app.services.odds import injuries, schedule, season, team_stats

SNAPSHOT_ROOT = PROJECT_ROOT / "data" / "odds"
EXTRAS_FILE = "extras-status.json"
EXTRAS_STEPS = (("schedule", "赛程"), ("injuries", "伤病"), ("team_stats", "球队效率"), ("season", "整季比分"))
STALE_SECONDS = 15 * 60
REFRESH_COOLDOWN = 60
_refresh_lock = Lock()
_extras_lock = Lock()
_last_attempt: float | None = None
logger = logging.getLogger(__name__)


class OddsRefreshError(Exception):
    def __init__(self, message: str, status_code: int):
        self.message = message
        self.status_code = status_code


def parse_time(value: str) -> datetime:
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("时间缺少时区")
    return result.astimezone(timezone.utc)


def finite_number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def build_board(snapshot: dict, now: datetime | None = None) -> OddsBoard:
    now = now or datetime.now(timezone.utc)
    fetched = parse_time(snapshot["fetched_at"])
    age = (now - fetched).total_seconds()
    stale = age > STALE_SECONDS or age < -60
    raw_events = snapshot["raw_events"]
    if not isinstance(raw_events, list):
        raise ValueError("无效比赛列表")
    events = []
    for raw in raw_events:
        start = parse_time(raw["commence_time"])
        if raw.get("sport_key") != "basketball_nba":
            continue
        bookmakers = []
        for book in raw.get("bookmakers", []):
            markets = []
            for market in book.get("markets", []):
                key = market.get("key")
                if key not in {"spreads", "totals"}:
                    continue
                outcomes = []
                for outcome in market.get("outcomes", []):
                    selection = outcome.get("name")
                    allowed = {raw["away_team"], raw["home_team"]} if key == "spreads" else {"Over", "Under"}
                    point = finite_number(outcome.get("point"))
                    if selection not in allowed or point is None:
                        continue
                    price = finite_number(outcome.get("price"))
                    outcomes.append(OddsOutcome(selection=selection, point=point, price=price if price and price > 1 else None))
                if outcomes:
                    updated = market.get("last_update")
                    try:
                        updated = odds_tool.iso(parse_time(updated)) if updated else None
                    except (ValueError, TypeError, AttributeError):
                        updated = None
                    markets.append(OddsMarket(key=key, updated_at=updated, outcomes=outcomes))
            if markets:
                bookmakers.append(OddsBookmaker(key=book["key"], title=book.get("title", book["key"]), markets=markets))
        events.append(OddsEvent(
            id=raw["id"], commence_time=odds_tool.iso(start),
            home_team=raw["home_team"], away_team=raw["away_team"], bookmakers=bookmakers,
        ))
    events.sort(key=lambda event: (event.commence_time, event.id))
    message = "已保存的赛前报价，仅覆盖数据源已开盘的比赛，不是完整赛程或实时比分。"
    if stale:
        message = "这份数据已超过 15 分钟或时间异常，请手动更新后再参考盘口。"
    if not events:
        message = "数据源暂未返回已开盘比赛，不代表当天没有比赛。"
    raw_quota = snapshot.get("quota", {})
    quota = {key: str(raw_quota[key]) if raw_quota.get(key) is not None else None for key in ("last", "remaining", "used")}
    return OddsBoard(status="available" if events else "empty", fetched_at=odds_tool.iso(fetched),
                     stale=stale, message=message, events=events, quota=quota)


def _extras_path(root: Path | None = None) -> Path:
    return (root or SNAPSHOT_ROOT) / EXTRAS_FILE


def _save_extras(state: dict, root: Path | None = None) -> None:
    path = _extras_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    temp.replace(path)


def read_extras(root: Path | None = None) -> OddsExtras | None:
    try:
        return OddsExtras.model_validate(json.loads(_extras_path(root).read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None


def read_board(root: Path | None = None) -> OddsBoard:
    """不跳过损坏的新快照去静默显示更旧的数据。"""
    try:
        paths = sorted((root or SNAPSHOT_ROOT).glob("*/snapshot.json"), reverse=True)
        if not paths:
            return OddsBoard(status="unavailable", message="还没有保存的盘口数据，点击更新盘口获取一次。")
        board = build_board(json.loads(paths[0].read_text(encoding="utf-8")))
        board.extras = read_extras(root)
        return board
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return OddsBoard(status="unavailable", message="最新盘口文件无法读取，请手动更新；没有用旧数据冒充当前数据。")


def refresh_board() -> OddsBoard:
    global _last_attempt
    if not _refresh_lock.acquire(blocking=False):
        raise OddsRefreshError("盘口正在更新，请等待本次请求结束。", 409)
    try:
        if _last_attempt is not None and monotonic() - _last_attempt < REFRESH_COOLDOWN:
            raise OddsRefreshError("刚刚已尝试取数，请间隔 60 秒再更新，避免重复消耗额度。", 429)
        try:
            key = odds_tool.load_key()
        except odds_tool.FetchError as error:
            raise OddsRefreshError(str(error), 503) from None
        applog.register_secret(key)
        _last_attempt = monotonic()
        requested = datetime.now(timezone.utc)
        try:
            started = monotonic()
            try:
                events, quota = odds_tool.fetch(key, requested)
            except odds_tool.FetchError as error:
                # 不记网址：The Odds API 的 Key 在查询参数里。
                applog.event(logger, "ext.call", f"The Odds API 取数失败：{error}", level=logging.WARNING, error=error,
                             provider="The Odds API", op="odds", status="error", ms=round((monotonic() - started) * 1000))
                raise
            applog.event(logger, "ext.call", f"The Odds API 返回 {len(events)} 场（剩余额度 {quota.get('remaining')}）",
                         provider="The Odds API", op="odds", status=200, ms=round((monotonic() - started) * 1000),
                         rows=len(events), quota=quota)
            fetched = datetime.now(timezone.utc)
            _, rows = odds_tool.normalize(events, fetched)
            # 先验证网站会读取的结构，再写入新文件；失败保留旧快照。
            snapshot = {"fetched_at": odds_tool.iso(fetched), "raw_events": events, "quota": quota}
            board = build_board(snapshot, fetched)
            odds_tool.save_snapshot(events, rows, quota, requested, fetched)
        except odds_tool.FetchError as error:
            raise OddsRefreshError(str(error), 502) from None
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            applog.event(logger, "odds.error", "盘口数据格式异常或新快照保存失败", level=logging.ERROR, error=exc)
            raise OddsRefreshError("数据格式异常或新快照保存失败，已保留原有快照；本次请求可能已消耗额度。", 502) from None
        # 盘口已保存；赛程、比分和伤病是可选资料，放到后台取，失败只记日志，不影响这次更新的结果。
        applog.event(logger, "odds.saved", f"盘口已保存 {len(board.events)} 场", events=len(board.events))
        start_extras(board.events)
        board.extras = read_extras()
        return board
    finally:
        _refresh_lock.release()


def start_extras(events: list[OddsEvent], root: Path | None = None) -> Thread | None:
    """赛程与比分（BALLDONTLIE，最多 4 页）、伤病（NBA 官方优先，DunkAPI 备用约 4 小时最多一次）、球队效率（DunkAPI，约 20 小时最多一次）
    和整季比分（BALLDONTLIE，约 6 小时最多一次，首次全季翻页受每分钟 5 次限制可能要几分钟）合计远超前端更新的 25 秒超时，所以不等它们。

    上一轮还没结束时跳过本次，避免重复请求触发 BALLDONTLIE 每分钟 5 次的限制。整季比分最慢，放在最后。返回线程只为测试等待。
    每一步的结果（含失败原因）写入 extras-status.json，由 /api/v1/odds 返回给前端，也供聊天分析卡披露赛程刷新失败。
    """
    if not _extras_lock.acquire(blocking=False):
        logger.info("上一轮赛程与伤病更新还没结束，本次跳过")
        return None

    state: dict = {
        "status": "running", "started_at": odds_tool.iso(datetime.now(timezone.utc)), "finished_at": None,
        "steps": {key: {"status": "pending", "message": "", "at": None} for key, _ in EXTRAS_STEPS},
    }
    try:
        _save_extras(state, root)
    except OSError as exc:
        logger.warning("后台取数状态无法保存", exc_info=exc)

    # 线程不继承 contextvars：先取下触发它的请求编号，在线程里用自己的编号并记下来源。
    parent = applog.current_trace()

    def save_state() -> None:
        try:
            _save_extras(state, root)
        except OSError as exc:
            logger.warning("后台取数状态无法保存", exc_info=exc)

    def run() -> None:
        with applog.trace(applog.new_trace_id(task=True), parent=parent):
            started = monotonic()
            applog.event(logger, "task.start", "后台取数开始：赛程、伤病、球队效率、整季比分", task="odds-extras")
            try:
                calls = {
                    "schedule": lambda: schedule.log_refresh(events),
                    "injuries": lambda: injuries.log_refresh(events),
                    "team_stats": lambda: team_stats.log_refresh(),
                    "season": lambda: season.log_refresh(),
                }
                for key, label in EXTRAS_STEPS:
                    try:
                        outcome = calls[key]()
                    except Exception as exc:  # run_step 内部已兜底，这里防止被替换的实现或状态写入异常中断后续步骤
                        applog.event(logger, "task.step", f"{label}未更新：意外错误", level=logging.WARNING,
                                     error=exc, step=label, status="failed")
                        outcome = {"step": label, "status": "failed", "message": f"{label}未更新：意外错误"}
                    if isinstance(outcome, dict) and outcome.get("status") in ("done", "skipped", "failed"):
                        step = {"status": outcome["status"], "message": str(outcome.get("message") or "")}
                    else:
                        # 兼容测试里替换 log_refresh、没有返回统一结构的情况：不伪造失败，按已完成记录。
                        step = {"status": "done", "message": outcome if isinstance(outcome, str) else ""}
                    state["steps"][key] = {**step, "at": odds_tool.iso(datetime.now(timezone.utc))}
                    save_state()
            finally:
                statuses = [item["status"] for item in state["steps"].values()]
                failed = statuses.count("failed")
                state["status"] = "ok" if failed == 0 else "partial" if failed < len(statuses) else "failed"
                state["finished_at"] = odds_tool.iso(datetime.now(timezone.utc))
                save_state()
                _extras_lock.release()
                ms = round((monotonic() - started) * 1000)
                applog.event(logger, "task.end", f"后台取数结束（{ms / 1000:.1f}s）", task="odds-extras", ms=ms)

    thread = Thread(target=run, name="odds-extras", daemon=True)
    thread.start()
    return thread
