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
CBS_CODES = {"NYK": "NY", "NOP": "NO", "GSW": "GS", "PHX": "PHO", "SAS": "SA"}


def _cbs_code(team: str) -> str:
    return CBS_CODES.get(CODES[team], CODES[team])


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


def _game_code(day: date, away: str, home: str) -> str:
    return f"NBA_{day:%Y%m%d}_{_cbs_code(away)}@{_cbs_code(home)}"


def box_url(day: date, away: str, home: str) -> str:
    return f"{ROOT}/{_game_code(day, away, home)}/"


def _cells(row: str) -> list[str]:
    return [html.unescape(re.sub(r"<[^>]*>", "", cell)).strip() for cell in
            re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row, re.S)]


_STAT_KEYS = ("pts", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "ast", "tov")


def _header_key(label: str) -> str:
    text = unicodedata.normalize("NFKC", label).upper()
    text = re.sub(r"[\s.]+", "", text).replace("/", "-")
    return text.replace("–", "-").replace("—", "-")


def _aliases(*labels: str) -> set[str]:
    return {_header_key(label) for label in labels}


_SINGLE_ALIASES = {
    "pts": _aliases("PTS", "PT", "POINTS", "POINT"),
    "ast": _aliases("AST", "ASSIST", "ASSISTS"),
    "tov": _aliases("TO", "TOV", "TURNOVER", "TURNOVERS"),
}
_PAIR_SPECS = (
    ("fgm", "fga",
     _aliases("FG", "FGM-FGA", "FGM/FGA", "FG-FGA", "FG/FGA", "FGM-A", "FGM/A", "FG-A",
              "FIELD GOAL", "FIELD GOALS", "FIELD GOALS-FGA", "FIELD GOAL-FGA"),
     _aliases("FGM", "FG MADE", "FG-MADE", "FIELD GOALS MADE", "FIELD GOAL MADE"),
     _aliases("FGA", "FG ATT", "FG ATTEMPT", "FG ATTEMPTS", "FG-ATT", "FG-ATTEMPTS",
              "FIELD GOAL ATTEMPTS", "FIELD GOAL ATTEMPT", "FIELD GOAL ATTEMPTED", "FIELD GOALS ATTEMPTED")),
    ("fg3m", "fg3a",
     _aliases("3PT", "3P", "3FG", "3-PT", "3PT-A", "3PT FG", "3PT-FG", "3PTFG",
              "3FG-A", "3FG-FGA", "3FGM-FGA",
              "3FGM/3FGA", "3FGM-3FGA", "3FGM/A", "3FGM-A", "3PTM-3PTA", "3PTM/3PTA", "3PTM-A",
              "3PTM/A", "3PM-3PA", "3PM/3PA", "3PM-A", "3PM/A", "3PTM-3PA", "3PM-3PTA",
              "THREE POINTERS", "THREE POINTER", "THREE-POINTERS", "THREE POINT FG"),
     _aliases("3PTM", "3PM", "3FGM", "3-PTM", "3-PM", "3PT MADE", "3P MADE", "3FG MADE",
              "THREE POINTERS MADE", "THREE-POINTERS-MADE"),
     _aliases("3PTA", "3PA", "3FGA", "3-PTA", "3-PA", "3PT ATT", "3PT ATTEMPT", "3PT ATTEMPTS",
              "3FG ATT", "3FG ATTEMPT", "3FG ATTEMPTS", "THREE POINTER ATTEMPTS",
              "THREE POINTERS ATTEMPTS", "THREE POINTERS ATTEMPTED")),
    ("ftm", "fta",
     _aliases("FT", "FTM-FTA", "FTM/FTA", "FT-FTA", "FT/FTA", "FTM-A", "FTM/A", "FT-A", "FT/A",
              "FREE THROW", "FREE THROWS", "FREE THROW-FTA", "FREE THROWS-FTA"),
     _aliases("FTM", "FT MADE", "FT-MADE", "FREE THROW MADE", "FREE THROWS MADE"),
     _aliases("FTA", "FT ATT", "FT ATTEMPT", "FT ATTEMPTS", "FT-ATT", "FT-ATTEMPTS",
              "FREE THROW ATTEMPT", "FREE THROW ATTEMPTS", "FREE THROW ATTEMPTED", "FREE THROWS ATTEMPTED")),
)


