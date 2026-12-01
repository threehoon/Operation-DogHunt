"""仅后端访问中转站。读取 Responses 流，可边收边转发文字，但只有完整完成才算交付；不自动重试。"""

import asyncio
import json
import logging
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass
from time import monotonic
from urllib.parse import urlsplit

import httpx

from app.core.applog import event as log_event, register_secret
from app.core.config import Settings
from app.schemas.chat import ChatMessage, ChatResponse, TokenUsage

logger = logging.getLogger(__name__)


class ModelError(Exception):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def _parse_response(response: dict, model: str) -> ChatResponse:
    if response.get("status") != "completed":
        raise ModelError("模型没有完整完成回答，请缩短问题后手动重试。")
    parts = []
    for item in response.get("output", []):
        if item.get("type") == "message":
            for part in item.get("content", []):
                if part.get("type") in {"output_text", "refusal"}:
                    value = part.get("text") if part.get("type") == "output_text" else part.get("refusal")
                    if isinstance(value, str):
                        parts.append(value)
    reply = "\n".join(parts).strip()
    if not reply:
        raise ModelError("中转站没有返回可显示的回答，请检查模型和接口配置。")
    raw_usage = response.get("usage") or {}
    usage = None
    if all(type(raw_usage.get(k)) is int and raw_usage[k] >= 0 for k in ("input_tokens", "output_tokens")):
        usage = TokenUsage(input_tokens=raw_usage["input_tokens"], output_tokens=raw_usage["output_tokens"])
    return ChatResponse(reply=reply, model=model, usage=usage)


def _text_reply(text: str, model: str, raw_usage: dict, *, chat_completions: bool = False) -> ChatResponse:
    reply = text.strip()
    if not reply:
        raise ModelError("服务商没有返回可显示的回答，请检查模型和协议。")
    in_key, out_key = ("prompt_tokens", "completion_tokens") if chat_completions else ("input_tokens", "output_tokens")
    input_tokens, output_tokens = raw_usage.get(in_key), raw_usage.get(out_key)
    usage = (TokenUsage(input_tokens=input_tokens, output_tokens=output_tokens)
             if type(input_tokens) is int and input_tokens >= 0 and type(output_tokens) is int and output_tokens >= 0 else None)
    return ChatResponse(reply=reply, model=model, usage=usage)


def _completed_text(protocol: str, raw: dict, model: str) -> ChatResponse:
    if protocol == "responses":
        return _parse_response(raw, model)
    if protocol == "chat_completions":
        choices = raw.get("choices") or []
        if not choices or choices[0].get("finish_reason") != "stop":
            raise ModelError("模型回答未完整完成或被截断。")
        message = choices[0]["message"]
        return _text_reply(message.get("content") or message.get("refusal") or "", model, raw.get("usage") or {}, chat_completions=True)
    if raw.get("stop_reason") not in {"end_turn", "stop_sequence"}:
        raise ModelError("模型回答未完整完成或被截断。")
    text = "".join(part["text"] for part in raw.get("content", []) if part.get("type") == "text")
    return _text_reply(text, model, raw.get("usage") or {})


def _request_parts(settings: Settings, messages: list[ChatMessage], instructions: str, host: str | None) -> tuple[str, dict, dict]:
    history = [message.model_dump() for message in messages]
    payload = {"model": settings.model_name, "stream": True}
    key = settings.model_api_key.get_secret_value()
    if settings.model_protocol == "anthropic_messages":
        return "/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"}, {
            **payload, "system": instructions, "messages": history, "max_tokens": settings.model_max_output_tokens,
        }
    headers = {"Authorization": f"Bearer {key}"}
    if settings.model_protocol == "chat_completions":
        limit = "max_completion_tokens" if host == "api.openai.com" else "max_tokens"
        return "/chat/completions", headers, {
            **payload, "messages": [{"role": "system", "content": instructions}, *history],
            limit: settings.model_max_output_tokens,
        }
    return "/responses", headers, {
        **payload, "instructions": instructions, "input": history, "store": False,
        "max_output_tokens": settings.model_max_output_tokens,
        **({"reasoning": {"effort": settings.model_reasoning_effort}} if settings.model_reasoning_effort is not None else {}),
    }


