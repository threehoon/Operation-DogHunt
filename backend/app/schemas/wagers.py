"""Wire models for the local NBA wager ledger."""

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, model_validator

from app.services.odds.schedule import TEAM_BY_ABBR

Status = Literal["pending", "win", "loss", "push", "void"]
TimeSource = Literal["schedule", "odds"]
Availability = Literal["available", "empty", "unavailable"]
REVISION_MAX = 2**31 - 1
REF_PATTERN = re.compile(r"bdl:([0-9]{4}-[0-9]{2}-[0-9]{2}):[1-9][0-9]*:[0-9a-f]{16}")
# Odds snapshot event IDs carry their own game date; the snapshot supplies it on resolve.
ODDS_REF = re.compile(r"odds:([0-9A-Za-z_-]{8,64})")
_DECIMAL = re.compile(r"[+-]?[0-9]{1,12}(?:\.[0-9]{1,6})?")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _trim(value: object) -> object:
    if isinstance(value, str):
        if "\0" in value or any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            raise ValueError("text contains invalid characters")
        return value.strip() or None
    return value


def _date(value: object) -> date:
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        raise ValueError("expected YYYY-MM-DD")
    return date.fromisoformat(value)


def _team(value: object) -> str:
    team = _trim(value)
    if not isinstance(team, str) or team not in TEAM_BY_ABBR:
        raise ValueError("expected NBA team code")
    return team


def _reference(value: object) -> object:
    value = _trim(value)
    if not isinstance(value, str) or len(value) > 96:
        raise ValueError("invalid game reference")
    schedule = REF_PATTERN.fullmatch(value)
    if schedule is not None:
        _date(schedule[1])
        return value
    if ODDS_REF.fullmatch(value) is None:
        raise ValueError("invalid game reference")
    return value


def decimal_text(value: Decimal) -> str:
    if not value:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _number(value: object) -> object:
    if value is None:
        return None
    if not isinstance(value, str) or not _DECIMAL.fullmatch(value):
        raise ValueError("expected a decimal string")
    return decimal_text(Decimal(value))


def _odds(value: object) -> object:
    canonical = _number(value)
    if canonical == "0":
        raise ValueError("odds cannot be zero")
    return canonical


def _stake(value: object) -> object:
    canonical = _number(value)
    if isinstance(canonical, str) and (canonical == "0" or canonical.startswith("-")):
        raise ValueError("stake must be positive")
    return canonical


GameDate = Annotated[date, BeforeValidator(_date)]
MarketText = Annotated[str | None, Field(max_length=80), BeforeValidator(_trim)]
SelectionText = Annotated[str | None, Field(max_length=160), BeforeValidator(_trim)]
NotesText = Annotated[str | None, Field(max_length=2000), BeforeValidator(_trim)]
CurrencyText = Annotated[str | None, Field(min_length=3, max_length=3, pattern=r"^[A-Z]{3}$"), BeforeValidator(_trim)]
Revision = Annotated[int, Field(strict=True, ge=1, le=REVISION_MAX)]


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GameReference(InputModel):
    game_ref: Annotated[str, StringConstraints(max_length=96), BeforeValidator(_reference)]


class ManualGame(InputModel):
    game_date: GameDate
    home_team: Annotated[str, BeforeValidator(_team)]
    away_team: Annotated[str, BeforeValidator(_team)]

    @model_validator(mode="after")
    def different_teams(self):
        if self.home_team == self.away_team:
            raise ValueError("teams must differ")
        return self


GameInput = GameReference | ManualGame


class WagerFields(InputModel):
    market: MarketText = None
    selection: SelectionText = None
    line: Annotated[str | None, BeforeValidator(_number)] = None
    odds: Annotated[str | None, BeforeValidator(_odds)] = None
    stake: Annotated[str | None, BeforeValidator(_stake)] = None
    currency: CurrencyText = None
    notes: NotesText = None


class WagerCreate(WagerFields):
    client_request_id: UUID
    game: GameInput


class WagerCorrection(WagerFields):
    revision: Revision
    game: GameInput | None = None

    @model_validator(mode="after")
    def has_changes(self):
        if self.model_fields_set == {"revision"} or ("game" in self.model_fields_set and self.game is None):
            raise ValueError("at least one change is required and game cannot be null")
        return self


class WagerSettlement(InputModel):
    revision: Revision
    status: Status


class GameSnapshot(BaseModel):
    game_ref: str | None
    game_date: date
    home_team: str
    away_team: str
    commence_time: datetime | None
    time_source: TimeSource | None


class CandidateGame(GameSnapshot):
    game_ref: str


class BoardOptions(BaseModel):
    status: Availability
    fetched_at: datetime | None
    stale: bool
    games: list[CandidateGame]


class GameOptions(BaseModel):
    game_date: date
    games: list[CandidateGame]
    availability: Availability
    board: BoardOptions


class BetRecord(BaseModel):
    id: UUID
    revision: int
    status: Status
    game: GameSnapshot
    market: str | None
    selection: str | None
    line: str | None
    odds: str | None
    stake: str | None
    currency: str | None
    notes: str | None
    created_at: datetime
    updated_at: datetime
    settled_at: datetime | None


class WagerPage(BaseModel):
    items: list[BetRecord]
    total: int