def _stat_int(text: str) -> int | None:
    return int(text) if re.fullmatch(r"\d{1,3}", text) else None


def _stat_pair(text: str) -> tuple[int, int] | None:
    found = re.fullmatch(r"(\d{1,3})\s*[-/–—]\s*(\d{1,3})", text)
    return (int(found[1]), int(found[2])) if found else None


def _valid_stats(stats) -> bool:
    if not isinstance(stats, dict) or set(stats) != set(_STAT_KEYS):
        return False
    if not all(type(value) is int and 0 <= value <= 300 for value in stats.values()):
        return False
    return (stats["fgm"] <= stats["fga"] and stats["fg3m"] <= stats["fg3a"]
            and stats["fg3m"] <= stats["fgm"] and stats["fg3a"] <= stats["fga"]
            and stats["fgm"] - stats["fg3m"] <= stats["fga"] - stats["fg3a"]
            and stats["ftm"] <= stats["fta"]
            and stats["pts"] == 2 * stats["fgm"] + stats["fg3m"] + stats["ftm"])


def _stat_columns(header: list[str]) -> dict | None:
    names = [_header_key(label) for label in header]
    columns = {}
    for key, aliases in _SINGLE_ALIASES.items():
        hits = [index for index, name in enumerate(names) if name in aliases]
        if len(hits) != 1:
            return None
        columns[key] = hits[0]
    for made_key, att_key, combined, made_aliases, att_aliases in _PAIR_SPECS:
        combined_hits = [i for i, name in enumerate(names) if name in combined]
        made_hits = [i for i, name in enumerate(names) if name in made_aliases]
        att_hits = [i for i, name in enumerate(names) if name in att_aliases]
        key = made_key + att_key
        if len(combined_hits) == 1 and not made_hits and not att_hits:
            columns[key] = ("pair", combined_hits[0])
        elif not combined_hits and len(made_hits) == 1 and len(att_hits) == 1:
            columns[key] = ("split", made_hits[0], att_hits[0])
        else:
            return None
    return columns


def _row_stats(cells: list[str], columns: dict) -> dict | None:
    try:
        stats = {}
        for key in ("pts", "ast", "tov"):
            value = _stat_int(cells[columns[key]])
            if value is None:
                return None
            stats[key] = value
        for made_key, att_key in (("fgm", "fga"), ("fg3m", "fg3a"), ("ftm", "fta")):
            spec = columns[made_key + att_key]
            if spec[0] == "pair":
                pair = _stat_pair(cells[spec[1]])
                if pair is None:
                    return None
                makes, attempts = pair
            else:
                makes, attempts = _stat_int(cells[spec[1]]), _stat_int(cells[spec[2]])
                if makes is None or attempts is None:
                    return None
            stats[made_key], stats[att_key] = makes, attempts
        return stats if _valid_stats(stats) else None
    except (IndexError, TypeError):
        return None


def _scoreboard(page: str, game_code: str) -> dict | None:
    match = re.search(r"var current_game_scoreboard = JSON\.parse\('([^\n]+?)'\.replace", page)
    if not match:
        return None
    try:
        board = json.loads(html.unescape(match[1]))
        return board if board["abbr"] == game_code else None
    except (ValueError, KeyError, TypeError):
        return None


