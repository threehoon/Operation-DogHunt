"""Trade-day review and optional CNY account contracts."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StrictBool, model_validator

from app.api.statistics_types import Scope
from app.schemas.wagers import InputModel

Money = Annotated[str, Field(pattern=r"^[0-9]{1,12}(?:\.[0-9]{1,2})?$")]


class Thresholds(InputModel):
    daily_count: Annotated[int, Field(strict=True, ge=1, le=100000)] | None
    daily_risk: Money | None
    game_share: Annotated[float, Field(strict=True, gt=0, le=1)] | None

    @model_validator(mode="after")
    def positive_risk(self):
        if self.daily_risk is not None and not Decimal(self.daily_risk):
            raise ValueError("positive daily risk required")
        return self


class Command(InputModel):
    client_request_id: UUID
    revision: int = Field(strict=True, ge=0, lt=2**31 - 1)


class Settings(Command):
    kind: Literal["settings"]
    enabled: StrictBool
    initial_balance: Money | None
    thresholds: Thresholds

    @model_validator(mode="after")
    def require_initial_balance(self):
        if self.enabled and self.initial_balance is None:
            raise ValueError("opening balance required")
        return self


class Transfer(Command):
    kind: Literal["deposit", "withdrawal"]
    amount: Money

    @model_validator(mode="after")
    def positive_amount(self):
        if not Decimal(self.amount):
            raise ValueError("positive transfer required")
        return self


class Receipt(BaseModel):
    client_request_id: UUID
    revision: int
    kind: Literal["settings", "deposit", "withdrawal"]


class Movement(BaseModel):
    client_request_id: UUID
    kind: Literal["deposit", "withdrawal"]
    amount: str
    created_at: datetime


class Ledger(BaseModel):
    deposits: str
    withdrawals: str
    net: str | None
    pending_risk: str | None
    unknown_count: int
    unconfirmed_count: int
    balance: str | None
    available: str | None
    transfers: list[Movement]


class TradeDay(BaseModel):
    date: date
    count: int
    risk: str | None
    unknown_count: int
    change: str | None
    top_game: str
    game_share: float
    alerts: list[str]


class Bankroll(BaseModel):
    as_of: datetime
    scope: Scope
    revision: int
    enabled: bool
    initial_balance: str | None
    thresholds: Thresholds
    missing_placed_count: int
    days: list[TradeDay]
    ledger: Ledger | None
