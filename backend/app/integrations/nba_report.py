"""只读 NBA 官方赛前伤病表。固定域名、有限版本、按报告时间和美东比赛日匹配，不采集正文。"""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from io import BytesIO
from zoneinfo import ZoneInfo

import httpx
from pypdf import PdfReader

from app.services.odds.schedule import TEAM_BY_ABBR

logger = logging.getLogger(__name__)
ROOT = "https://ak-static.cms.nba.com/referee/injury"
ET = ZoneInfo("America/New_York")
MAX_BYTES = 2_000_000
STATES = {"Out", "Questionable", "Doubtful", "Probable", "Available"}
CODES = {name: code for code, name in TEAM_BY_ABBR.items()}


def editions(now: datetime) -> list[datetime]:
    """美东凌晨可能还没有当日表。优先最近一个已结束的 15 分钟档，夜间查前晚末档。"""
    local = now.astimezone(ET) - timedelta(minutes=2)
    slot = local.replace(minute=local.minute // 15 * 15, second=0, microsecond=0)
    if slot.hour < 6:
        slot = (slot - timedelta(days=1)).replace(hour=23, minute=30)
    return [at for at in (slot, slot - timedelta(minutes=15))
            if timedelta(0) <= now.astimezone(timezone.utc) - at.astimezone(timezone.utc) <= timedelta(hours=12)]


def report_url(at: datetime) -> str:
    return f"{ROOT}/Injury-Report_{at:%Y-%m-%d_%I_%M%p}.pdf"


def _rows(raw: bytes, at: datetime):
    # PDF 的理由栏会跨行，按坐标只提取日期、对阵、球队、球员、状态与未提交标记。
    pdf = PdfReader(BytesIO(raw))
    if not 1 <= len(pdf.pages) <= 40:
        raise ValueError("pages")
    for index, page in enumerate(pdf.pages, 1):
        rows = {}

        def collect(text, cm, tm, font, size):
            if text.strip():
                x, y = tm[4:6]
                cells = rows.setdefault(round(y, 1), [[] for _ in range(7)])
                col = sum(x >= cut for cut in (110, 190, 255, 415, 576, 657))
                cells[col].append((x, text.strip()))

        header = " ".join(page.extract_text(visitor_text=collect).split())
        if not header.startswith(f"Injury Report: {at:%m/%d/%y %I:%M %p} Page {index} of {len(pdf.pages)} "):
            raise ValueError("edition")
        for cells in rows.values():
            yield tuple(" ".join(word for _, word in sorted(col)) for col in cells)


def matchup(rows, date_et: str, away: str, home: str) -> dict | None:
    """只认同一比赛日下唯一的客@主段落。跨页继承日期、比赛与球队，缺列时不猜。"""
    wanted = CODES[away] + "@" + CODES[home]
    day = team = None
    result = {}
    active = False
    for date_text, _, pair, club, player, state, reason in rows:
        if club in ("Injury Report:", "Page"):
            continue
        if re.fullmatch(r"\d{2}/\d{2}/\d{4}", date_text):
            day = datetime.strptime(date_text, "%m/%d/%Y").date().isoformat()
            active = False
        if "@" in pair:
            active = day == date_et and pair == wanted
            team = None
            if active and result:
                return None
        if not active:
            continue
        if club:
            if club not in (home, away) or club in result:
                return None
            team = club
            result[club] = dict(submitted=reason != "NOT YET SUBMITTED", players=[])
        if team and not player and not state and not club and not pair and reason:
            # 理由列常常在球员下一行，甚至跨页。只在同队、同一球员的连续行上拼接。
            roster = result[team]["players"]
            if roster:
                roster[-1]["reason"] = (roster[-1].get("reason", "") + " " + reason).strip()[:220]
            continue
        if not team or not (state in STATES or "," in player):
            continue
        if state not in STATES or player.count(",") != 1 or not result[team]["submitted"]:
            return None
        last, first = (s.strip() for s in player.split(","))
        if not last or not first or len(player) > 70:
            return None
        result[team]["players"].append({"player": f"{first} {last}", "status": state, "reason": reason[:220]})
    if len(result) != 2 or any(row["submitted"] and not row["players"] for row in result.values()):
        return None
    return result


def differences(local: dict, teams: dict) -> list[dict]:
    """只对同队同名的显式状态做对照。未交表、未列名都不等于复出。"""
    changes = []
    for side in ("home", "away"):
        roster = local.get(side) or {}
        team = roster.get("team")
        current = teams.get(team) or {}
        if not current.get("submitted"):
            continue
        previous = {p["player"].casefold(): p["status"] for p in roster.get("players", [])}
        for p in current["players"]:
            old = previous.get(p["player"].casefold())
            if old and old != p["status"]:
                changes.append(dict(team=team, player=p["player"], local=old, reported=p["status"]))
    return changes


def _download(now: datetime, timeout: float) -> tuple[dict, list]:
    failures = []
    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        for at in editions(now):
            url = report_url(at)
            try:
                with client.stream("GET", url) as response:
                    if response.status_code != 200:
                        failures.append(f"http_{response.status_code}")
                        if response.status_code in (403, 404):
                            continue
                        break
                    modified = response.headers.get("last-modified")
                    if modified and parsedate_to_datetime(modified) > now:
                        failures.append("future")
                        continue
                    raw = bytearray()
                    for chunk in response.iter_bytes(65536):
                        raw.extend(chunk)
                        if len(raw) > MAX_BYTES:
                            raise ValueError("size")
                if not raw.startswith(b"%PDF-"):
                    raise ValueError("type")
                rows = list(_rows(bytes(raw), at))
                return dict(status="matched", published_at=at.isoformat(), url=url, failures=failures,
                            fetched_at=datetime.now(timezone.utc).isoformat(),
                            sha256=hashlib.sha256(raw).hexdigest()), rows
            except httpx.HTTPError as exc:
                failures.append(type(exc).__name__)
                break
            except Exception as exc:
                # 外部 PDF 损坏或版式变化时，保留本地快照，日志不带响应内容。
                logger.warning("NBA 伤病表未通过核对 %s", type(exc).__name__)
                failures.append("invalid_report")
                break
    return {"status": "unavailable", "failures": failures}, []


def _prior(rows: list, day: date, clubs: tuple[str, str]) -> list[dict]:
    """同份报告里更早场次的名单仅作补查线索，不能填入本场。"""
    result = []
    prior_day = None
    for cell, _, pair, *_ in rows:
        if re.fullmatch(r"\d{2}/\d{2}/\d{4}", cell):
            prior_day = datetime.strptime(cell, "%m/%d/%Y").date()
        if not prior_day or day - prior_day != timedelta(days=1) or pair.count("@") != 1:
            continue
        away, home = (TEAM_BY_ABBR.get(code) for code in pair.split("@"))
        if not away or not home or not set(clubs).intersection((away, home)):
            continue
        prior = matchup(rows, prior_day.isoformat(), away, home) or {}
        for team in clubs:
            if prior.get(team, {}).get("submitted"):
                result.append(dict(team=team, game_date=prior_day.isoformat(), matchup=pair,
                                   players=prior[team]["players"]))
    return result


def fetch_many(events: list[dict], now: datetime, timeout: float = 5) -> list[dict]:
    """一次下载、一遍读表。每场单独核对，未交表和未能匹配分开处理。"""
    results = []
    document = None
    for event in events:
        tip = datetime.fromisoformat(event["commence_time"].replace("Z", "+00:00"))
        home, away = event["home_team"], event["away_team"]
        if home not in CODES or away not in CODES or home == away or not now < tip <= now + timedelta(hours=36):
            results.append({"status": "outside_window"})
            continue
        if document is None:
            document = _download(now, timeout)
        meta, rows = document
        if not rows:
            results.append(meta.copy())
            continue
        day = tip.astimezone(ET).date()
        try:
            teams = matchup(rows, day.isoformat(), away, home)
            prior = _prior(rows, day, (away, home)) if teams else []
        except (ValueError, KeyError):
            teams = None
        if not teams:
            results.append(dict(status="unavailable", failures=[*meta["failures"], "no_game_or_incomplete"]))
        elif datetime.now(timezone.utc) >= tip:
            results.append({"status": "started"})
        else:
            results.append(dict(meta, game_date=day.isoformat(), matchup=CODES[away]+"@"+CODES[home],
                                teams=teams, previous_reports=prior))
    return results


def fetch(event: dict, now: datetime, timeout: float = 5) -> dict:
    return fetch_many([event], now, timeout)[0]
