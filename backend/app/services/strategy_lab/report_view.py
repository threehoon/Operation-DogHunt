"""Presentation only: embed a prepared strategy-lab snapshot in one offline page."""

import json
from pathlib import Path


_TEMPLATE = Path(__file__).with_suffix('.html')
# A script data block is still raw text to the HTML parser, even with a JSON MIME type.
_JSON_ESCAPES = str.maketrans({'<': r'\u003c', '>': r'\u003e', '&': r'\u0026'})


def render(data: dict) -> str:
    """Return a self-contained report without fetching or recomputing strategy data."""
    payload = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(',', ':'))
    return _TEMPLATE.read_text(encoding='utf-8').replace('__REPORT_DATA__', payload.translate(_JSON_ESCAPES), 1)