def _overtime(page, day, away, home):
    """终场分节表能证明常规时间及每个非末节加时结束时均打平，才补充加时标记。"""
    board = _scoreboard(page, _game_code(day, away, home))
    if not board or board.get('status') != 'FINAL':
        return {}
    try:
        status = board['game_status']
        periods = int(status['quarter'])
        if not 5 <= periods <= 12:
            return {}
        totals = []
        for side in ('home', 'away'):
            score = status[side+'score']
            split = score['quarter']
            if set(split) != {str(i) for i in range(1, periods+1)}:
                return {}
            points = [_stat_int(str(split[str(i)])) for i in range(1, periods+1)]
            if sum(points) != int(score['total']) or sum(points) != board[side+'TeamScore']:
                return {}
            totals.append(points)
        h, a = totals
        if sum(h) == sum(a) or any(sum(h[:i]) != sum(a[:i]) for i in range(4, periods)):
            return {}
        return dict(overtime_score=[sum(h), sum(a)])
    except (KeyError, TypeError, ValueError, OverflowError):
        return {}


def _compound_match(page, board, club, link, short, stats):
    """行内只显示复名的首字母。优先核对同场记分牌，缺席球星栏时核对每次得分。"""
    if not board:
        return False
    try:
        for star in board["game_status"]["stars_of_the_game"]:
            first, last = star["first_name"], star["last_name"]
            full = _slug(first + last)
            if str(star["id"]) == link[1] or full == _slug(link[2]):
                return (star["team_abbr"] == club and str(star["id"]) == link[1] and "-" in first
                        and full == _slug(link[2]) and short == _slug(first[0] + last))
    except (KeyError, TypeError, IndexError, AttributeError):
        return False
    if not stats or link[2].count("-") < 2:
        return False
    # 零分球员也可能出场。仅在有出手时核对同队投失明细，不能用空记录推断。
    scored = stats["pts"] > 0
    field = "m" if scored else "a"
    expected = (stats["ft"+field], stats["fg"+field] - stats["fg3"+field], stats["fg3"+field])
    if not any(expected):
        return False
    action = " makes " if scored else " misses "
    plays = {"+1": 0, "+2": 0, "+3": 0}
    scoring_plays = set()
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", page, re.S):
        blocked = not scored and " blocks " in row
        if (action not in row and not blocked) or f"/nba/teams/{club}/" not in row:
            continue
        cells = _cells(row)
        if len(cells) != 5:
            continue
        if blocked:
            name, marker, shot = cells[3].partition(" blocks ")[2].partition("'s ")
        else:
            name, marker, shot = cells[3].partition(action)
        first, _, last = name.partition(" ")
        if not (marker and "-" in first and _slug(name) == _slug(link[2]) and short == _slug(first[0] + last)):
            continue
        raw = re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row, re.S)
        if set(re.findall(r"/nba/teams/([A-Z]+)/", raw[1])) != {club}:
            continue
        scorer = raw[3].partition(" blocks ")[2].partition("'s ")[0] if blocked else raw[3].partition(action)[0]
        scorer_ids = set(re.findall(r"/nba/players/(\d+)/", scorer))
        if scorer_ids and scorer_ids != {link[1]}:
            return False
        if not scored:
            if "free throw" in shot:
                plays["+1"] += 1
            elif shot.startswith("two point "):
                plays["+2"] += 1
            elif shot.startswith("three point "):
                plays["+3"] += 1
            else:
                return False
            continue
        if "play-item--scoring-gain" not in row or cells[2] not in plays:
            return False
        # 同一进球偶尔同时保留原记录与修订的动作文案。球员、时钟、分值和累计比分一致才去重。
        if re.fullmatch(r"\d+:\d{2}", cells[0]) and re.fullmatch(r"\d+-\d+", cells[4]):
            play = (cells[0], cells[2], cells[4])
            if play in scoring_plays:
                continue
            scoring_plays.add(play)
        plays[cells[2]] += 1
    return (plays["+1"], plays["+2"], plays["+3"]) == expected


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
    if f'/nba/teams/{_cbs_code(club)}/' not in section[:1800]:
        return []
    wanted = {_slug(name): name for name in (players or [])}
    board = _scoreboard(page, _game_code(day, away, home))
    entries = []
    seen_tables = set()
    for table in re.findall(r"<table\b[^>]*>(.*?)</table>", section, re.S):
        rows = re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, re.S)
        header = _cells(rows[0]) if rows else []
        if not header or header[0] not in ("Starters", "Bench") or header.count("MIN") != 1:
            continue
        # CBS 会重复渲染整张首发表。只合并表头、球员链接和每格内容完全一致的表。
        # 同一表内重复、不同表间互相矛盾的记录仍交给下面的姓名和编号检查。
        signature = tuple((tuple(_cells(row)), tuple(re.findall(r'/nba/players/\d+/[^/"]+/', row)))
                          for row in rows)
        if signature in seen_tables:
            continue
        seen_tables.add(signature)
        columns = _stat_columns(header)
        min_column = header.index("MIN")
        for row in rows[1:]:
            link = re.search(r'/nba/players/(\d+)/([a-zA-Z0-9-]+)/', row)
            if not link or len(link[2]) > 75:
                continue
            cells = _cells(row)
            if len(cells) != len(header):
                continue
            name = wanted.get(_slug(link[2]))
            stats = _row_stats(cells, columns) if columns else None
            if players is None:
                # 球员链接包含完整姓名，首字母和姓氏必须与行内显示相符。
                parts = link[2].strip("-").split("-")
                short = _slug(cells[0])
                if len(parts) < 2 or not short or not all(parts):
                    continue
                # RJ Barrett / R.J. Barrett 的链接可能以 rj- 或 r-j- 开头。
                if len(parts) >= 3 and len(parts[0]) == len(parts[1]) == 1:
                    parts[:2] = [parts[0] + parts[1]]
                initials = re.match(r"^([A-Z])\.?\s*([A-Z])\.?\s+", cells[0])
                double = initials and parts[0].upper() == initials[1] + initials[2]
                prefix = parts[0] if double else parts[0][0]
                if (short != _slug(prefix + "".join(parts[1:]))
                        and not _compound_match(page, board, _cbs_code(club), link, short, stats)):
                    continue
                first = parts[0].upper() if double or parts[0] == "pj" else parts[0].title()
                surname = [x.upper() if x in ("ii", "iii", "iv") else x.title() for x in parts[1:]]
                name = " ".join([first, *surname])
            if not name:
                continue
            value = cells[min_column]
            minutes_played = int(value) if value.isdigit() and 0 < int(value) <= 99 else None
            entries.append((name, link[1], minutes_played, stats))
    # 没出现在表中、分钟为零、多个同名、同人多行或 ID 互相矛盾时都不推断缺阵。
    names = {}
    ids = {}
    for name, player_id, _, _ in entries:
        names[name] = names.get(name, 0) + 1
        ids[player_id] = ids.get(player_id, 0) + 1
    result = []
    for name, player_id, minutes_played, stats in entries:
        if minutes_played is None or names[name] != 1 or ids[player_id] != 1:
            continue
        entry = dict(player=name, minutes=minutes_played, played=True)
        if stats is not None:
            entry["player_id"] = player_id
            entry["stats"] = stats
        result.append(entry)
    return result


