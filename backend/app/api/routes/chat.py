import logging
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from app.api.routes.model_settings import effective_chat_settings
from app.core.applog import event
from app.core.config import Settings
from app.integrations.llm import ModelError
from app.schemas.chat import ChatRequest, ChatResponse, ModelStatus
from app.services.chat import usage as chat_usage
from app.services.chat.service import chat, prepare_stream
from app.services.chat.outlook import AnalysisResponse

router = APIRouter(tags=["chat"])
logger = logging.getLogger(__name__)


class ClosingStreamingResponse(StreamingResponse):
    """网页在 Starlette 发送某一段时断开，Starlette 不会关闭事件生成器，要等垃圾回收才关；那时已不在本次请求的
    上下文里，聊天存档拿不到调用编号会被跳过，模型锁也要等到那时才释放。这里在请求内显式关闭生成器。"""

    async def stream_response(self, send) -> None:
        try:
            await super().stream_response(send)
        finally:
            # 断开时所在的取消范围已被取消，不屏蔽的话关闭过程中的第一个 await 就会被打断。
            with anyio.CancelScope(shield=True):
                await self.body_iterator.aclose()


def _rejected(error: ModelError) -> HTTPException:
    """以 HTTP 状态码返回的失败（忙、未配置、选场失效、提示词损坏，或非流式接口的模型错误）也记一条，页面上能看到原因。"""
    event(logger, "chat.rejected", f"聊天请求失败：{error}", level=logging.WARNING, error=error, status=error.status_code)
    return HTTPException(status_code=error.status_code, detail=str(error))


@router.get("/model", response_model=ModelStatus)
async def model_status(settings: Annotated[Settings, Depends(effective_chat_settings)]) -> ModelStatus:
    # 仅检查配置是否齐全，不请求中转站、不消耗额度，也不返回认证信息。
    return ModelStatus(configured=settings.model_configured, model=settings.model_name or None,
                       timeout_seconds=settings.model_timeout_seconds, analyst_pass=settings.chat_analyst_pass)


@router.get("/chat/usage")
async def chat_usage_report(response: Response, settings: Annotated[Settings, Depends(effective_chat_settings)]) -> dict:
    """最近若干次回答的延迟、token、工具使用与（配置了价格时的）成本；只读归档，不改任何记录。"""
    response.headers["Cache-Control"] = "no-store"
    try:
        return chat_usage.report(input_price=settings.chat_price_input_per_million,
                                 output_price=settings.chat_price_output_per_million)
    except (OSError, ValueError, TypeError, KeyError):
        event(logger, "chat.usage", "聊天用量无法读取", level=logging.WARNING)
        raise HTTPException(status_code=503, detail="暂时无法统计聊天用量。",
                            headers={"Cache-Control": "no-store"}) from None


@router.post("/chat", response_model=AnalysisResponse)
async def send_chat(request: ChatRequest, settings: Annotated[Settings, Depends(effective_chat_settings)], http: Request) -> ChatResponse:
    try:
        jobs = getattr(http.app.state, "memory_jobs", None)
        return await chat(request, settings, jobs) if jobs is not None else await chat(request, settings)
    except ModelError as error:
        raise _rejected(error) from None


@router.post("/chat/stream")
async def stream_chat(request: ChatRequest, settings: Annotated[Settings, Depends(effective_chat_settings)], http: Request) -> StreamingResponse:
    """逐段推送回答（SSE）。开始推送前的错误仍用 HTTP 状态码返回，之后的错误以 error 事件返回。"""
    try:
        jobs = getattr(http.app.state, "memory_jobs", None)
        events = await prepare_stream(request, settings, jobs) if jobs is not None else await prepare_stream(request, settings)
    except ModelError as error:
        raise _rejected(error) from None
    return ClosingStreamingResponse(events, media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
