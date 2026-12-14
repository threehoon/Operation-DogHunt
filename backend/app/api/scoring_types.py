"""Read-only suggestions are not confirmations. Every amount is a decimal string."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class RefreshLocal(BaseModel):
    model_config = ConfigDict(extra='forbid')


class RefreshReport(BaseModel):
    added: int = 0
    revised: int = 0
    withdrawn: int = 0
    unchanged: int = 0
    skipped: int = 0
    scored: int = 0
    captured_at: datetime


class Suggestion(BaseModel):
    wager_id: UUID
    revision: int
    state: Literal['pending', 'manual', 'ready', 'discrepancy']
    reason: str | None = None
    source: str | None = None
    source_id: str | None = None
    result_revision: int | None = None
    home_score: int | None = None
    away_score: int | None = None
    captured_at: datetime | None = None
    status: Literal['win', 'loss', 'push'] | None = None
    calculated_net: str | None = None
    actual_net: str | None = None
    difference: str | None = None
    currency: str | None = None
    discrepancy: bool = False