def _download_page(url: str, timeout: float = 5) -> tuple[str | None, str]:
    """下载一次 CBS 页面并限制大小；成功返回 (None, 页面文本)，失败返回 (状态, "")。"""
    try:
        with httpx.stream("GET", url, follow_redirects=False, timeout=timeout) as response:
            if response.status_code != 200:
                return f"http_{response.status_code}", ""
            body = bytearray()
            for chunk in response.iter_bytes(65536):
                body.extend(chunk)
                if len(body) > MAX_BYTES:
                    return "too_large", ""
        return None, bytes(body).decode("utf-8", errors="replace")
    except httpx.HTTPError as exc:
        return type(exc).__name__, ""


def _live_fetch(game: dict, timeout: float = 5) -> dict:
    day, away, home = game["day"], game["away"], game["home"]
    url = box_url(day, away, home)
    result = dict(game_date=day.isoformat(), away=away, home=home, url=url, source="CBS Sports",
                  single_source=True, team=away if game["venue"] == "away" else home)
    status, page = _download_page(url, timeout)
    if status is not None:
        return dict(result, status=status)
    try:
        entries = minutes(page, **game)
    except Exception as exc:
        logger.warning("上一场球员解析失败 url=%s error=%s", url, type(exc).__name__)
        return dict(result, status="parse_error")
    return dict(result, status="matched" if entries else "unverified", players=entries,
                fetched_at=datetime.now(timezone.utc).isoformat(), **_overtime(page, day, away, home))


