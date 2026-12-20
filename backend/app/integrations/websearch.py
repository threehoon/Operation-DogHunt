"""受限联网：查时效事实与公开数据统计（伤病与出战状态、首发与轮换、交易签约、赛程变动、近期状态、新闻、数据统计）。

这里不抓网页正文：官方伤病页和交易页多是前端渲染，静态 HTML 里没有名单（实测 NBA 官方伤病页
只有 4.6KB 文本、没有任何球员状态），所以只调检索接口拿标题、链接与摘要，再按域名给来源等级：

- A：联盟或球队官方（nba.com 及其子域）；
- B：有署名的主流体育媒体（espn、rotowire、the athletic 等）；
- C：其它网页，只能当「待核实线索」。来源等级和本场事实核验分开。

赔率、预测、「推荐/稳胆」类站点与社交平台、论坛、视频的结果直接丢弃，不进提示：
它们最容易编出假伤病、假交易。检索失败不重试，直接把原因交给模型说明「资料未取得」。
"""

import logging
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx

from app.core.applog import event
from app.core.config import Settings

logger = logging.getLogger(__name__)

TAVILY_URL = "https://api.tavily.com/search"
BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"
# 摘要够模型判断真假，再长就挤占工具结果预算。
SNIPPET_CHARS = 600

GRADE_A = ("nba.com",)
GRADE_B = (
    "espn.com",
    "rotowire.com",
    "theathletic.com",
    "cbssports.com",
    "si.com",
    "nbcsports.com",
    "usatoday.com",
    "sports.yahoo.com",
    "sportingnews.com",
    # 公开数据统计站点；只当补充证据，不能覆盖本地快照与盘口。
    "basketball-reference.com",
    "statmuse.com",
    "teamrankings.com",
    "cleaningtheglass.com",
)
# 先用官方与署名媒体限定检索：实测同一问题，限定后返回 nba.com 官方页与 si/cbssports，
# 日期初筛通过且来自不同发布方才算够数。仍最多请求两次。
MAJOR_DOMAINS = GRADE_A + GRADE_B
MIN_MAJOR = 2
# 禁止来源：赔率与预测类、社交平台、论坛、视频、博客托管。按域名后缀匹配。
BLOCKED = (
    "oddsshark.com",
    "covers.com",
    "vegasinsider.com",
    "actionnetwork.com",
    "pickswise.com",
    "sportsbettingdime.com",
    "bettingpros.com",
    "oddschecker.com",
    "sportsbookreview.com",
    "sportsline.com",
    "reddit.com",
    "twitter.com",
    "x.com",
    "youtube.com",
    "youtu.be",
    "tiktok.com",
    "facebook.com",
    "instagram.com",
    "quora.com",
    "blogspot.com",
    "wordpress.com",
    "medium.com",
)

GRADE_LABELS = {"A": "官方", "B": "署名媒体", "C": "其它网页（待核实）"}
# 候选优先，再按来源等级和独立发布方排序。
GRADE_ORDER = {"A": 0, "B": 1, "C": 2}
NOTE = (
    "A/B 级仍须核实，C 级只能当待核实线索。evidence=candidate 仅表示日期初筛通过；"
    "其余不能当事实。第二条独立报道须与第一条不同域名、不同 publisher，转载不重复计。"
    "只引用摘要里明确写出、且日期/对象/比赛对得上的内容，"
    "标题、链接或语义相近的旧比赛都不算核实到。这些内容不是预测数字，不得写进分析卡的数值链路；"
    "不能用摘要改写原卡或本场官方报告。来源名、等级、链接和抓取时间不写进给用户的正文。"
)

_ISO_DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
_MONTHS = "January February March April May June July August September October November December".split()


def target_date(query: str) -> date | None:
    days = set(_ISO_DATE.findall(query))
    if len(days) == 1:
        try:
            return date.fromisoformat(days.pop())
        except ValueError:
            pass
    return None


def _match_day(text: str, day: date):
    name = _MONTHS[day.month - 1]
    month = rf"(?:{name}|{name[:3]}\.?)"
    english = rf"(?:{month}\s+0?{day.day}|0?{day.day}\s+{month}),?\s+{day.year}"
    # 美国月/日/年。两位年份只能对照查询给定的 20xx 年，不能从近期发布日猜年份。
    year = rf"(?:{day.year}|{day.year % 100:02})" if 2000 <= day.year < 2100 else str(day.year)
    numeric = rf"{day.year}[-/]0?{day.month}[-/]0?{day.day}|0?{day.month}/0?{day.day}/{year}"
    chinese = rf"{day.year}年0?{day.month}月0?{day.day}日"
    return re.search(rf"(?<!\w)(?:{english}|{numeric}|{chinese})(?!\d)", text, re.I | re.ASCII)


