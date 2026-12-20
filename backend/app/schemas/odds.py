from typing import Literal

from pydantic import BaseModel


class OddsOutcome(BaseModel):
    selection: str
    point: float
    price: float | None = None


class OddsMarket(BaseModel):
    key: Literal["spreads", "totals"]
    updated_at: str | None = None
    outcomes: list[OddsOutcome]


class OddsBookmaker(BaseModel):
    key: str
    title: str
    markets: list[OddsMarket]


class OddsEvent(BaseModel):
    id: str
    commence_time: str
    home_team: str
    away_team: str
    bookmakers: list[OddsBookmaker]


class OddsExtrasStep(BaseModel):
    status: Literal["pending", "done", "skipped", "failed"]
    message: str = ""
    at: str | None = None


class OddsExtras(BaseModel):
    """后台可选取数（赛程、伤病、球队效率、整季比分）最近一次的结果；失败必须显式暴露。"""
    status: Literal["running", "ok", "partial", "failed"]
    started_at: str | None = None
    finished_at: str | None = None
    steps: dict[str, OddsExtrasStep] = {}


class OddsBoard(BaseModel):
    status: Literal["available", "empty", "unavailable"]
    provider: str = "The Odds API"
    fetched_at: str | None = None
    stale: bool = True
    message: str
    events: list[OddsEvent] = []
    quota: dict[str, str | None] | None = None
    extras: OddsExtras | None = None
