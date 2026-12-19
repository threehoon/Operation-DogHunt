"""Read-only selector for the pregame NBA knowledge routes.

Only ``catalog.json``'s ``independent_routes`` are used.  Every selected
entry is checked before any text is returned; a malformed route fails as a
whole with ``ValueError`` instead of loading a partial route.  Markdown links
inside an entry are never followed and no file outside the knowledge root is
read.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path, PurePosixPath
from typing import Any

FORMAT = "doghunt-knowledge-0.2"
SCOPE = "nba-regular-season-pregame-full-game"
MAX_ROUTE_CHARS = 20_000
DEFAULT_ROOT = Path(__file__).resolve().parents[4] / "docs" / "knowledge"

VALID_MARKETS = frozenset({"spread", "total"})
PATH_ROOTS = frozenset({"foundations", "data", "analysis", "forecast", "decision", "review"})
PRE_BY_MARKET = {"total": "PRE-01", "spread": "PRE-02"}
COMMON_IDS = frozenset({"BAS-01", "BAS-02", "DAT-01", "ANA-01", "ANA-02", "ANA-03", "ANA-04"})
OPTIONAL_IDS = frozenset({"ANA-05", "ANA-06", "ANA-07", "ANA-08"})
DECISION_ID = "DEC-02"
ALLOWED_KINDS = frozenset({"definition", "evidence", "method", "forecast", "decision", "review", "case"})
PREGAME_KINDS = ALLOWED_KINDS - {"review", "case"}
ALLOWED_STATUSES = frozenset({"draft", "reviewed"})
REQUIRED_SECTIONS = (
    "要回答的问题",
    "所需证据",
    "怎么分析",
    "什么会推翻判断",
    "缺数据怎么办",
    "交给下一步",
    "依据",
)
HEADER_KEYS = frozenset({"id", "version", "status", "kind", "markets"})
OPTIONAL_TOPIC_NAMES = {
    "ANA-05": frozenset({"player_role", "rotation_change"}),
    "ANA-06": frozenset({"tactical_matchup", "coaching_change"}),
    "ANA-07": frozenset({"competition_context", "motivation_claim"}),
    "ANA-08": frozenset({"head_to_head", "similar_games"}),
}
KNOWN_TOPICS = frozenset().union(*OPTIONAL_TOPIC_NAMES.values())

_ID_RE = re.compile(r"^[A-Z]{3}-\d{2}$")
_SECTION_RE = re.compile(r"^##\s+(.+?)\s*$")
_RETURN_LINK_RE = re.compile(r"\[返回知识库\]\([^)]*\)")
_QUOTED_VERSION_RE = re.compile(r'^"\d+\.\d+"$')
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def _fail(message: str) -> None:
    raise ValueError(message)


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            _fail(f"目录清单包含重复键：{key}")
        value[key] = item
    return value


def _relative_parts(rel: object, *, suffix: str) -> tuple[str, ...]:
    if not isinstance(rel, str) or not rel:
        _fail("条目路径必须是非空字符串")
    if "\\" in rel or ":" in rel or rel.startswith("/"):
        _fail("条目路径必须是库内 POSIX 相对路径")
    if "\x00" in rel:
        _fail("条目路径包含非法字符")
    pure = PurePosixPath(rel)
    if pure.is_absolute() or str(pure) != rel or not pure.parts:
        _fail("条目路径未规范化为库内相对路径")
    if any(part in ("", ".", "..") for part in pure.parts):
        _fail("条目路径不得包含相对跳转")
    if pure.suffix != suffix:
        _fail(f"条目路径必须以 {suffix} 结尾")
    if suffix == ".md" and pure.parts[0] not in PATH_ROOTS:
        _fail("条目路径不在允许的知识分类目录内")
    return pure.parts


def _checked_path(root: Path, rel: object, *, suffix: str) -> Path:
    parts = _relative_parts(rel, suffix=suffix)
    current = root
    try:
        root_stat = current.lstat()
    except OSError as exc:
        raise ValueError("知识库根目录不存在") from exc
    if stat.S_ISLNK(root_stat.st_mode) or not stat.S_ISDIR(root_stat.st_mode):
        _fail("知识库根目录必须是真实目录")
    for part in parts:
        current = current / part
        try:
            info = current.lstat()
        except OSError as exc:
            raise ValueError(f"知识文件不存在：{'/'.join(parts)}") from exc
        if stat.S_ISLNK(info.st_mode):
            _fail(f"知识路径不得经过符号链接：{'/'.join(parts)}")
    try:
        info = current.lstat()
    except OSError as exc:  # pragma: no cover - already checked above
        raise ValueError(f"知识文件不存在：{'/'.join(parts)}") from exc
    if not stat.S_ISREG(info.st_mode):
        _fail(f"知识路径必须是普通文件：{'/'.join(parts)}")
    return current


def _read_regular(root: Path, rel: object, *, suffix: str) -> bytes:
    path = _checked_path(root, rel, suffix=suffix)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise ValueError(f"无法读取知识文件：{path.name}") from exc
    try:
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                _fail(f"知识路径必须是普通文件：{path.name}")
            raw = handle.read(128 * 1024 + 1)
            if len(raw) > 128 * 1024:
                _fail(f"知识文件超过 128 KiB：{path.name}")
            return raw
    except OSError as exc:
        raise ValueError(f"无法读取知识文件：{path.name}") from exc


def _load_catalog(root: Path) -> dict[str, Any]:
    raw = _read_regular(root, "catalog.json", suffix=".json")
    try:
        text = raw.decode("utf-8")
        catalog = json.loads(text, object_pairs_hook=_no_duplicate_keys)
    except UnicodeDecodeError as exc:
        raise ValueError("目录清单不是有效 UTF-8") from exc
    except json.JSONDecodeError as exc:
        raise ValueError("目录清单不是有效 JSON") from exc
    if not isinstance(catalog, dict):
        _fail("目录清单必须是 JSON 对象")
    if catalog.get("format") != FORMAT:
        _fail(f"不支持的目录版本：{catalog.get('format')!r}")
    if catalog.get("scope") != SCOPE:
        _fail(f"不支持的适用范围：{catalog.get('scope')!r}")
    if catalog.get("published") != []:
        _fail("当前加载器只接受空的 published 清单")

    entries = catalog.get("entries")
    if not isinstance(entries, dict) or not entries:
        _fail("目录清单缺少 entries")
    seen_paths: set[str] = set()
    for entry_id, rel in entries.items():
        if not isinstance(entry_id, str) or not _ID_RE.fullmatch(entry_id):
            _fail("目录清单包含非法编号")
        if not isinstance(rel, str):
            _fail(f"条目路径必须是字符串：{entry_id}")
        _relative_parts(rel, suffix=".md")
        if rel in seen_paths:
            _fail(f"目录清单存在编号冲突：{rel}")
        seen_paths.add(rel)

    routes = catalog.get("independent_routes")
    if not isinstance(routes, dict):
        _fail("目录清单缺少 independent_routes")

    optional_topics = catalog.get("optional_topics")
    if not isinstance(optional_topics, dict):
        _fail("目录清单缺少 optional_topics")
    if set(optional_topics) != OPTIONAL_IDS:
        _fail("optional_topics 的编号必须恰为 ANA-05 至 ANA-08")
    for entry_id, values in optional_topics.items():
        if entry_id not in entries:
            _fail(f"optional_topics 引用未登记编号：{entry_id}")
        if not isinstance(values, list) or not values:
            _fail(f"optional_topics 的专题列表无效：{entry_id}")
        seen_topics: set[str] = set()
        for value in values:
            if (
                not isinstance(value, str)
                or value not in KNOWN_TOPICS
                or value not in OPTIONAL_TOPIC_NAMES.get(entry_id, frozenset())
            ):
                _fail(f"optional_topics 的 topic 无效：{entry_id}")
            if value in seen_topics:
                _fail(f"optional_topics 的 topic 重复：{entry_id}")
            seen_topics.add(value)

    review_only = catalog.get("review_only")
    if not isinstance(review_only, list):
        _fail("目录清单缺少 review_only")
    if len(set(map(repr, review_only))) != len(review_only):
        _fail("review_only 含有重复编号")
    for entry_id in review_only:
        if not isinstance(entry_id, str) or entry_id not in entries:
            _fail("review_only 引用不存在的编号")
        if entry_id.split("-", 1)[0] not in {"REV", "CAS"} and PurePosixPath(
            entries[entry_id]
        ).parts[:1] != ("review",):
            _fail(f"review_only 含有非复盘编号：{entry_id}")
    return catalog


def _topics_set(topics: object, optional_topics: dict[str, list[str]]) -> set[str]:
    if not isinstance(topics, (tuple, list)):
        _fail("topics 必须是字符串元组")
    known = {topic for values in optional_topics.values() for topic in values}
    selected: set[str] = set()
    for topic in topics:
        if not isinstance(topic, str) or topic not in known:
            _fail(f"未知专题：{topic!r}")
        selected.add(topic)
    return selected


def _select_route_ids(
    catalog: dict[str, Any], market: str, topics: object
) -> list[str]:
    if not isinstance(market, str) or market not in PRE_BY_MARKET:
        _fail(f"不支持的玩法：{market!r}")
    routes = catalog["independent_routes"]
    if market not in routes:
        _fail(f"independent_routes 缺少玩法路线：{market}")
    route = routes[market]
    if not isinstance(route, list) or not route:
        _fail(f"路线必须是非空列表：{market}")

    entries: dict[str, str] = catalog["entries"]
    review_only = set(catalog["review_only"])
    seen: set[str] = set()
    for entry_id in route:
        if not isinstance(entry_id, str):
            _fail("路线编号必须是字符串")
        if entry_id in seen:
            _fail(f"路线包含重复编号：{entry_id}")
        seen.add(entry_id)
        if entry_id not in entries:
            _fail(f"路线引用未登记编号：{entry_id}")
        rel_parts = PurePosixPath(entries[entry_id]).parts
        if entry_id in review_only or rel_parts[:1] == ("review",):
            _fail(f"赛前路线不得包含复盘条目：{entry_id}")

    pre_id = PRE_BY_MARKET[market]
    required = COMMON_IDS | {pre_id, DECISION_ID}
    missing = sorted(required - seen)
    if missing:
        _fail(f"路线缺少必选条目：{', '.join(missing)}")
    if route[-1] != DECISION_ID:
        _fail(f"DEC-02 必须是路线末尾：{market}")

    other_pre = PRE_BY_MARKET["spread" if market == "total" else "total"]
    if other_pre in seen:
        _fail(f"路线包含另一玩法的预测卡：{other_pre}")
    allowed = COMMON_IDS | OPTIONAL_IDS | {pre_id, DECISION_ID}
    extra = sorted(seen - allowed)
    if extra:
        _fail(f"路线包含不允许的条目：{', '.join(extra)}")

    selected_topics = _topics_set(topics, catalog["optional_topics"])
    optional_topics: dict[str, list[str]] = catalog["optional_topics"]
    triggered: set[str] = set()
    for entry_id in OPTIONAL_IDS:
        if selected_topics & set(optional_topics.get(entry_id, ())):
            triggered.add(entry_id)
    missing_optional = sorted(triggered - seen)
    if missing_optional:
        _fail(f"路线缺少所选专题条目：{', '.join(missing_optional)}")

    return [
        entry_id
        for entry_id in route
        if entry_id in COMMON_IDS
        or entry_id in triggered
        or entry_id == pre_id
        or entry_id == DECISION_ID
    ]


def _parse_header(lines: list[str]) -> dict[str, str]:
    header: dict[str, str] = {}
    for line in lines:
        if not line.strip():
            continue
        if line[:1].isspace() or ":" not in line:
            _fail("条目头格式无效")
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if not key or key not in HEADER_KEYS:
            _fail(f"条目头包含未知字段：{key!r}")
        if key in header:
            _fail(f"条目头字段重复：{key}")
        if not value:
            _fail(f"条目头字段为空：{key}")
        header[key] = value
    missing = sorted(HEADER_KEYS - header.keys())
    if missing:
        _fail(f"条目头缺少字段：{', '.join(missing)}")

    if not _ID_RE.fullmatch(header["id"]):
        _fail(f"条目头编号无效：{header['id']!r}")
    if not _QUOTED_VERSION_RE.fullmatch(header["version"]):
        _fail("版本必须是双引号包裹的主次版本号，例如 \"0.1\"")
    if header["status"] not in ALLOWED_STATUSES:
        _fail(f"条目不处于可加载状态：{header['status']!r}")
    if header["kind"] not in ALLOWED_KINDS:
        _fail(f"条目类型无效：{header['kind']!r}")
    if header["kind"] not in PREGAME_KINDS:
        _fail("赛前路线不得加载复盘或案例类型条目")
    return header


def _parse_markets(value: str) -> list[str]:
    if not (value.startswith("[") and value.endswith("]")):
        _fail("markets 必须是行内列表")
    inner = value[1:-1].strip()
    if not inner:
        _fail("markets 不得为空")
    markets: list[str] = []
    for item in inner.split(","):
        name = item.strip()
        if not name or name not in VALID_MARKETS:
            _fail(f"markets 包含未知玩法：{name!r}")
        if name in markets:
            _fail(f"markets 包含重复玩法：{name}")
        markets.append(name)
    return markets


def _expected_kinds(entry_id: str) -> frozenset[str]:
    if entry_id.startswith("PRE-"):
        return frozenset({"forecast"})
    if entry_id.startswith("DEC-"):
        return frozenset({"decision"})
    if entry_id.startswith("ANA-"):
        return frozenset({"method"})
    if entry_id.startswith("DAT-"):
        return frozenset({"evidence"})
    if entry_id.startswith("BAS-"):
        return frozenset({"definition", "method"})
    return frozenset()


def _headings(body_lines: list[str]) -> list[tuple[int, int, str]]:
    """Return (line index, level, title) for ATX headings outside fences."""
    headings: list[tuple[int, int, str]] = []
    fence_char: str | None = None
    fence_len = 0
    for index, line in enumerate(body_lines):
        fence = _FENCE_RE.match(line)
        if fence:
            marker, info = fence.groups()
            if fence_char is None:
                if not (marker[0] == "`" and "`" in info):
                    fence_char = marker[0]
                    fence_len = len(marker)
                    continue
            elif (
                marker[0] == fence_char
                and len(marker) >= fence_len
                and not info.strip()
            ):
                fence_char = None
                continue
            else:
                continue
        if fence_char is not None:
            continue
        match = re.match(r"^(#{1,6})[ \t]+(.+?)\s*$", line)
        if match:
            headings.append((index, len(match.group(1)), match.group(2)))
    return headings


def _validate_sections(body_lines: list[str]) -> dict[str, int]:
    headings = _headings(body_lines)
    h1 = [title for _, level, title in headings if level == 1]
    if len(h1) != 1 or not h1[0].strip():
        _fail("正文必须恰有一个非空一级标题")

    positions: dict[str, int] = {}
    for index, level, title in headings:
        if level != 2:
            continue
        name = title.strip()
        if name in REQUIRED_SECTIONS:
            if name in positions:
                _fail(f"必需章节重复：{name}")
            positions[name] = index
    missing = [name for name in REQUIRED_SECTIONS if name not in positions]
    if missing:
        _fail(f"缺少必需章节：{', '.join(missing)}")

    section_boundaries = [index for index, level, _ in headings if level <= 2]
    for name, start in positions.items():
        later = [index for index in section_boundaries if index > start]
        end = later[0] if later else len(body_lines)
        content = "\n".join(body_lines[start + 1 : end])
        if not content.strip():
            _fail(f"必需章节为空：{name}")
    return positions


def _strip_body(body_lines: list[str], positions: dict[str, int]) -> str:
    start = positions["依据"]
    later = [
        index
        for index, level, _ in _headings(body_lines)
        if index > start and level <= 2
    ]
    end = later[0] if later else len(body_lines)
    kept = body_lines[:start] + body_lines[end:]

    cleaned: list[str] = []
    for line in kept:
        if "[返回知识库](" in line:
            line = _RETURN_LINK_RE.sub("", line)
            if not line.replace("·", "").replace("|", "").strip():
                continue
            line = line.rstrip()
        cleaned.append(line)
    text = "\n".join(cleaned).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    if not text:
        _fail("条目正文为空")
    return text


def _load_entry(root: Path, entry_id: str, rel: str, market: str) -> dict[str, Any]:
    raw = _read_regular(root, rel, suffix=".md")
    digest = hashlib.sha256(raw).hexdigest()
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"条目不是有效 UTF-8：{entry_id}") from exc
    if "\x00" in content:
        _fail(f"条目包含非法字符：{entry_id}")
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    lines = content.split("\n")
    if not lines or lines[0] != "---":
        _fail(f"条目缺少条目头：{entry_id}")
    try:
        closing = next(index for index in range(1, len(lines)) if lines[index] == "---")
    except StopIteration as exc:
        raise ValueError(f"条目头未闭合：{entry_id}") from exc
    header = _parse_header(lines[1:closing])
    if header["id"] != entry_id:
        _fail(f"条目编号与目录不一致：{header['id']} != {entry_id}")
    expected_kinds = _expected_kinds(entry_id)
    if expected_kinds and header["kind"] not in expected_kinds:
        _fail(f"条目类型与编号不一致：{entry_id}")
    markets = _parse_markets(header["markets"])
    if market not in markets:
        _fail(f"条目不适用于所选玩法：{entry_id}")
    if entry_id == "PRE-01" and markets != ["total"]:
        _fail("PRE-01 只能适用于 total")
    if entry_id == "PRE-02" and markets != ["spread"]:
        _fail("PRE-02 只能适用于 spread")

    body_lines = lines[closing + 1 :]
    positions = _validate_sections(body_lines)
    text = _strip_body(body_lines, positions)
    version = header["version"][1:-1]
    return {"id": entry_id, "version": version, "sha256": digest, "text": text}


def load_route(
    market: str,
    topics: tuple[str, ...] = (),
    *,
    root: Path = DEFAULT_ROOT,
) -> list[dict]:
    """Load the selected pregame knowledge route in catalog order.

    Only ``independent_routes[market]`` is read.  Common required entries,
    the matching forecast entry (PRE-01 for total, PRE-02 for spread) and
    DEC-02 (last) are mandatory.  ANA-05..08 are loaded only when one of
    their ``optional_topics`` intersects ``topics``.  Draft and reviewed
    entries are accepted; review/case entries, retired entries, path or
    symlink escapes, header/section mismatches and routes over
    ``MAX_ROUTE_CHARS`` raise ``ValueError``.
    """
    root = Path(root)
    catalog = _load_catalog(root)
    load_ids = _select_route_ids(catalog, market, topics)
    entries: dict[str, str] = catalog["entries"]
    result: list[dict] = []
    total_chars = 0
    for entry_id in load_ids:
        item = _load_entry(root, entry_id, entries[entry_id], market)
        total_chars += len(item["text"])
        if total_chars > MAX_ROUTE_CHARS:
            _fail(f"知识路线正文超出预算：{total_chars} > {MAX_ROUTE_CHARS}")
        result.append(item)
    return result
