"""应用入口：只组装配置和接口，业务处理放在 services 中。"""

import asyncio
import json
import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.api.router import api_router
from app.api.routes.bankroll import router as bankroll_router
from app.api.routes.candidates import router as candidates_router
from app.api.routes.comparison import router as comparison_router
from app.api.routes.comparison_rules import router as rules_router
from app.api.routes.evaluation import router as evaluation_router
from app.api.routes.evolution import router as evolution_router
from app.api.routes.notes import router as notes_router
from app.api.routes.references import router as references_router
from app.api.routes.scoring import router as scoring_router
from app.api.routes.statistics import router as statistics_router
from app.api.routes.timeline import router as timeline_router
from app.api.routes.analyst import router as analyst_router
from app.api.routes.wagers import router as wagers_router
from app.api.wager_boundary import WagerBoundary
from app.core import applog
from app.core.config import get_settings
from app.core.trace_middleware import TraceMiddleware
from app.db.session import check_database, dispose_engine, register_database_secrets
from app.integrations.embeddings import EmbeddingUnavailable, get_embedder
from app.integrations.vectorstore import close_vector_store, get_vector_store, register_vectorstore_secrets
from app.services.memory.recall import recall_memory
from app.tasks.forecast_daily import ForecastDailyJob
from app.services.forecast.learning.job import LearningJob
from app.tasks.memory_jobs import MemoryJobs
from app.tasks.player_daily import PlayerDailyJob

logger = logging.getLogger(__name__)
STARTUP_DB_CHECK_SECONDS = 1
STARTUP_VECTOR_CHECK_SECONDS = 1


def _register_known_secrets() -> None:
    """启动时把已配置的密钥值登记给脱敏过滤；读不到的跳过，之后各调用处读取时还会再登记。"""
    settings = get_settings()
    applog.register_secret(settings.model_api_key.get_secret_value())
    try:
        extra = json.loads(settings.model_extra_headers.get_secret_value())
        for value in extra.values() if isinstance(extra, dict) else []:
            applog.register_secret(value if isinstance(value, str) else None)
    except ValueError:
        pass
    register_database_secrets(settings)
    register_vectorstore_secrets(settings)
    applog.register_secret(settings.embedding_http_api_key.get_secret_value())
    from app.integrations import balldontlie, dunkapi, local_keys
    for name in (balldontlie.KEY_NAME, dunkapi.KEY_NAME, "THE_ODDS_API_KEY"):
        try:
            applog.register_secret(local_keys.read_key(name))
        except ValueError:
            pass


async def _startup_database_check() -> None:
    """启动时做一次 SELECT 1，最多等 1 秒；连不上只记 warning，不阻止启动。"""
    if not get_settings().db_startup_check:
        return
    try:
        status = await asyncio.wait_for(asyncio.to_thread(check_database), timeout=STARTUP_DB_CHECK_SECONDS)
    except TimeoutError:
        applog.event(logger, "db.startup", f"数据库 {STARTUP_DB_CHECK_SECONDS} 秒内没有响应，先不连库启动",
                     level=logging.WARNING, ok=False, reason="timeout")
        return
    if status.ok:
        applog.event(logger, "db.startup", f"数据库可连接：{status.url}", ok=True, url=status.url,
                     revision=status.revision, ms=status.latency_ms)
    else:
        applog.event(logger, "db.startup", f"数据库连不上，先不连库启动：{status.error}", level=logging.WARNING,
                     ok=False, url=status.url, reason=status.error)


async def _startup_vector_check() -> None:
    settings = get_settings()
    provider = settings.vectorstore_provider
    label = "Milvus" if provider == "milvus" else provider
    if provider == "fake" or (provider == "milvus" and not settings.milvus_startup_check):
        return
    try:
        status = await asyncio.wait_for(asyncio.to_thread(get_vector_store().ensure_loaded),
                                        timeout=STARTUP_VECTOR_CHECK_SECONDS)
    except TimeoutError:
        applog.event(logger, f"{provider}.startup", f"{label} {STARTUP_VECTOR_CHECK_SECONDS} 秒内没有响应，先不用语义召回启动",
                     level=logging.WARNING, ok=False, reason="timeout")
        return
    detail = f"{label} 可用" if status.ok else f"{label} {status.status}，先不用语义召回启动：{status.error or status.detail}"
    applog.event(logger, f"{provider}.startup", detail,
                 level=logging.INFO if status.ok else logging.WARNING, ok=status.ok, uri=status.uri,
                 collections=status.collections, ms=status.latency_ms)


async def _startup_embedding_warmup() -> None:
    settings = get_settings()
    if settings.memory_mode == "off" or settings.embedding_provider != "local":
        return
    embedder = get_embedder(settings)

    if settings.embedding_wait_for_warmup:
        # Exercise the same worker, database queries and local encoder as a real chat.
        # Reading the notes has no side effects. Only report readiness, never their contents.
        startup = settings.model_copy(update={"memory_timeout_ms": 60000})
        result = await recall_memory(startup, "请找一条以前记录的比赛复盘，供回答问题时参考。")
        ok = result.reason in (None, "empty")
        applog.event(logger, "embedding.warmup", "启动时试运行记忆检索", ok=ok,
                     level=logging.INFO if ok else logging.WARNING, ms=result.elapsed_ms, reason=result.reason)
        return

    def run() -> None:
        try:
            embedder.embed_query("查询一条历史比赛笔记")
            applog.event(logger, "embedding.warmup", "本机嵌入模型已完成首次编码", ok=True)
        except EmbeddingUnavailable as exc:
            applog.event(logger, "embedding.warmup", str(exc), level=logging.WARNING, ok=False)

    threading.Thread(target=run, name="doghunt-embed-warmup", daemon=True).start()


@asynccontextmanager
async def lifespan(application: FastAPI):
    # 只有后端真正启动时才写日志文件和聊天存档；离线测试用 ASGITransport 不触发这里。
    _register_known_secrets()
    applog.configure_files()
    jobs = MemoryJobs(get_settings())
    application.state.memory_jobs = jobs
    daily = ForecastDailyJob(get_settings())
    learning = LearningJob(get_settings())
    players = PlayerDailyJob(get_settings())
    application.state.forecast_daily_job = daily
    try:
        await _startup_database_check()
        await _startup_vector_check()
        await _startup_embedding_warmup()
        jobs.start()
        daily.start()
        learning.start()
        players.start()
        yield
    finally:
        await players.close()
        await learning.close()
        await daily.close()
        application.state.forecast_daily_job = None
        await jobs.close()
        application.state.memory_jobs = None
        dispose_engine()
        close_vector_store()
        applog.shutdown_files()


def create_app() -> FastAPI:
    applog.configure_console()
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version=__version__,
        description="NBA 聊天助手后端：服务检查、中转模型配置状态与聊天。",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    application.add_middleware(WagerBoundary)
    application.add_middleware(TraceMiddleware)
    application.include_router(api_router, prefix="/api/v1")
    application.include_router(wagers_router)
    application.include_router(statistics_router)
    application.include_router(bankroll_router)
    application.include_router(scoring_router)
    application.include_router(references_router)
    application.include_router(comparison_router)
    application.include_router(rules_router)
    application.include_router(evaluation_router)
    application.include_router(timeline_router)
    application.include_router(notes_router)
    application.include_router(candidates_router)
    application.include_router(evolution_router)
    application.include_router(analyst_router)
    return application


app = create_app()