def _evidence(item: dict, day: date | None, now: datetime) -> str:
    """仅做否决性初筛。标题、链接、发布日期都不能替代正文里的比赛日期。"""
    if item["grade"] not in ("A", "B"):
        return "untrusted"
    if not day:
        return "unclear_query_date"
    published = item.get("published")
    if published:
        try:
            stamp = datetime.fromisoformat(str(published).replace("Z", "+00:00"))
            if (stamp.tzinfo and stamp > now) or (not stamp.tzinfo and stamp.date() > now.date()):
                return "future_publication"
        except ValueError:
            pass  # 非标准发布时间不能作为已核实凭据。
    if _match_day(item["snippet"], day):
        return "candidate"
    if _match_day(item.get("title", ""), day) or _match_day(item["url"], day):
        return "metadata_only"
    if re.search(r"\b20\d\d\b|\b\d{1,2}/\d{1,2}/\d\d\b", item["snippet"]):
        return "other_date_or_year"
    return "no_matching_date"


def screen_results(rows: list[dict], query: str) -> list[dict]:
    """同一个媒体的不同子域只算一家。先保留日期匹配的不同来源，再补其余线索。"""
    day, now = target_date(query), datetime.now(timezone.utc)
    marked = []
    for row in rows:
        host = _host(row["url"])
        publisher = next((d for d in MAJOR_DOMAINS if _matches(host, (d,))), host)
        evidence = _evidence(row, day, now)
        text = row["snippet"]
        # 先检查完整摘要，再围绕匹配位置截取，避免日期和原文被前面的导航挤掉。
        offset = 0
        if day and evidence == "candidate" and len(text) > SNIPPET_CHARS:
            hit = _match_day(text, day)
            offset = min(max(0, hit.start() - 180), len(text) - SNIPPET_CHARS)
        marked.append(dict(row, snippet=text[offset:offset+SNIPPET_CHARS], publisher=publisher, evidence=evidence))
    marked.sort(key=lambda r: (r["evidence"] != "candidate", GRADE_ORDER[r["grade"]]))
    first, rest, seen = [], [], set()
    for row in marked:
        if row["evidence"] == "candidate" and row["publisher"] not in seen:
            seen.add(row["publisher"])
            first.append(row)
        else:
            rest.append(row)
    return first + rest


class WebSearchError(Exception):
    """检索失败；消息直接给模型看，不要带英文堆栈。"""


