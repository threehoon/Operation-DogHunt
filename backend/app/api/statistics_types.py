"""Public read contracts for the personal ledger; money never crosses HTTP as floats."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.wagers import GameDate, Status

Metric = Literal["net", "confirmed_net", "risk", "roi", "hit_rate", "records", "pending", "unchecked"]
DateSource = Literal["settlement", "commence", "game"]
Market = Literal["spread", "total", "other"]


class Period(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    preset: Literal["today", "yesterday", "7d", "30d", "month", "all"] | None = None
    start: GameDate | None = Field(None, alias="from")
    to: GameDate | None = None
    market: Market | None = None

    @model_validator(mode="after")
    def check_range(self):
        if (self.start is None) != (self.to is None):
            raise ValueError("both dates required")
        if self.start and (self.preset or self.start == date.min or self.start > self.to
                           or (self.to - self.start).days > 36599):
            raise ValueError("invalid custom range")
        return self


class SampleQuery(Period):
    version: str = Field(min_length=1, max_length=128)
    metric: Metric
    game: str | None = Field(None, max_length=32, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}:[A-Z]{2,3}:[A-Z]{2,3}$")
    inclusion: Literal["all", "included", "excluded"] = "all"
    limit: int = Field(50, ge=1, le=100)
    cursor: str | None = Field(None, pattern=r"^[1-9][0-9]{0,11}:[0-9a-f]{32}$")


class Scope(BaseModel):
    start: date | None = Field(serialization_alias="from")
    to: date | None
    timezone: Literal["Asia/Shanghai"] = "Asia/Shanghai"


class Summary(BaseModel):
    count: int
    fallback_count: int
    confirmed_net_count: int
    confirmed_net: str | None
    net_count: int
    net: str | None
    risk: str | None
    roi_count: int
    roi_net: str | None
    roi: float | None
    missing_risk_count: int
    missing_risk_net: str | None
    wins: int
    losses: int
    pushes: int
    voids: int
    hit_rate: float | None


class Daily(BaseModel):
    date: date
    net: str | None
    cumulative: str | None
    count: int


class Pending(BaseModel):
    count: int
    risk: str | None
    unknown_count: int
    unchecked_count: int
    missing_date_count: int
    missing_currency_count: int
    missing_net_count: int


class Group(BaseModel):
    key: str
    label: str
    summary: Summary


class Drawdown(BaseModel):
    amount: str | None
    peak_at: datetime | None
    trough_at: datetime | None
    recovered_at: datetime | None


class Streak(BaseModel):
    wins: int | None
    losses: int | None
    current: Literal["win", "loss"] | None
    length: int | None


class Report(BaseModel):
    as_of: datetime
    version: str
    scope: Scope
    summary: Summary


class Overview(Report):
    today_date: date
    today: Summary
    series: list[Daily]
    pending: Pending
    drawdown: Drawdown
    streak: Streak
    markets: list[Group]
    games: list[Group]
    personal_status: Literal["available", "empty"]
    ai_status: Literal["disabled", "chat_archive"] = "disabled"


class Sample(BaseModel):
    id: UUID
    revision: int
    game_date: date
    home_team: str
    away_team: str
    market: str | None
    market_type: Market
    selection: str | None
    status: Status
    confirmed: bool
    stat_date: date | None
    date_source: DateSource | None
    actual_settled_at: datetime | None
    currency: str | None
    net: str | None
    risk: str | None
    included: bool
    reasons: list[str]
    numerator: str | None
    denominator: str | None


class Samples(Report):
    metric: Metric
    total: int
    next_cursor: str | None
    items: list[Sample]
