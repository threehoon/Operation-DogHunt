"""Additive ledger DTOs; keep the original shared 0004 contracts unchanged."""

import re
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, BeforeValidator, Field, model_validator

from app.schemas.wagers import (
    BetRecord, InputModel, Revision, WagerCorrection, WagerCreate, WagerPage, _number, _stake, _trim,
)


def _utc(value: object) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|[+-][0-9]{2}:[0-5][0-9])",
        value,
    ):
        raise ValueError("expected ISO timestamp with timezone")
    try:
        instant = datetime.fromisoformat(value).astimezone(UTC)
        # The daily report also converts the start of the Beijing day back to UTC.
        local = instant.astimezone(ZoneInfo("Asia/Shanghai"))
        local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
        return instant
    except OverflowError:
        raise ValueError("invalid UTC timestamp") from None


Instant = Annotated[datetime | None, BeforeValidator(_utc)]
Outcome = Literal["win", "loss", "push", "void"]


class TradeFields(InputModel):
    placed_at: Instant = None
    amount_basis: Literal["risk", "to_win"] | None = None
    odds_format: Literal["american", "decimal"] | None = None
    market_type: Literal["spread", "total"] | None = None
    side: Literal["home", "away", "over", "under"] | None = None
    decision_source: Literal["ai", "personal", "joint", "external"] | None = None
    prediction_id: UUID | None = None


class CreateWager(WagerCreate, TradeFields):
    pass


class CorrectWager(WagerCorrection, TradeFields):
    pass


class ReconciliationItem(InputModel):
    full_game_ot: Annotated[bool, Field(strict=True)] = False
    id: UUID
    revision: Revision
    action: Literal["confirm", "revoke"] = "confirm"
    status: Outcome | None = None
    actual_net: Annotated[str | None, BeforeValidator(_number)] = None
    risk_amount: Annotated[str | None, BeforeValidator(_stake)] = None
    actual_settled_at: Instant = None
    reason: Annotated[str | None, Field(max_length=500), BeforeValidator(_trim)] = None


class ReconciliationBatch(InputModel):
    client_request_id: UUID
    mode: Literal["preview", "commit"]
    items: list[ReconciliationItem] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def check_items(self):
        if len({item.id for item in self.items}) != len(self.items):
            raise ValueError("duplicate wager")
        for item in self.items:
            if item.action == "confirm":
                if item.status is None or (self.mode == "commit" and "actual_net" not in item.model_fields_set):
                    raise ValueError("explicit outcome and net required")
            elif any(x is not None for x in (item.status, item.actual_net, item.risk_amount, item.actual_settled_at)):
                raise ValueError("revocation has no settlement inputs")
        return self


class ReconciliationValues(BaseModel):
    status: Outcome
    currency: str | None
    actual_net: str | None
    risk_amount: str | None
    actual_settled_at: datetime | None
    calculated_net: str | None
    calculated_risk: str | None
    difference: str | None
    discrepancy: bool
    reason: str | None


class ReconciliationEvent(ReconciliationValues):
    version: int
    action: Literal["confirm", "revoke", "invalidate"]
    actor: str
    confirmed_at: datetime
    snapshot: dict


class ReceiptItem(ReconciliationValues):
    full_game_ot: bool = False
    score_status: Outcome | None = None
    score_warning: str | None = None
    id: UUID
    revision: int
    action: Literal["confirm", "revoke"]


class ReconciliationReceipt(BaseModel):
    mode: Literal["preview", "commit"]
    count: int
    total_net: str | None
    currency: str | None
    items: list[ReceiptItem]


class WagerStatistics(BaseModel):
    counted: bool
    net_counted: bool
    reasons: list[str]


class WagerRecord(BetRecord):
    placed_at: datetime | None
    amount_basis: str | None
    odds_format: str | None
    market_type: str | None
    side: str | None
    decision_source: str | None
    prediction_id: UUID | None
    reconciliation: ReconciliationEvent | None
    reconciliation_state: Literal["insufficient", "pending", "discrepancy", "confirmed"]
    statistics: WagerStatistics
    history: list[ReconciliationEvent] = Field(default_factory=list)


class LedgerPage(WagerPage):
    items: list[WagerRecord]
