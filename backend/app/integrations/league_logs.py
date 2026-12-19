"""公开逐场统计研究。显式运行才联网，不注册到日常取数或改写 DunkAPI 快照。"""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import httpx

from app.services.odds.schedule import TEAM_BY_ABBR

ROOT = "https://basketball-data.billmill.org/nba/stats"
FIELDS = ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "reb", "ast", "tov", "pts")
COLUMNS = {
    "team_seasons": ("season", "team_id", "nba_abbrev", "is_nba"),
    "team_game_logs": ("season", "team_id", "game_id", "opp_team_id", "game_date", "win", "plus_minus", *FIELDS),
}


def decode(data: bytes, dataset: str) -> list[dict]:
    # 仅研究路径加载 Parquet 依赖，禁止解析对象或远端查询。
    import pyarrow as pa
    import pyarrow.parquet as pq

    if not 8 <= len(data) <= 8_000_000 or data[:4] != b"PAR1" or data[-4:] != b"PAR1":
        raise ValueError("统计文件格式或大小不符")
    file = pq.ParquetFile(pa.BufferReader(data), arrow_extensions_enabled=False,
                          thrift_string_size_limit=1_000_000, thrift_container_size_limit=10_000)
    if not 1 <= file.metadata.num_rows <= (100 if dataset == "team_seasons" else 4000):
        raise ValueError("单季记录条数越界")
    if sum(file.metadata.row_group(i).total_byte_size for i in range(file.num_row_groups)) > 32_000_000:
        raise ValueError("统计表解压体积过大")
    if not set(COLUMNS[dataset]).issubset(file.schema_arrow.names):
        raise ValueError("统计字段缺失")
    return file.read(columns=COLUMNS[dataset], use_threads=False).to_pylist()


def download(year: int) -> tuple[dict, dict]:
    """固定两个公开数据文件，不传问题、凭据或比赛记录。"""
    if not 2000 <= year <= 2099:
        raise ValueError("赛季应为结束年份")
    tables, sources = {}, {}
    with httpx.Client(timeout=15, follow_redirects=False) as client:
        for dataset in COLUMNS:
            url = f"{ROOT}/{dataset}/season={year}/data.parquet"
            with client.stream("GET", url) as response:
                response.raise_for_status()
                chunks = bytearray()
                for chunk in response.iter_bytes(65536):
                    chunks.extend(chunk)
                    if len(chunks) > 8_000_000:
                        raise ValueError("统计文件过大")
                now = datetime.now(timezone.utc)
                modified = parsedate_to_datetime(response.headers.get("last-modified", ""))
                if modified.tzinfo is None:
                    raise ValueError("统计文件更新时间缺少时区")
                if modified > now + timedelta(minutes=1):
                    raise ValueError("统计文件更新时间在未来")
                if dataset == "team_game_logs" and now - modified > timedelta(hours=36):
                    raise ValueError("公开逐场文件超过 36 小时没有更新")
                sources[dataset] = dict(url=url, modified=modified.isoformat(), fetched_at=now.isoformat(),
                                        sha256=hashlib.sha256(chunks).hexdigest())
                tables[dataset] = decode(bytes(chunks), dataset)
    return tables, sources


def _valid_counts(r: dict) -> bool:
    return (all(type(r[k]) is int and 0 <= r[k] <= 300 for k in FIELDS)
            and type(r["win"]) is bool and type(r["plus_minus"]) is int
            and r["fg3m"] <= r["fgm"] <= r["fga"] and r["fg3m"] <= r["fg3a"] <= r["fga"]
            and r["ftm"] <= r["fta"] and r["pts"] == 2*r["fgm"] + r["fg3m"] + r["ftm"] > 0
            and r["reb"] == r["oreb"] + r["dreb"])


def _possessions(r: Counter) -> float:
    return r["fga"] - r["oreb"] + r["tov"] + 0.44*r["fta"]


def _metrics(team: Counter, opp: Counter) -> dict:
    n = team["games"]
    poss = (_possessions(team) + _possessions(opp)) / 2
    boards = team["oreb"] + opp["dreb"]
    if min(n, poss, team["fga"], opp["fga"], boards) <= 0:
        raise ValueError("效率计算分母无效")
    # 项目使用每场的估算回合（包含加时），不混用网站公布的每 48 分钟节奏。
    fields = dict(pts=team["pts"]/n, opp_pts=opp["pts"]/n, pace=poss/n,
                  off_rating=100*team["pts"]/poss, def_rating=100*opp["pts"]/poss,
                  net_rating=100*(team["pts"]-opp["pts"])/poss,
                  ast=team["ast"]/n, reb=team["reb"]/n, tov=team["tov"]/n,
                  efg_pct=100*(team["fgm"] + 0.5*team["fg3m"])/team["fga"],
                  opp_efg_pct=100*(opp["fgm"] + 0.5*opp["fg3m"])/opp["fga"],
                  tov_pct=100*team["tov"]/poss, oreb_pct=100*team["oreb"]/boards,
                  ft_rate=100*team["fta"]/team["fga"], three_rate=100*team["fg3a"]/team["fga"])
    if not all(math.isfinite(v) for v in fields.values()):
        raise ValueError("效率统计无效")
    return dict(games=n, wins=team["wins"], losses=n-team["wins"],
                **{k: round(v, 1) for k, v in fields.items()})