def _host(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def _matches(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == item or host.endswith("." + item) for item in domains)


# 按顺序匹配，第一个命中的就是结果：禁止来源优先，其次官方、署名媒体，其余算待核实。
_LOOKUP = ((BLOCKED, None), (GRADE_A, "A"), (GRADE_B, "B"))


def _letter(host: str) -> str | None:
    for domains, letter in _LOOKUP:
        if _matches(host, domains):
            return letter
    return "C"


def grade(url: str) -> str | None:
    """来源等级；返回 None 表示这个域名不允许查（赔率、社交、论坛、视频）。"""
    host = _host(url)
    return _letter(host) if host else None


def _provider(settings: Settings) -> tuple[str, str]:
    provider = (settings.web_search_provider or "").strip().lower()
    key = settings.web_search_api_key.get_secret_value().strip()
    if not provider or not key:
        raise WebSearchError("尚未配置联网检索（后端 .env 需要 WEB_SEARCH_PROVIDER 与 WEB_SEARCH_API_KEY），本次没有查外部资料。")
    if provider not in {"tavily", "brave"}:
        raise WebSearchError(f"联网检索提供方 {provider} 不支持，只支持 tavily 与 brave。")
    return provider, key


def _payload(response: httpx.Response, name: str, path: tuple[str, ...]) -> list:
    """取响应里那条结果数组；格式不对时给出中文原因，不把英文堆栈交给模型。"""
    try:
        data = response.json()
        for step in path:
            data = data[step]
    except (ValueError, KeyError, TypeError):
        raise WebSearchError(f"联网检索返回格式不正确（{name} 没有 {'/'.join(path)} 字段）。") from None
    return data


def _tavily(client: httpx.Client, key: str, query: str, limit: int, *, major_only: bool = False) -> list[dict]:
    body = {"api_key": key, "query": query, "max_results": limit, "search_depth": "basic"} | (
        {"include_domains": list(MAJOR_DOMAINS)} if major_only else {})
    if not major_only and (day := target_date(query)) and 2000 <= day.year < 2100:
        # 第二次按目标日前后限定发稿窗口。发稿时间只帮助召回，不替代比赛日期。
        body.update(start_date=(day-timedelta(days=1)).isoformat(), end_date=(day+timedelta(days=1)).isoformat())
    response = client.post(TAVILY_URL, json=body)
    _raise_for_status(response, "Tavily")
    return _rows(_payload(response, "Tavily", ("results",)), snippet="content", published="published_date")


def _brave(client: httpx.Client, key: str, query: str, limit: int) -> list[dict]:
    response = client.get(
        BRAVE_URL,
        params={"q": query, "count": limit},
        headers={"X-Subscription-Token": key, "Accept": "application/json"},
    )
    _raise_for_status(response, "Brave")
    return _rows(_payload(response, "Brave", ("web", "results")), snippet="description", published="age")


def _rows(items: list, *, snippet: str, published: str) -> list[dict]:
    """两个提供方的字段名不同，行形状统一在这里，调用方只传字段名。"""
    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        rows.append({
            "title": item.get("title") or "",
            "url": item.get("url") or "",
            "snippet": item.get(snippet) or "",
            "published": item.get(published) or None,
        })
    return rows


def _raise_for_status(response: httpx.Response, name: str) -> None:
    if response.status_code < 400:
        return
    if response.status_code in (401, 403):
        raise WebSearchError(f"{name} 拒绝认证，请检查后端 Key 与账号权限，本次没有查到外部资料。")
    if response.status_code == 429:
        raise WebSearchError(f"{name} 额度不足或请求过于频繁，本次没有查到外部资料，请稍后重试。")
    if response.status_code >= 500:
        raise WebSearchError(f"{name} 暂时不可用（HTTP {response.status_code}），本次没有查到外部资料。")
    raise WebSearchError(f"{name} 拒绝了这次检索（HTTP {response.status_code}），请换一种问法。")


def _passes(provider: str) -> tuple[bool, ...]:
    """先限定官方与署名媒体；Tavily 支持域名限定，Brave 不支持，只查一次全网。"""
    return (True, False) if provider == "tavily" else (False,)


def _grade_rows(items: list[dict], seen: set[str]) -> tuple[list[dict], int]:
    """按域名分级、丢弃禁止来源与空摘要、按 URL 去重；返回（保留的、丢弃的条数）。"""
    results: list[dict] = []
    dropped = 0
    for item in items:
        url = str(item.get("url") or "").strip()
        snippet = str(item.get("snippet") or "").strip()
        letter = grade(url) if url else None
        # 空摘要只剩标题和链接，模型没法核对事实，容易凭标题补内容，直接丢掉。
        if letter is None or url in seen or not snippet:
            dropped += 1
            continue
        seen.add(url)
        results.append({**item, "url": url, "snippet": snippet, "domain": _host(url),
                        "grade": letter, "grade_label": GRADE_LABELS[letter]})
    return results, dropped


def _log_failure(provider: str | None, query: str, attempts: int, message: str) -> None:
    event(logger, "web.search", f"联网检索失败：{message}", level=logging.WARNING,
          provider=provider, query=query, attempts=attempts, ok=False, reason=message)


def search(settings: Settings, query: str, limit: int = 5) -> dict:
    """按配置的提供方检索；返回带来源等级的结果，被丢弃的条数一并返回给模型。"""
    try:
        provider, key = _provider(settings)
    except WebSearchError as error:
        _log_failure(None, query, 0, str(error))
        raise
    limit = max(1, min(limit, 10))
    results: list[dict] = []
    dropped = 0
    attempts = 0
    supplemental_failed = False
    seen: set[str] = set()
    try:
        with httpx.Client(timeout=settings.web_search_timeout_seconds, follow_redirects=True) as client:
            for major_only in _passes(provider):
                attempts += 1
                try:
                    items = (_tavily(client, key, query, limit, major_only=major_only)
                             if provider == "tavily" else _brave(client, key, query, limit))
                except (WebSearchError, httpx.HTTPError):
                    if not results:
                        raise
                    supplemental_failed = True
                    break
                kept, missed = _grade_rows(items, seen)
                results.extend(kept)
                dropped += missed
                if target_date(query):
                    count = len({r["publisher"] for r in screen_results(results, query)
                                 if r["evidence"] == "candidate"})
                else:
                    count = sum(row["grade"] != "C" for row in results)
                if count >= MIN_MAJOR:
                    break
    except WebSearchError as error:
        _log_failure(provider, query, attempts, str(error))
        raise
    except httpx.HTTPError as error:
        message = f"联网检索连接失败（{error.__class__.__name__}），本次没有查到外部资料。"
        _log_failure(provider, query, attempts, message)
        raise WebSearchError(message) from None
    results = screen_results(results, query)
    counts = Counter(r["evidence"] for r in results)
    event(logger, "web.search",
          f"联网检索：{provider} 请求 {attempts} 次，初筛前 {len(results)} 条，候选 {counts['candidate']} 条",
          provider=provider, query=query, attempts=attempts, kept=len(results), dropped=dropped,
          evidence_counts=dict(counts), supplemental_failed=supplemental_failed)
    return {"provider": provider, "query": query, "results": results, "dropped": dropped, "attempts": attempts,
            "supplemental_failed": supplemental_failed, "note": NOTE}
