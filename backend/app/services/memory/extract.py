"""Extract and validate bounded memory candidates; never log model or user text."""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache

from app.core.config import BACKEND_ROOT, Settings
from app.integrations.llm import request_model
from app.models.memory import BLOCK_KINDS, DEFAULT_SCOPE_LABEL
from app.schemas.chat import ChatMessage, TokenUsage
from app.services.memory.parents import PARENT_CATALOG, is_known_parent_key
from app.services.memory.secrets import contains_secret

PROMPT_VERSION = "extract_v1"
MAX_MEMORIES = 3
MAX_TITLE = 40
MAX_BODY = 300
MAX_INPUT_CHARS = 12000
_EVENT_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_FIELDS = {"parent_key", "title", "body", "kind", "scope_kind", "expires_in_days"}


class InvalidExtraction(ValueError):
    """The upstream response does not contain the requested JSON envelope."""


@dataclass(frozen=True)
class MemoryTurn:
    trace_id: str
    question: str
    answer: str
    event_id: str | None = None
    event_label: str | None = None


@dataclass(frozen=True)
class Candidate:
    parent_key: str
    title: str
    body: str
    kind: str
    scope_kind: str
    event_id: str | None
    scope_label: str
    days: int | None

    @property
    def status(self) -> str:
        return "active" if (self.kind == "explicit" or self.event_id and self.kind != "inferred") else "candidate"

    def expiry(self, now: datetime) -> datetime | None:
        return now + timedelta(days=self.days) if self.days is not None else None


@dataclass(frozen=True)
class Extraction:
    candidates: tuple[Candidate, ...] = ()
    rejected: int = 0
    usage: TokenUsage | None = None


def clean_content(title: str, body: str) -> tuple[str, str]:
    """Shared limits for model candidates and manual edits."""
    title, body = title.strip(), body.strip()
    if not (1 <= len(title) <= MAX_TITLE and 1 <= len(body) <= MAX_BODY):
        raise ValueError("标题须为 1–40 字，正文须为 1–300 字。")
    if "\x00" in title + body or contains_secret(title) or contains_secret(body):
        raise ValueError("记忆不允许包含凭证或无效字符。")
    return title, body


def _candidate(raw: object, turn: MemoryTurn) -> Candidate:
    if not isinstance(raw, dict) or raw.keys() != _FIELDS:
        raise ValueError
    parent, title, body, kind, scope, days = (raw[key] for key in (
        "parent_key", "title", "body", "kind", "scope_kind", "expires_in_days",
    ))
    if not all(isinstance(value, str) for value in (parent, title, body, kind, scope)):
        raise ValueError
    if not is_known_parent_key(parent) or kind not in BLOCK_KINDS or scope not in ("global", "event"):
        raise ValueError
    if days is not None and (type(days) is not int or days < 1):
        raise ValueError
    event = turn.event_id if scope == "event" else None
    if (scope == "event" and not (event and _EVENT_ID.fullmatch(event))
            or (kind == "hypothesis" or parent == "event_research") and not event):
        raise ValueError
    title, body = clean_content(title, body)
    ceiling = 30 if kind == "inferred" or (not event and kind != "explicit") else 7 if event else None
    if ceiling is not None:
        days = min(days, ceiling) if days is not None else ceiling
    elif days is not None:
        days = min(days, 365)
    label = (turn.event_label or "所选比赛")[:100] if event else DEFAULT_SCOPE_LABEL
    if contains_secret(label) or "\x00" in label:
        label = "所选比赛"
    return Candidate(parent, title, body, kind, scope, event, label, days)


def explicit_preference(turn: MemoryTurn) -> Extraction | None:
    """Only an explicit, standalone request may create a global preference locally."""
    question = turn.question.split("\n\n本次选场：", 1)[0].strip()
    match = re.fullmatch(r"(?:请)?记住我的偏好[：:]([^\r\n]+)", question)
    if not match:
        return None
    try:
        title, body = clean_content("回答偏好", match[1])
    except ValueError:
        return Extraction(rejected=1)
    return Extraction((Candidate("output_pref", title, body, "explicit", "global", None, DEFAULT_SCOPE_LABEL, None),))


def parse_extraction(text: str, turn: MemoryTurn, usage: TokenUsage | None = None) -> Extraction:
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError):
        raise InvalidExtraction("invalid_json") from None
    if not isinstance(raw, dict) or raw.keys() != {"memories"} or not isinstance(raw["memories"], list):
        raise InvalidExtraction("invalid_envelope")
    if len(raw["memories"]) > MAX_MEMORIES:
        return Extraction(rejected=len(raw["memories"]), usage=usage)
    candidates = []
    rejected = 0
    for item in raw["memories"]:
        try:
            candidates.append(_candidate(item, turn))
        except ValueError:
            rejected += 1
    return Extraction(tuple(candidates), rejected, usage)


@lru_cache(maxsize=1)
def _instructions() -> str:
    prompt = BACKEND_ROOT / "app" / "prompts" / "memory" / f"{PROMPT_VERSION}.md"
    catalog = "\n".join(f"- {p.key}：{p.title}（{p.collects}）" for p in PARENT_CATALOG)
    return f"{prompt.read_text(encoding='utf-8')}\n父块目录：\n{catalog}"


async def extract_turn(settings: Settings, turn: MemoryTurn) -> Extraction:
    if len(turn.question) + len(turn.answer) > MAX_INPUT_CHARS or any(
        contains_secret(value) or "\x00" in value for value in (turn.question, turn.answer)
    ):
        return Extraction(rejected=1)
    message = json.dumps({"question": turn.question, "answer": turn.answer,
                          "has_selected_event": bool(turn.event_id)}, ensure_ascii=False)
    if len(message) > MAX_INPUT_CHARS:
        return Extraction(rejected=1)
    result = await request_model(settings, [ChatMessage(role="user", content=message)], _instructions())
    try:
        return parse_extraction(result.reply, turn, result.usage)
    except InvalidExtraction as error:
        error.usage = result.usage
        raise