def aggregate(tables: dict, year: int, before: date, *, expected: list[dict] | None = None) -> dict:
    """只取指定美东日期之前的常规赛。按比赛编号配对，用同一场的另一行生成对手数据。"""
    if not date(year-1, 8, 1) < before <= date(year, 8, 1):
        raise ValueError("截止日期不属于该赛季")
    clubs = {}
    for row in tables["team_seasons"]:
        if row["is_nba"] is not True:
            continue
        if row["season"] != year or row["team_id"] in clubs or row["nba_abbrev"] not in TEAM_BY_ABBR:
            raise ValueError("球队代码或赛季不符")
        clubs[row["team_id"]] = TEAM_BY_ABBR[row["nba_abbrev"]]
    if len(clubs) != 30 or set(clubs.values()) != set(TEAM_BY_ABBR.values()):
        raise ValueError("需要联盟 30 支不同球队")
    pairs = defaultdict(list)
    for row in tables["team_game_logs"]:
        gid, day = row["game_id"], row["game_date"]
        if row["season"] != year or not re.fullmatch(r"\d{10}", gid) or type(day) is not date:
            raise ValueError("比赛日期、编号或赛季不符")
        if not gid.startswith("002") or day >= before:
            continue  # 001 季前赛、006 杯赛决赛等不进入常规赛
        if (day < date(year-1, 8, 1) or gid[3:5] != str(year-1)[-2:]
                or row["team_id"] not in clubs or not _valid_counts(row)):
            raise ValueError("常规赛技术统计不完整或比分不符")
        pairs[gid].append(row)
    own, against, scores, dates = defaultdict(Counter), defaultdict(Counter), {}, []
    for pair in pairs.values():
        if len(pair) != 2:
            raise ValueError("同场必须有且仅有两行")
        l, r = pair
        day = l["game_date"]
        key = (day.isoformat(), frozenset(clubs[x["team_id"]] for x in pair))
        if day != r["game_date"] or len(key[1]) != 2 or key in scores:
            raise ValueError("同场球队、比赛日期冲突或重复")
        dates.append(day)
        scores[key] = {}
        for x, y in ((l, r), (r, l)):
            margin = x["pts"] - y["pts"]
            if (x["opp_team_id"] != y["team_id"] or not margin or x["plus_minus"] != margin
                    or x["win"] != (margin > 0)):
                raise ValueError("球队、胜负或分差不符")
            name = clubs[x["team_id"]]
            scores[key][name] = x["pts"]
            own[name].update({k: x[k] for k in FIELDS})
            against[name].update({k: y[k] for k in FIELDS})
            own[name].update(games=1, wins=int(x["win"]))
    if len(own) != 30:
        raise ValueError("球队比赛覆盖不完整")
    checked = set()
    for game in expected or []:
        if game["date"] >= before.isoformat() or not game["status"].startswith("Final"):
            continue
        score = {game[k]: game[k+"_score"] for k in ("home", "away")}
        key = (game["date"], frozenset(score))
        if scores.get(key) != score:
            raise ValueError("与已知常规赛终场覆盖或比分不符")
        checked.add(key)
    return dict(teams={k: _metrics(v, against[k]) for k, v in own.items()}, season=year,
                provider="nba_data / NBA team game logs", season_type="regular", games=len(pairs),
                through=max(dates).isoformat(), before=before.isoformat(), checked=len(checked))


def compare(public: dict, baseline: dict | None) -> dict:
    """只对场次、胜负相同的队算差值，无法确定两份快照实际涵盖的比赛完全相同。"""
    if not baseline or any(baseline.get(k) != public[k] for k in ("season", "season_type")):
        return {"status": "no_matching_baseline"}
    excluded, differences, score_warnings = {}, {}, []
    for name, team in public["teams"].items():
        old = baseline["teams"].get(name) or {}
        if any(team[k] != old.get(k) for k in ("games", "wins", "losses")):
            excluded[name] = {"public_games": team["games"], "baseline_games": old.get("games")}
            continue
        differences[name] = {k: round(v-old[k], 1) for k, v in team.items()
                             if type(old.get(k)) in (int, float) and math.isfinite(old[k])}
        # 同战绩也可能是不同的比赛（例如杯赛决赛与次日常规赛）。保留原差值，不筛掉异常。
        if any(abs(differences[name].get(k, math.inf)) > 0.1 for k in ("pts", "opp_pts")):
            score_warnings.append(name)
    return dict(status="compared", baseline_at=baseline["fetched_at"], excluded=excluded,
                same_record=len(differences), score_warnings=score_warnings, public_minus_baseline=differences)


def snapshot(tables: dict, sources: dict, year: int, before: date, *, expected=None) -> dict:
    fetched = sources["team_game_logs"]["fetched_at"]
    if before > datetime.fromisoformat(fetched).astimezone(ZoneInfo("America/New_York")).date():
        raise ValueError("只比较已过完的美东比赛日")
    result = aggregate(tables, year, before, expected=expected)
    return dict(result, sources=sources, fetched_at=fetched,
                capture_completed_at=datetime.now(timezone.utc).isoformat())


def main() -> None:
    import argparse
    import json
    from app.services.odds.team_stats import load_team_stats

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", required=True, action="store_true", help="联网读取两份公开表")
    parser.add_argument("--season-end", required=True, type=int)
    parser.add_argument("--before", required=True, type=date.fromisoformat, help="美东日期，不含当天")
    args = parser.parse_args()
    year = args.season_end
    if not 2000 <= year <= 2099 or not date(year-1, 8, 1) < args.before <= date(year, 8, 1):
        parser.error("截止日期不属于该赛季")
    if args.before > datetime.now(ZoneInfo("America/New_York")).date():
        parser.error("只比较已过完的美东比赛日")
    tables, sources = download(args.season_end)
    public = snapshot(tables, sources, args.season_end, args.before)
    print(json.dumps(dict(public=public, comparison=compare(public, load_team_stats())), ensure_ascii=False))


if __name__ == "__main__":
    main()
