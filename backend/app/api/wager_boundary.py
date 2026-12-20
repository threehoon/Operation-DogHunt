"""Shared loopback and JSON body limits for ledger and statistics APIs."""

import re
from ipaddress import ip_address
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

WAGER_PREFIX = "/api/wagers"
STATISTICS_PREFIX = "/api/statistics"
ANALYST_PREFIX = "/api/analyst"
PREDICTION_PREVIEW_PREFIX = "/api/v1/predictions/preview"
MAX_BODY = 16 * 1024
MAX_RECONCILIATION_BODY = 64 * 1024
_AUTHORITY = re.compile(r"(?:[A-Za-z0-9.]+|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?")
_ORIGIN = re.compile(r"(https?)://(.+)")
_DEV_HOSTS = {"localhost", "127.0.0.1", "::1"}
_DEV_PORTS = {4173, 5173}


def _loopback(host: str) -> bool:
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def _host(authority: str, scheme: str) -> tuple[str, int] | None:
    if not _AUTHORITY.fullmatch(authority):
        return None
    try:
        parsed = urlsplit(f"{scheme}://{authority}")
        host, port = parsed.hostname, parsed.port
    except ValueError:
        return None
    if host is None or (host != "localhost" and not _loopback(host)) or port == 0:
        return None
    return host, port if port is not None else (443 if scheme == "https" else 80)


def _local(scope: Scope, headers: Headers, writes: bool) -> bool:
    client = scope.get("client")
    hosts = headers.getlist("host")
    if not client or not _loopback(client[0]) or len(hosts) != 1:
        return False
    scheme = scope.get("scheme", "http")
    host = _host(hosts[0], scheme)
    sites = headers.getlist("sec-fetch-site")
    if host is None or (sites and sites not in (["same-origin"], ["none"])):
        return False
    origins = headers.getlist("origin")
    if not origins:
        return not writes
    match = _ORIGIN.fullmatch(origins[0]) if len(origins) == 1 else None
    if match is None:
        return False
    origin_scheme, authority = match.groups()
    origin = _host(authority, origin_scheme)
    return origin is not None and (
        (origin_scheme == scheme and origin == host)
        or (origin_scheme == "http" and origin[0] in _DEV_HOSTS and origin[1] in _DEV_PORTS)
    )


def wager_error(status: int, code: str, detail: str, **extra) -> JSONResponse:
    return JSONResponse({"detail": detail, "code": code, **extra}, status_code=status)


class WagerBoundary:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not any(
            scope["path"] == prefix or scope["path"].startswith(prefix + "/")
            for prefix in (WAGER_PREFIX, STATISTICS_PREFIX, ANALYST_PREFIX, PREDICTION_PREVIEW_PREFIX)
        ):
            await self.app(scope, receive, send)
            return

        async def no_store(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["cache-control"] = "no-store"
            await send(message)

        headers = Headers(scope=scope)
        writes = scope["method"] not in {"GET", "HEAD", "OPTIONS"}
        if not _local(scope, headers, writes):
            await wager_error(403, "local_only", "个人账本只允许本机同源访问。")(scope, receive, no_store)
            return
        if not writes:
            if headers.get("content-length", "0") != "0" or "transfer-encoding" in headers:
                await wager_error(422, "validation_error", "查询请求不能携带请求体。")(scope, receive, no_store)
                return
            await self.app(scope, receive, no_store)
            return

        batch = scope["method"] == "POST" and scope["path"] == WAGER_PREFIX + "/reconciliations"
        limit = MAX_RECONCILIATION_BODY if batch else MAX_BODY
        types = headers.getlist("content-type")
        if len(types) != 1 or types[0].split(";", 1)[0].strip().lower() != "application/json":
            await wager_error(415, "invalid_content_type", "请提交 application/json。")(scope, receive, no_store)
            return

        # Enforce the received byte count even for chunked requests without a Content-Length.
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > limit:
                detail = f"请求体超过 {limit // 1024} KiB。"
                await wager_error(413, "payload_too_large", detail)(scope, receive, no_store)
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        async def replay():
            nonlocal body
            if body is None:
                return await receive()
            message = {"type": "http.request", "body": bytes(body), "more_body": False}
            body = None
            return message

        await self.app(scope, replay, no_store)