def _upstream_error(status: int) -> ModelError:
    if status in {401, 403}:
        return ModelError("中转站拒绝认证，请检查后端 API Key、额外认证头和账号权限。")
    if status == 429:
        return ModelError("中转站额度不足或请求过于频繁，请检查余额并稍后手动重试。", 429)
    if status == 404:
        return ModelError("中转站接口不存在，请检查后端地址是否需要包含 /v1。")
    if status == 400:
        return ModelError("中转站不接受当前请求，请核对模型名、思考强度和 Responses 接口支持情况。")
    return ModelError(f"中转站暂不可用（HTTP {status}），请稍后手动重试。")


@dataclass(frozen=True)
class TextDelta:
    """流式回答的一段增量文字；完整回答以最后的 ChatResponse 为准。"""
    text: str


async def _sse_data(response: httpx.Response) -> AsyncGenerator[str, None]:
    lines: list[str] = []
    received = 0
    async for line in response.aiter_lines():
        received += len(line) + 1
        if received > 2 * 1024 * 1024:
            raise ModelError("服务商返回内容过大，请缩短问题。")
        if line.startswith("data:"):
            lines.append(line[5:].lstrip())
        elif not line and lines:
            yield "\n".join(lines)
            lines.clear()


async def _read_stream(response: httpx.Response, settings: Settings) -> AsyncGenerator[TextDelta | tuple[ChatResponse, dict], None]:
    protocol = settings.model_protocol
    model = settings.model_name
    parts: list[str] = []
    usage: dict = {}
    stop_reason = None
    async for data in _sse_data(response):
        if data == "[DONE]":
            if protocol == "chat_completions" and stop_reason == "stop":
                yield _text_reply("".join(parts), model, usage, chat_completions=True), {"usage": usage}
                return
            break
        event = json.loads(data)
        kind = event.get("type")
        text = None
        if event.get("error") or kind in {"error", "response.failed", "response.incomplete"}:
            raise ModelError("模型回答失败或被截断，本次未交付结果，请缩短问题后手动重试。")
        if protocol == "responses":
            if kind == "response.output_text.delta":
                text = event.get("delta")
            elif kind == "response.completed":
                raw = event["response"]
                yield _parse_response(raw, model), raw
                return
        elif protocol == "chat_completions":
            if event.get("usage"):
                usage = event["usage"]
            choices = event.get("choices") or []
            if choices:
                choice = choices[0]
                delta = choice.get("delta") or {}
                text = delta.get("content") or delta.get("refusal")
                if choice.get("finish_reason") is not None:
                    stop_reason = choice["finish_reason"]
                    if stop_reason != "stop":
                        raise ModelError("模型回答未完整完成或被截断。")
        else:
            if kind == "message_start":
                usage.update(event["message"].get("usage") or {})
            elif kind == "content_block_start" and event["content_block"].get("type") == "text":
                text = event["content_block"].get("text")
            elif kind == "content_block_delta" and event["delta"].get("type") == "text_delta":
                text = event["delta"].get("text")
            elif kind == "message_delta":
                stop_reason = event["delta"].get("stop_reason") or stop_reason
                usage.update(event.get("usage") or {})
            elif kind == "message_stop":
                if stop_reason not in {"end_turn", "stop_sequence"}:
                    raise ModelError("模型回答未完整完成或被截断。")
                yield _text_reply("".join(parts), model, usage), {"usage": usage}
                return
        if isinstance(text, str) and text:
            if protocol != "responses":
                parts.append(text)
            yield TextDelta(text)
    raise ModelError("中转站连接提前结束，没有收到完整回答。")


async def stream_model(settings: Settings, messages: list[ChatMessage], instructions: str) -> AsyncGenerator[TextDelta | ChatResponse, None]:
    """边收边产出增量文字，最后产出完整 ChatResponse；失败抛 ModelError，已产出的文字不算交付。"""
    started = monotonic()
    log_event(logger, "llm.start", f"请求模型 {settings.model_name or '（未配置）'}，思考强度 {settings.model_reasoning_effort}",
          model=settings.model_name, effort=settings.model_reasoning_effort, messages=len(messages), instructions_chars=len(instructions))
    try:
        async with aclosing(_stream_model(settings, messages, instructions, started)) as items:
            async for item in items:
                yield item
    except ModelError as error:
        log_event(logger, "llm.error", f"模型出错：{error}", level=logging.ERROR, error=error,
              status=error.status_code, ms=round((monotonic() - started) * 1000))
        raise


