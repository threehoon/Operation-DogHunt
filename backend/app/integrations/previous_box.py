"""上一场出场凭据。只读确定赛程对应的 CBS Sports 终场技术统计，不读取评论或投注内容。"""
from __future__ import annotations

import html
import json
import logging
import re
import unicodedata
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx

from app.integrations.nba_report import CODES
from app.integrations.odds import PROJECT_ROOT
from app.services.odds.schedule import us_date

ROOT = "https://www.cbssports.com/nba/gametracker/boxscore"
MAX_BYTES = 4_000_000
CACHE_ROOT = PROJECT_ROOT / "data" / "injuries" / "previous_boxes"
logger = logging.getLogger(__name__)


def _slug(name: str) -> str:
    normalized = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub("[^a-z0-9]", "", normalized)


def fixtures(payload: dict) -> list[dict]:
    """两份本地资料必须同时指向同一场已完赛的上一场。直接读球队出场表，不需要预先给出伤病名单。"""
    event, = payload["events"]
    key = event["id"]
    def section(name):
        return ((payload.get(name) or {}).get("events") or {}).get(key) or {}
    rest, form = section("schedule_rest"), section("team_form")
    if rest.get("status") != "available" or rest.get("listed_in_schedule") is not True:
        return []
    games = []
    for side in ("home", "away"):
        team = event[side+"_team"]
        schedule = rest.get(side) or {}
        last = schedule.get("previous_game") or {}
        record = form.get(side) or {}
        if (not last.get("date") or last["date"] != record.get("last_game")
                or not all(d.get("team") == team for d in (schedule, record))
                or team not in CODES or last.get("opponent") not in CODES or team == last["opponent"]
                or last.get("venue") not in ("away", "home")):
            continue
        try:
            played = date.fromisoformat(last["date"])
        except (TypeError, ValueError):
            continue
        if not 1 <= (us_date(event["commence_time"]) - played).days <= 14:
            continue
        opponents = [team, last["opponent"]]
        if last["venue"] == "home":
            opponents.reverse()
        away, home = opponents
        games.append(dict(day=played, away=away, home=home, venue=last["venue"]))
    return games


def box_url(day: date, away: str, home: str) -> str:
    return f"{ROOT}/NBA_{day:%Y%m%d}_{CODES[away]}@{CODES[home]}/"


def _cells(row: str) -> list[str]:
    return [html.unescape(re.sub(r"<[^>]*>", "", cell)).strip() for cell in
            re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row, re.S)]


def minutes(page: str, day: date, away: str, home: str, venue: str, players: list[str] | None = None) -> list[dict]:
    title = re.search(r"<title>([^<>]+)</title>", page)
    if not title or "FINAL-status" not in page:
        return []
    label = html.unescape(title[1])
    if (not label.startswith(f"{away} vs. {home} ") or f"{day:%B} {day.day}, {day.year}" not in label):
        return []
    club = away if venue == "away" else home
    parts = page.split(f'id="player-stats-{venue}"')
    if len(parts) != 2:
        return []
    section = parts[1].split('id="player-stats-', 1)[0]
    if f'/nba/teams/{CODES[club]}/' not in section[:1800]:
        return []
    wanted = {_slug(name): name for name in (players or [])}
    found = {}
    for table in re.findall(r"<table\b[^>]*>(.*?)</table>", section, re.S):
        rows = re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, re.S)
        header = _cells(rows[0]) if rows else []
        if not header or header[0] not in ("Starters", "Bench") or header.count("MIN") != 1:
            continue
        for row in rows[1:]:
            link = re.search(r'/nba/players/(\d+)/([a-zA-Z0-9-]+)/', row)
            if not link or len(link[2]) > 75:
                continue
            cells = _cells(row)
            if len(cells) != len(header):
                continue
            name = wanted.get(_slug(link[2]))
            if players is None:
                # 球员链接包含完整姓名，首字母和姓氏必须与行内显示相符。
                parts = link[2].strip("-").split("-")
                short = _slug(cells[0])
                if len(parts) < 2 or not short or short != _slug(parts[0][0]+"".join(parts[1:])):
                    continue
                name = " ".join(x.upper() if x in ("ii", "iii", "iv", "pj") else x.title() for x in parts)
            if not name:
                continue
            value = cells[header.index("MIN")]
            if value.isdigit() and 0 < int(value) <= 99:
                found.setdefault(name, set()).add((link[1], int(value)))
    # 没出现在表中、分钟为零、多个同名或互相矛盾时都不推断缺阵。
    return [dict(player=name, minutes=next(iter(values))[1], played=True)
            for name, values in found.items() if len(values) == 1]