def _folder(game: dict) -> Path:
    return CACHE_ROOT / f"{game['day']:%Y%m%d}_{CODES[game['away']]}_{CODES[game['home']]}_{game['venue']}"


def _valid_players(players) -> bool:
    if not isinstance(players, list) or not 1 <= len(players) <= 24:
        return False
    if not all(isinstance(player, dict) and isinstance(player.get("player"), str)
               for player in players):
        return False
    if len({_slug(player["player"]) for player in players}) != len(players):
        return False
    player_ids = set()
    for player in players:
        if not (isinstance(player, dict) and player["played"] is True
                and type(player["minutes"]) is int and 0 < player["minutes"] <= 99
                and isinstance(player["player"], str)
                and re.fullmatch(r"[a-zA-Z0-9 ]{2,75}", player["player"])):
            return False
        has_id, has_stats = "player_id" in player, "stats" in player
        if has_id != has_stats:
            return False
        if has_id:
            player_id = player["player_id"]
            if (not isinstance(player_id, str) or not re.fullmatch(r"[0-9]+", player_id)
                    or player_id in player_ids or not _valid_stats(player["stats"])):
                return False
            player_ids.add(player_id)
    return True


def _valid(game: dict, result: dict, now: datetime | None = None,
           max_age: timedelta | None = timedelta(hours=24)) -> bool:
    try:
        day, away, home = game["day"], game["away"], game["home"]
        clock = datetime.now(timezone.utc) if now is None else now
        stamp = datetime.fromisoformat(result["fetched_at"])
        elapsed = clock - stamp
        if "overtime_score" in result:
            score = result["overtime_score"]
            if (not isinstance(score, list) or len(score) != 2 or score[0] == score[1]
                    or not all(type(p) is int and 0 < p < 1000 for p in score)):
                return False
        return (result["status"] == "matched" and result["game_date"] == day.isoformat()
                and result["away"] == away and result["home"] == home
                and result["team"] == game[game["venue"]] and result["single_source"] is True
                and result["source"] == "CBS Sports" and result["url"] in (
                    box_url(day, away, home), f"{ROOT}/NBA_{day:%Y%m%d}_{CODES[away]}@{CODES[home]}/")
                and elapsed >= timedelta(0) and (max_age is None or elapsed < max_age)
                and stamp.date() >= day and _valid_players(result["players"]))
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def _clean_record(result: dict) -> dict:
    record = {k: result[k] for k in ("game_date", "away", "home", "team", "source", "single_source",
                                     "status", "url", "fetched_at")}
    record["players"] = []
    if "overtime_score" in result:
        record["overtime_score"] = list(result["overtime_score"])
    for player in result["players"]:
        saved = {k: player[k] for k in ("player", "played", "minutes")}
        if "player_id" in player:
            saved["player_id"] = player["player_id"]
            saved["stats"] = {k: player["stats"][k] for k in _STAT_KEYS}
        record["players"].append(saved)
    return record


