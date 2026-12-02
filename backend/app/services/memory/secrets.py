"""Protect the memory store and the extractor from likely credential material."""

import re
import unicodedata

from app.core.applog import redact

_TOKEN = re.compile(
    r"(?:sk[-_][A-Za-z0-9_-]{12,}|(?:gh[pousr]_|github_pat_|hf_|xox[baprs]-)[A-Za-z0-9_-]{12,}"
    r"|(?:AKIA|ASIA)[A-Z0-9]{16}|[A-Za-z0-9_+/=-]{32,}"
    r"|(?<![\w-])[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?![\w-])"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----)",
    re.IGNORECASE,
)


def contains_secret(value: str) -> bool:
    normalized = unicodedata.normalize("NFKC", value)
    return redact(value) != value or redact(normalized) != normalized or bool(_TOKEN.search(normalized))