async def _stream_model(settings: Settings, messages: list[ChatMessage], instructions: str, started: float) -> AsyncGenerator[TextDelta | ChatResponse, None]:
    if not settings.model_configured:
        raise ModelError("尚未配置模型，请在后端 .env 中填写中转地址、API Key 和模型名。", 503)
    base = settings.model_base_url.strip().rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc or parsed.query or parsed.fragment or parsed.username:
        raise ModelError("后端模型地址格式不正确。", 503)
    first_text: float | None = None

    def finish(result: ChatResponse, raw: dict) -> ChatResponse:
        details = (raw.get("usage") or {}).get("output_tokens_details") or {}
        first_s, total_s = round((first_text or monotonic()) - started, 1), round(monotonic() - started, 1)
        usage = {"input_tokens": result.usage.input_tokens if result.usage else None,
                 "output_tokens": result.usage.output_tokens if result.usage else None,
                 "reasoning_tokens": details.get("reasoning_tokens")}
        log_event(logger, "llm.done", f"模型完成：首字 {first_s}s，总计 {total_s}s，输入 {usage['input_tokens']}，输出 {usage['output_tokens']}，思考 {usage['reasoning_tokens']}",
              effort=settings.model_reasoning_effort, first_token_s=first_s, total_s=total_s, reply_chars=len(result.reply), **usage)
        return result

    try:
        extra = json.loads(settings.model_extra_headers.get_secret_value())
        if not isinstance(extra, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in extra.items()):
            raise ValueError
        register_secret(settings.model_api_key.get_secret_value())
        for value in extra.values():
            register_secret(value)
        endpoint, auth, payload = _request_parts(settings, messages, instructions, parsed.hostname)
        headers = {**extra, **auth, "Accept": "text/event-stream"}
        async with asyncio.timeout(settings.model_timeout_seconds):
            async with httpx.AsyncClient(timeout=httpx.Timeout(settings.model_timeout_seconds, connect=10), follow_redirects=False) as client:
                async with client.stream("POST", base + endpoint, headers=headers, json=payload) as response:
                    if response.status_code != 200:
                        log_event(logger, "llm.http", f"中转站返回 HTTP {response.status_code}", level=logging.WARNING, upstream_status=response.status_code)
                        raise _upstream_error(response.status_code)
                    # 某些兼容中转即使请求流式，仍返回普通 JSON；两种均核对完成状态。
                    if "application/json" in response.headers.get("content-type", ""):
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            body.extend(chunk)
                            if len(body) > 1024 * 1024:
                                raise ModelError("中转站返回内容过大，请缩短问题。")
                        raw = json.loads(body)
                        result = _completed_text(settings.model_protocol, raw, settings.model_name)
                        first_text = monotonic()
                        yield TextDelta(result.reply)
                        yield finish(result, raw)
                        return
                    async with aclosing(_read_stream(response, settings)) as items:
                        async for item in items:
                            if isinstance(item, TextDelta):
                                if first_text is None:
                                    first_text = monotonic()
                                    log_event(logger, "llm.first_token", f"模型首字 {first_text - started:.1f}s", first_token_s=round(first_text - started, 1))
                                yield item
                            else:
                                result, raw = item
                                yield finish(result, raw)
                                return
    except ModelError:
        raise
    except (TimeoutError, httpx.TimeoutException):
        raise ModelError("等待模型超时，未自动重试；中转站可能已经计费，请稍后手动重试。", 504) from None
    except httpx.InvalidURL:
        # 模型地址已在上面校验；这里通常是启动后端的终端里代理变量有 httpx 解析不了的写法，
        # 例如 NO_PROXY 含 "::1/128"。此时请求还没发出，不会计费。InvalidURL 不属于 RequestError。
        raise ModelError("后端无法解析代理环境变量（HTTP_PROXY、HTTPS_PROXY、NO_PROXY 等），请求未发出；请检查启动后端的终端环境后重启后端。", 503) from None
    except httpx.RequestError:
        raise ModelError("无法连接模型中转站，请检查后端网络和中转地址。") from None
    except (ValueError, TypeError, KeyError, AttributeError):
        # 不把上游正文或异常原文返回前端，避免其中包含认证信息。
        raise ModelError("模型配置或中转站返回格式不正确，请检查后端配置和 Responses 接口。") from None


async def request_model(settings: Settings, messages: list[ChatMessage], instructions: str) -> ChatResponse:
    """等完整回答再返回；功能块等不需要逐字显示的调用使用这个入口。"""
    async with aclosing(stream_model(settings, messages, instructions)) as items:
        async for item in items:
            if isinstance(item, ChatResponse):
                return item
    raise ModelError("中转站连接提前结束，没有收到完整回答。")
