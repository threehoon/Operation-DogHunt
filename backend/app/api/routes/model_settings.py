"""本机开发设置页的模型配置接口。"""

import logging
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.core.config import Settings, get_settings
from app.services.model_settings import ModelSettingsError, chat_settings, read_profiles, update_profiles

router = APIRouter(prefix="/model/settings", tags=["model settings"])
logger = logging.getLogger(__name__)
BaseSettings = Annotated[Settings, Depends(get_settings)]
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
MAX_REQUEST_BYTES = 8192


def _local_only(request: Request, settings: Settings) -> None:
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    try:
        local_host = urlsplit(f"//{host}").hostname in LOOPBACK if host else False
        # Vite 更改转发的 Host。其他浏览器来源必须与后端自身同源。
        origins = {f"{request.url.scheme}://{host}"} | {
            f"http://{hostname}:{port}" for hostname in ("127.0.0.1", "localhost", "[::1]") for port in (5173, 4173)
        }
        if (settings.environment == "development" and request.client and request.client.host in LOOPBACK
                and local_host and request.headers.get("sec-fetch-site") in (None, "same-origin", "none")
                and (origin in origins or (origin is None and request.method == "GET"))):
            return
    except ValueError:
        pass
    raise HTTPException(status_code=403, detail="模型设置仅在本机开发模式下可用。")


def effective_chat_settings(settings: BaseSettings) -> Settings:
    try:
        return chat_settings(settings)
    except ModelSettingsError:
        logger.warning("本机模型配置无法读取，聊天使用后台默认模型。")
        return settings


@router.get("")
def list_model_settings(request: Request, response: Response, settings: BaseSettings) -> dict:
    _local_only(request, settings)
    response.headers["Cache-Control"] = "no-store"
    try:
        return read_profiles(settings)
    except ModelSettingsError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from None


@router.post("")
async def change_model_settings(request: Request, response: Response, settings: BaseSettings) -> dict:
    _local_only(request, settings)
    response.headers["Cache-Control"] = "no-store"
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(status_code=415, detail="模型设置需要 JSON 请求。")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_REQUEST_BYTES:
            raise HTTPException(status_code=413, detail="模型配置内容过长。")
        body.extend(chunk)
    # 手动解析，避免 FastAPI 的默认校验错误把原始密钥回显。
    try:
        return await run_in_threadpool(update_profiles, settings, bytes(body))
    except ModelSettingsError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from None
