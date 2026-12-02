"""本机聊天模型配置。原子写入，API 只返回非密钥字段。"""

import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter, ValidationError, field_validator

from app.core.config import ModelProtocol, Settings

MAX_PROFILES = 50
MAX_FILE_BYTES = 512 * 1024
PROFILE_LOCK = Lock()
ProfileId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class ModelSettingsError(Exception):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


class ModelFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    label: str = Field(min_length=1, max_length=80)
    provider: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    base_url: str = Field(min_length=1, max_length=500)
    protocol: ModelProtocol
    model: str = Field(min_length=1, max_length=200, pattern=r"^[^\s\x00-\x1f\x7f]+$")

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        if re.search(r"[\s\x00-\x1f\x7f\\?#]", value):
            raise ValueError("invalid base URL")
        base = urlsplit(value.rstrip("/"))
        if (base.scheme != "https" or not base.hostname or base.username is not None
                or base.port == 0 or not re.fullmatch(r"[a-z0-9.-]+", base.hostname)
                or base.path.endswith(("/responses", "/chat/completions", "/messages"))):
            raise ValueError("invalid base URL")
        return base.geturl()


class SaveProfile(ModelFields):
    action: Literal["save"]
    id: ProfileId | None = None
    api_key: SecretStr = Field(default=SecretStr(""), max_length=2048)

    @field_validator("api_key")
    @classmethod
    def validate_key(cls, key: SecretStr) -> SecretStr:
        value = key.get_secret_value().strip()
        if value and not re.fullmatch(r"[!-~]+", value):
            raise ValueError("invalid key")
        return SecretStr(value)


class ActivateProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["activate"]
    id: ProfileId | None


class DeleteProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["delete"]
    id: ProfileId


ACTIONS = TypeAdapter(Annotated[SaveProfile | ActivateProfile | DeleteProfile, Field(discriminator="action")])


class SavedProfile(ModelFields):
    id: ProfileId
    api_key: SecretStr = Field(min_length=1, max_length=2048)


class ProfileState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active_id: ProfileId | None = None
    profiles: list[SavedProfile] = Field(default_factory=list, max_length=MAX_PROFILES)


def _read(path: Path) -> ProfileState:
    try:
        with path.open("rb") as saved:
            data = saved.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise ValueError("oversized file")
        state = ProfileState.model_validate_json(data)
        ids = {profile.id for profile in state.profiles}
        if len(ids) != len(state.profiles) or (state.active_id is not None and state.active_id not in ids):
            raise ValueError("invalid profile IDs")
        return state
    except FileNotFoundError:
        return ProfileState()
    except (OSError, ValueError):
        raise ModelSettingsError("本机模型配置无法读取，请检查后台配置文件。", 503) from None


def _write(path: Path, state: ProfileState) -> None:
    temp: Path | None = None
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        data = {"active_id": state.active_id, "profiles": [
            {**profile.model_dump(exclude={"api_key"}), "api_key": profile.api_key.get_secret_value()}
            for profile in state.profiles
        ]}
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=".models-", delete=False) as target:
            temp = Path(target.name)
            json.dump(data, target, ensure_ascii=False)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temp, path)
    except OSError:
        raise ModelSettingsError("无法保存本机模型配置，请检查后台文件权限。", 503) from None
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


def _public(state: ProfileState, settings: Settings) -> dict:
    return {
        "active_id": state.active_id,
        "fallback": {"model": settings.model_name or None, "configured": settings.model_configured},
        "profiles": [profile.model_dump(exclude={"api_key"}) for profile in state.profiles],
    }


def read_profiles(settings: Settings) -> dict:
    return _public(_read(settings.model_profiles_path), settings)


def update_profiles(settings: Settings, body: bytes) -> dict:
    try:
        action = ACTIONS.validate_json(body)
    except ValidationError:
        raise ModelSettingsError("请检查配置名称、模型 ID、协议、API 密钥和 HTTPS API 根地址。") from None

    with PROFILE_LOCK:
        state = _read(settings.model_profiles_path)
        profiles = {profile.id: profile for profile in state.profiles}
        current = profiles.get(action.id) if action.id is not None else None
        if action.id is not None and current is None:
            raise ModelSettingsError("找不到此模型配置，请刷新后重试。", 404)

        if isinstance(action, SaveProfile):
            if current is None and len(profiles) >= MAX_PROFILES:
                raise ModelSettingsError("配置数量已达上限，请先删除不使用的配置。")
            key = action.api_key
            if not key.get_secret_value():
                if current is None or (current.base_url, current.protocol, current.provider) != (
                    action.base_url, action.protocol, action.provider,
                ):
                    raise ModelSettingsError("新增配置或更换服务商、地址、协议时，请输入对应的 API 密钥。")
                key = current.api_key
            profile_id = action.id or uuid4().hex
            profiles[profile_id] = SavedProfile(
                **action.model_dump(exclude={"action", "id", "api_key"}), id=profile_id, api_key=key,
            )
            state.active_id = profile_id
        elif isinstance(action, ActivateProfile):
            state.active_id = action.id
        else:
            del profiles[action.id]
            if state.active_id == action.id:
                state.active_id = None

        state.profiles = list(profiles.values())
        _write(settings.model_profiles_path, state)
        return _public(state, settings)


def chat_settings(settings: Settings) -> Settings:
    if settings.environment != "development":
        return settings
    state = _read(settings.model_profiles_path)
    if state.active_id is None:
        return settings
    profile = next(profile for profile in state.profiles if profile.id == state.active_id)
    return settings.model_copy(update={
        "model_base_url": profile.base_url,
        "model_api_key": profile.api_key,
        "model_name": profile.model,
        "model_protocol": profile.protocol,
        "model_extra_headers": SecretStr("{}"),
        "model_reasoning_effort": None,
    })