def remember(game: dict, result: dict) -> None:
    """仅保存核实过的终场出场记录，绝不保存网页、伤病状态或推演。"""
    if not _valid(game, result):
        return
    folder = _folder(game)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        record = _clean_record(result)
        with (folder / f"{uuid.uuid4().hex}.json").open("x", encoding="utf-8") as output:
            json.dump(record, output, ensure_ascii=False)
    except OSError as exc:
        logger.warning("上一场出场记录未保存 %s", type(exc).__name__)
        return
    try:
        from app.integrations import player_history
        player_history.write(record)
    except Exception as exc:  # 索引失败不改变原缓存写入结果
        logger.warning("球员历史索引未写入 %s", type(exc).__name__)


def _cache_records(game: dict, now: datetime, max_age: timedelta | None) -> list[dict]:
    records = []
    try:
        folder = _folder(game)
    except (KeyError, TypeError, AttributeError):
        return records
    for path in folder.glob("*.json"):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
            if _valid(game, row, now=now, max_age=max_age):
                records.append(_clean_record(row))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    try:
        from app.integrations import player_history
        records.extend(player_history.versions(game, now, max_age=max_age))
    except Exception as exc:  # 数据库缺失或损坏时退回原 JSON
        logger.warning("球员历史库读取失败 %s", type(exc).__name__)
    return records


def _latest_record(records: list[dict]) -> dict | None:
    groups: dict[datetime, dict[str, dict]] = {}
    for record in records:
        try:
            stamp = datetime.fromisoformat(record["fetched_at"])
            if stamp.tzinfo is None or stamp.utcoffset() is None:
                continue
            instant = stamp.astimezone(timezone.utc)
            body = {key: value for key, value in record.items() if key != "fetched_at"}
            signature = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        except (KeyError, TypeError, ValueError):
            continue
        groups.setdefault(instant, {}).setdefault(signature, record)
    if not groups:
        return None
    latest = groups[max(groups)]
    if len(latest) != 1:
        return None
    return dict(next(iter(latest.values())))


def historical(game: dict, now: datetime) -> dict | None:
    """仅读已有 JSON 与本地索引并按截止时刻取最新可信整场版本；允许超过 24 小时，不联网。"""
    return _latest_record(_cache_records(game, now, max_age=None))


def fetch(game: dict, timeout: float = 5) -> dict:
    if "players" in game:
        return _live_fetch(game, timeout)
    cached = _latest_record(_cache_records(game, datetime.now(timezone.utc), max_age=timedelta(hours=24)))
    if cached is not None:
        return dict(cached, cached=True)
    result = _live_fetch(game, timeout)
    remember(game, result)
    return result


def fetch_pair(day: date, away: str, home: str, timeout: float = 5) -> dict[str, dict]:
    """一次下载同页解析双方终场数据；只返回待校验记录，不读写缓存。"""
    url = box_url(day, away, home)

    def base(venue: str) -> dict:
        return {
            "game_date": day.isoformat(), "away": away, "home": home,
            "url": url, "source": "CBS Sports", "single_source": True,
            "team": away if venue == "away" else home,
        }

    records = {"away": base("away"), "home": base("home")}

    def failed(status: str) -> dict[str, dict]:
        return {venue: dict(record, status=status) for venue, record in records.items()}

    status, page = _download_page(url, timeout)
    if status is not None:
        return failed(status)
    fetched_at = datetime.now(timezone.utc).isoformat()
    overtime = _overtime(page, day, away, home)
    result = {}
    for venue, record in records.items():
        try:
            players = minutes(page, day, away, home, venue)
            status = "matched" if players else "unverified"
        except Exception as exc:
            logger.warning("上一场球员解析失败 url=%s venue=%s error=%s", url, venue, type(exc).__name__)
            players, status = [], "parse_error"
        result[venue] = dict(record, status=status, players=players, fetched_at=fetched_at, **overtime)
    return result
