"""按比赛读 NBA 官方报告。仅有缺口时，允许刷新全联盟备用名单（每次 2 credits）。

DunkAPI 只给当前状态，没有报告时间和短评。本模块拿上一份快照比对，记下每名球员当前状态最早出现在哪份快照
（listed_since），以及上一份还没列出时的采集时间（listed_after），用来判断是不是该队最后一场之后的新伤病。
历史快照、采集实验与聊天的逐场资料分开保存。
"""

import json
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from app.core import applog
from app.core.config import get_settings
from app.integrations import dunkapi, nba_report
from app.integrations.odds import PROJECT_ROOT
from app.schemas.odds import OddsEvent
from app.services.odds.schedule import EASTERN, TEAM_BY_ABBR

logger = logging.getLogger(__name__)
INJURY_ROOT = PROJECT_ROOT / "data" / "injuries"
PROVIDER = "DunkAPI"
# 每次 2 credits；按每天最多约 6 次估算，和球队效率合计不超过每月预算。
MIN_REFRESH_HOURS = 4
# 超过这个时长的伤病列表标为 stale，提醒模型出场状态可能已变。
STALE_HOURS = 12
# DunkAPI 缩写（ESPN 写法）→ BALLDONTLIE 缩写；其余 24 队两边一致。
DUNK_ABBR = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _stamp(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def team_name(abbr: object) -> str | None:
    code = str(abbr or "").strip().upper()
    return TEAM_BY_ABBR.get(DUNK_ABBR.get(code, code))


def normalize_injuries(raw_players: list[dict]) -> dict[str, list[dict]]:
    """按球队分组，只留下能对上 30 队的球员和判断出场需要的字段。全都对不上时视为格式变化。"""
    teams: dict[str, list[dict]] = {}
    for raw in raw_players:
        if not isinstance(raw, dict):
            continue
        team, player = team_name(raw.get("team")), _text(raw.get("name"))
        if team is None or player is None:
            continue
        teams.setdefault(team, []).append({
            "player_id": _text(str(raw["player_id"])) if raw.get("player_id") is not None else None,
            "player": player, "position": _text(raw.get("position")), "status": _text(raw.get("status")),
            "injury": _text(raw.get("type")), "detail": _text(raw.get("detail")), "return_date": _text(raw.get("return_date")),
        })
    if raw_players and not teams:
        raise ValueError("伤病列表里没有可识别的球队")
    for players in teams.values():
        players.sort(key=lambda p: (p["status"] != "Out", p["player"]))
    return teams


def _key(team: str, player: dict) -> tuple:
    return team, player.get("player_id") or player["player"], player.get("status")


def carry_listing(teams: dict[str, list[dict]], previous: dict | None, fetched: str) -> None:
    """同一球员、同一状态沿用上一份的时间；新出现或状态变化时，listed_after 记上一份的采集时间。
    上一份不是 DunkAPI（或没有上一份）时 listed_after 为 None，表示无法知道何时开始列出。"""
    seen: dict[tuple, dict] = {}
    if previous and previous.get("provider") == PROVIDER:
        for team, players in previous["teams"].items():
            for player in players:
                seen[_key(team, player)] = player
    after = previous["fetched_at"] if previous and previous.get("provider") == PROVIDER else None
    for team, players in teams.items():
        for player in players:
            old = seen.get(_key(team, player))
            if old and old.get("listed_since"):
                player["listed_since"], player["listed_after"] = old["listed_since"], old.get("listed_after")
            else:
                player["listed_since"], player["listed_after"] = fetched, after


def load_injuries(root: Path | None = None) -> dict | None:
    """读最新一份；损坏时返回 None，不回退到更旧的文件。"""
    paths = sorted((root or INJURY_ROOT).glob("*/injuries.json"))
    if not paths:
        return None
    try:
        record = json.loads(paths[-1].read_text(encoding="utf-8"))
        _time(record["fetched_at"])
        if not isinstance(record["teams"], dict) or not all(isinstance(v, list) for v in record["teams"].values()):
            return None
        return record
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def refresh_injuries(events: list[OddsEvent], root: Path | None = None, now: datetime | None = None) -> str:
    """取数失败保留旧文件，不影响盘口更新；返回一句结果给日志。"""
    if not events:
        return "没有已开盘比赛，跳过伤病"
    now = now or datetime.now(timezone.utc)
    try:
        key = dunkapi.load_key()
        if key is None:
            return f"未配置 {dunkapi.KEY_NAME}，跳过伤病"
        previous = load_injuries(root)
        if previous and previous.get("provider") == PROVIDER:
            age = now - _time(previous["fetched_at"])
            if age < timedelta(hours=MIN_REFRESH_HOURS):
                return f"伤病 {age.seconds // 60} 分钟前已更新，本次跳过（节省 credits）"
        data = dunkapi.call("get_injuries", {"league": "nba"}, key)
        if not isinstance(data.get("injuries"), list):
            raise ValueError("injuries 不是列表")
        teams = normalize_injuries(data["injuries"])
        fetched = now
        carry_listing(teams, previous, _stamp(fetched))
        folder = (root or INJURY_ROOT) / (fetched.strftime("%Y%m%dT%H%M%S%fZ") + "-" + uuid.uuid4().hex[:8])
        folder.mkdir(parents=True, exist_ok=False)
        record = {"provider": PROVIDER, "fetched_at": _stamp(fetched), "report_date": _text(data.get("date")),
                  "capture_completed_at": datetime.now(timezone.utc).isoformat(), "teams": teams}
        with (folder / "injuries.json").open("x", encoding="utf-8") as output:
            json.dump(record, output, ensure_ascii=False, indent=1)
        return f"伤病已保存 {len(teams)} 队 {sum(map(len, teams.values()))} 人（报告日 {record['report_date']}）"
    except dunkapi.DunkError as error:
        return f"伤病未更新：{error}"
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        applog.event(logger, "task.error", "伤病未更新：数据格式异常或保存失败", level=logging.WARNING, error=exc)
        return "伤病未更新：数据格式异常或保存失败"


def _eastern_day(value: str | None) -> date | None:
    return _time(value).astimezone(EASTERN).date() if value else None


def new_since(player: dict, last_game: str | None) -> bool | None:
    """True：上一份快照还没列出、且那份是在最后一场的东部日期之后采集的；False：最后一场之前就已列出；其他无法判断。"""
    if not last_game:
        return None
    game = date.fromisoformat(last_game)
    after, since = _eastern_day(player.get("listed_after")), _eastern_day(player.get("listed_since"))
    if after and after > game:
        return True
    if since and since < game:
        return False
    return None


def _team(record: dict, team: str, last_game: str | None) -> dict:
    if team not in record["teams"]:
        return {"team": team, "listed": False, "last_game": last_game, "players": []}
    players = [{"player": p["player"], "position": p.get("position"), "status": p.get("status"), "injury": p.get("injury"),
                "detail": p.get("detail"), "return_date": p.get("return_date"), "listed_since": p.get("listed_since"),
                "new_since_last_game": new_since(p, last_game)} for p in record["teams"][team]]
    return {"team": team, "listed": True, "last_game": last_game, "players": players}


def injury_context(record: dict | None, events: list[OddsEvent], now: datetime | None = None, form: dict | None = None) -> dict:
    """form 是 team_form 的结果，用来取每队最后一场的日期。"""
    if record and "official_by_event" in record:
        return _primary_context(record, events, now or datetime.now(timezone.utc), form)
    if record is None:
        return {"status": "unavailable", "reason": "缺少本场有效伤病资料，需核实球队提交状态"}
    stale = (now or datetime.now(timezone.utc)) - _time(record["fetched_at"]) > timedelta(hours=STALE_HOURS)
    form_events = (form or {}).get("events") or {}
    result: dict = {
        "status": "available", "provider": record.get("provider"), "fetched_at": record["fetched_at"],
        "report_date": record.get("report_date"), "stale": stale,
        "note": ("DunkAPI 备用名单，不代表本场官方确认，没有报告时间和短评；listed 为 false 表示未列出该队伤病，不等于确认全员可出场；"
                 "listed_since 是本地首次看到该球员出现在伤病名单的采集时间，不是受伤发生时间；"
                 "new_since_last_game 由服务端按本地快照判断，null 表示无法判断"),
        "events": {},
    }
    if record.get("fallback_only"):
        result["fallback_only"] = True
    for event in events:
        sides = form_events.get(event.id) or {}
        result["events"][event.id] = {
            "home": _team(record, event.home_team, (sides.get("home") or {}).get("last_game")),
            "away": _team(record, event.away_team, (sides.get("away") or {}).get("last_game")),
        }
    return result


def log_refresh(events: list[OddsEvent]) -> dict:
    return applog.run_step(logger, "伤病", refresh_sources, events)


def complete(report: dict) -> bool:
    teams = report.get("teams") or {}
    return len(teams) == 2 and all(t.get("submitted") for t in teams.values())


def current(report: dict, event: OddsEvent, now: datetime) -> bool:
    """场次、日期、时效、采集时间均须匹配。旧场次只在原始历史记录中使用。"""
    try:
        tip = _time(event.commence_time)
        published = _time(report["published_at"])
        captured = _time(report["fetched_at"])
        home, away = event.home_team, event.away_team
        return (report["status"] == "matched" and published <= captured <= now < tip
                and now - published <= timedelta(hours=STALE_HOURS)
                and report["game_date"] == tip.astimezone(nba_report.ET).date().isoformat()
                and report["matchup"] == nba_report.CODES[away] + "@" + nba_report.CODES[home]
                and set(report["teams"]) == {home, away}
                and all(isinstance(t["submitted"], bool) and isinstance(t["players"], list)
                        and t["submitted"] == bool(t["players"])
                        and all(p["status"] in nba_report.STATES and p["player"] for p in t["players"])
                        for t in report["teams"].values()))
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def load_reports(events: list[OddsEvent], now: datetime, root: Path | None = None) -> dict:
    results = {}
    for path in sorted(((root or INJURY_ROOT) / "official").glob("*.json"), reverse=True)[:48]:
        try:
            if path.name[:15] < (now - timedelta(hours=STALE_HOURS)).strftime("%Y%m%dT%H%M%S"):
                break
            saved = json.loads(path.read_text(encoding="utf-8"))
            for event in events:
                report = saved.get(event.id)
                if current(report, event, now) and (event.id not in results or
                        _time(report["published_at"]) > _time(results[event.id]["published_at"])):
                    results[event.id] = report
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return results


def refresh_sources(events: list[OddsEvent], root: Path | None = None) -> str:
    now = datetime.now(timezone.utc)
    eligible = [e for e in events if now < _time(e.commence_time) <= now + timedelta(hours=36)]
    if not eligible:
        return "没有 36 小时内的赛前比赛，跳过伤病"
    reports = load_reports(eligible, now, root)
    try:
        batch = nba_report.fetch_many([e.model_dump() for e in eligible], now)
        saved = {e.id: r for e, r in zip(eligible, batch) if current(r, e, datetime.now(timezone.utc))
                 and (e.id not in reports or _time(r["published_at"]) >= _time(reports[e.id]["published_at"]))}
        if saved:
            folder = (root or INJURY_ROOT) / "official"
            folder.mkdir(parents=True, exist_ok=True)
            with (folder / f"{now:%Y%m%dT%H%M%S}-{uuid.uuid4().hex}.json").open("x", encoding="utf-8") as f:
                json.dump(saved, f, ensure_ascii=False)
            reports.update(saved)
    except Exception as exc:
        logger.warning("官方伤病批次读取或保存异常 %s", type(exc).__name__)
    missing = [e for e in eligible if not complete(reports.get(e.id, {}))]
    message = f"NBA 官方表匹配 {len(reports)}/{len(eligible)} 场，双方已提交 {len(eligible)-len(missing)} 场"
    if not missing:
        return message
    if not get_settings().injury_fallback:
        return message + "，备用关闭，缺口待核"
    return message + "。备用：" + refresh_injuries(missing, root)


def primary_record(reports: dict, backup: dict | None) -> dict | None:
    if not reports:
        return dict(backup, fallback_only=True) if backup else None
    teams = dict((backup or {}).get("teams", {}))
    for report in reports.values():
        for name, team in report["teams"].items():
            if team["submitted"]:
                teams[name] = team["players"]
    return dict(official_by_event=reports, backup=backup, teams=teams)


def _primary_context(record: dict, events: list[OddsEvent], now: datetime, form: dict | None) -> dict:
    backup = injury_context(record["backup"], events, now, form)
    if backup.get("stale") or (backup.get("fetched_at") and _time(backup["fetched_at"]) > now):
        backup = {}
    rows, stamps, used = {}, [], []
    reports = record["official_by_event"]
    for event in events:
        base = (backup.get("events") or {}).get(event.id)
        report = reports.get(event.id)
        if not current(report, event, now):
            if base:
                rows[event.id] = dict(base, provider=PROVIDER, fetched_at=backup["fetched_at"])
                used.append(event.id)
                stamps.append(backup["fetched_at"])
            continue
        entry = dict(provider="NBA", fetched_at=report["published_at"], game_date=report["game_date"])
        stamps.append(report["published_at"])
        for side in ("home", "away"):
            name = getattr(event, side + "_team")
            team = report["teams"][name]
            last = (((form or {}).get("events") or {}).get(event.id) or {}).get(side) or {}
            entry[side] = dict(team=name, listed=team["submitted"], submitted=team["submitted"],
                               last_game=last.get("last_game"), players=[
                                   dict(p, injury=p.get("reason"), new_since_last_game=None)
                                   for p in team["players"]])
            if not team["submitted"] and base and base[side].get("players"):
                # 绝不让备用名单进入本场已提交球员、出场方向或伤病原因的计算。
                entry[side]["backup"] = dict(provider=PROVIDER, fetched_at=backup["fetched_at"],
                                             players=base[side]["players"])
                used.append(event.id)
        rows[event.id] = entry
    if not stamps:
        return {"status": "unavailable", "reason": "本场没有有效的赛前伤病表"}
    return dict(status="available", provider="NBA" if not used else "NBA + backup",
                fetched_at=min(stamps, key=_time), stale=False, events=rows, backup_events=sorted(set(used)),
                note="逐场看 provider。submitted=false 表示未交表。backup 及 DunkAPI 仅供补查，不可确认本场状态。")
