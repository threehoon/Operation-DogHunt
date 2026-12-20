import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=12000)


class OddsSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    event_id: str = Field(min_length=1, max_length=200)
    bookmaker_key: str = Field(min_length=1, max_length=200)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    messages: list[ChatMessage] = Field(min_length=1, max_length=41)
    odds_selection: OddsSelection | None = None
    # 前端每次新对话生成一个；带上它服务端才会把快照钉在这段对话上。
    session_id: str | None = Field(default=None, min_length=8, max_length=64)

    @field_validator("session_id")
    @classmethod
    def validate_session_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not re.fullmatch(r"[A-Za-z0-9._:-]+", value):
            raise ValueError("会话标识只能包含字母、数字和 . _ : - 。")
        return value

    @field_validator("messages")
    @classmethod
    def validate_history(cls, messages: list[ChatMessage]) -> list[ChatMessage]:
        if any(m.role != ("user" if i % 2 == 0 else "assistant") for i, m in enumerate(messages)):
            raise ValueError("消息必须从用户开始，按用户和助手交替排列。")
        if messages[-1].role != "user":
            raise ValueError("最后一条必须是用户问题。")
        if sum(len(m.content) for m in messages) > 60000:
            raise ValueError("本次上下文过长，请开始新对话。")
        return messages


class TokenUsage(BaseModel):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)


class ToolUse(BaseModel):
    """一次工具调用的结果摘要，用于前端显示与成本面板统计。"""
    name: str
    ok: bool
    ms: int = Field(ge=0)


class ChatResponse(BaseModel):
    reply: str
    model: str
    usage: TokenUsage | None = None
    # 以下字段只做展示与统计，不参与回答内容的判断；老接口不填也不算错。
    elapsed_ms: int | None = Field(default=None, ge=0)
    first_token_ms: int | None = Field(default=None, ge=0)
    rounds: int | None = Field(default=None, ge=0)
    tools: list[ToolUse] = Field(default_factory=list)


class ModelStatus(BaseModel):
    configured: bool
    model: str | None
    timeout_seconds: int
    # 开启两段式分析时，一次回答最多包含后台推演和最终回答两次模型请求。
    analyst_pass: bool = False
