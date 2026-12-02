"""受限联网：只用来查四类时效事实（伤病与出战状态、首发与轮换、交易签约、赛程变动）。

这里不抓网页正文：官方伤病页和交易页多是前端渲染，静态 HTML 里没有名单（实测 NBA 官方伤病页
只有 4.6KB 文本、没有任何球员状态），所以只调检索接口拿标题、链接与摘要，再按域名给来源等级：

- A：联盟或球队官方（nba.com 及其子域）；
- B：有署名的主流体育媒体（espn、rotowire、the athletic 等）；
- C：其它网页，只能当「待核实线索」，要有第二条独立来源才能升 B。

赔率、预测、「推荐/稳胆」类站点与社交平台、论坛、视频的结果直接丢弃，不进提示：
它们最容易编出假伤病、假交易。检索失败不重试，直接把原因交给模型说明「资料未取得」。
"""

import logging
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
)
# 先用官方与署名媒体限定检索：实测同一问题，限定后返回 nba.com 官方页与 si/cbssports，
# 不限定则全是聚合站与自媒体（只能算 C 级），所以官方/媒体凑够 MIN_MAJOR 条就不再补全网检索。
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
    """按域名分级、丢弃禁止来源、按 URL 去重；返回（保留的、丢弃的条数）。"""
    results: list[dict] = []
    dropped = 0
    for item in items:
        letter = grade(item["url"])
        if letter is None or not item["url"] or item["url"] in seen:
            dropped += 1
            continue
        seen.add(item["url"])
        results.append({**item, "snippet": item["snippet"][:SNIPPET_CHARS], "grade": letter,
                        "grade_label": GRADE_LABELS[letter]})
    return results, dropped


def search(settings: Settings, query: str, limit: int = 5) -> dict:
    """按配置的提供方检索；返回带来源等级的结果，被丢弃的条数一并返回给模型。"""
    provider, key = _provider(settings)
    limit = max(1, min(limit, 10))
    results: list[dict] = []
    dropped = 0
    attempts = 0
    seen: set[str] = set()
    try:
        with httpx.Client(timeout=settings.web_search_timeout_seconds, follow_redirects=True) as client:
            for major_only in _passes(provider):
                attempts += 1
                items = (_tavily(client, key, query, limit, major_only=major_only)
                         if provider == "tavily" else _brave(client, key, query, limit))
                kept, missed = _grade_rows(items, seen)
                results.extend(kept)
                dropped += missed
                if len([row for row in results if row["grade"] != "C"]) >= MIN_MAJOR:
                    break
    except httpx.HTTPError as error:
        raise WebSearchError(f"联网检索连接失败（{error.__class__.__name__}），本次没有查到外部资料。") from None
    event(logger, "web.search",
          f"联网检索：{provider} 检索 {attempts} 次，可用 {len(results)} 条，丢弃 {dropped} 条",
          provider=provider, query=query, attempts=attempts, kept=len(results), dropped=dropped)
    return {"provider": provider, "query": query, "results": results, "dropped": dropped, "attempts": attempts,
            "note": "A 级可直接引用；B 级可作补充，与 A 冲突时以 A 为准；C 级只能当待核实线索，需第二条独立来源。这些内容不是预测数字，不得写进分析卡的数值链路。"}