def _live_fetch(game: dict, timeout: float = 5) -> dict:
    day, away, home = game["day"], game["away"], game["home"]
    url = box_url(day, away, home)
    result = dict(game_date=day.isoformat(), away=away, home=home, url=url, source="CBS Sports",
                  single_source=True, team=away if game["venue"] == "away" else home)
    try:
        with httpx.stream("GET", url, follow_redirects=False, timeout=timeout) as response:
            if response.status_code != 200:
                return dict(result, status=f"http_{response.status_code}")
            body = bytearray()
            for chunk in response.iter_bytes(65536):
                body.extend(chunk)
                if len(body) > MAX_BYTES:
                    return dict(result, status="too_large")
        entries = minutes(body.decode("utf-8", errors="replace"), **game)
        return dict(result, status="matched" if entries else "unverified", players=entries,
                    fetched_at=datetime.now(timezone.utc).isoformat())
    except httpx.HTTPError as exc:
        return dict(result, status=type(exc).__name__)


def _folder(game: dict) -> Path:
    return CACHE_ROOT / f"{game['day']:%Y%m%d}_{CODES[game['away']]}_{CODES[game['home']]}_{game['venue']}"


def _valid(game: dict, result: dict) -> bool:
    try:
        day, away, home = game["day"], game["away"], game["home"]
        stamp = datetime.fromisoformat(result["fetched_at"])
        players = result["players"]
        return (result["status"] == "matched" and result["game_date"] == day.isoformat()
                and result["away"] == away and result["home"] == home
                and result["team"] == game[game["venue"]] and result["single_source"] is True
                and result["source"] == "CBS Sports" and result["url"] == box_url(day, away, home)
                and timedelta(0) <= datetime.now(timezone.utc) - stamp < timedelta(hours=24)
                and stamp.date() >= day and isinstance(players, list) and 1 <= len(players) <= 24
                and len({_slug(p["player"]) for p in players}) == len(players)
                and all(p["played"] is True and type(p["minutes"]) is int and 0 < p["minutes"] <= 99
                        and re.fullmatch(r"[a-zA-Z0-9 ]{2,75}", p["player"]) for p in players))
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def remember(game: dict, result: dict) -> None:
    """仅保存核实过的终场出场记录，绝不保存网页、伤病状态或推演。"""
    if not _valid(game, result):
        return
    folder = _folder(game)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        record = {k: result[k] for k in ("game_date", "away", "home", "team", "source", "single_source",
                                         "status", "url", "fetched_at")}
        record["players"] = [{k: p[k] for k in ("player", "played", "minutes")} for p in result["players"]]
        with (folder / f"{uuid.uuid4().hex}.json").open("x", encoding="utf-8") as output:
            json.dump(record, output, ensure_ascii=False)
    except OSError as exc:
        logger.warning("上一场出场记录未保存 %s", type(exc).__name__)


def fetch(game: dict, timeout: float = 5) -> dict:
    if "players" in game:
        return _live_fetch(game, timeout)
    valid = []
    for path in _folder(game).glob("*.json"):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
            if _valid(game, row):
                valid.append(row)
        except (OSError, ValueError):
            continue
    if valid:
        return dict(max(valid, key=lambda r: datetime.fromisoformat(r["fetched_at"])), cached=True)
    result = _live_fetch(game, timeout)
    remember(game, result)
    return result
