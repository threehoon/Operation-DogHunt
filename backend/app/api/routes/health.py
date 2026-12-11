from typing import Annotated

from fastapi import APIRouter, Depends

from app import __version__
from app.core.config import Settings, get_settings
from app.db.session import check_database
from app.integrations.embeddings import embedding_state
from app.integrations.vectorstore import get_vector_store
from app.schemas.health import ComponentHealth, DatabaseHealth, HealthResponse, VectorHealth, StorageHealthResponse

router = APIRouter(tags=["health"])

# 计入整体 degraded 的 Milvus 状态。fake 是配置选择（离线测试、本机不用向量库），不算故障。
VECTOR_DEGRADED = frozenset({"down", "not_initialized"})


@router.get("/health", response_model=HealthResponse, summary="检查后端是否运行")
def health(settings: Annotated[Settings, Depends(get_settings)]) -> HealthResponse:
    # 只说明应用进程可响应，不代表数据库、盘口或 GPT 已连通。
    return HealthResponse(
        app=settings.app_name,
        environment=settings.environment,
        version=__version__,
    )


@router.get("/health/storage", response_model=StorageHealthResponse, summary="检查数据库、向量库与嵌入状态")
def storage_health() -> StorageHealthResponse:
    """检查真实数据库、向量列和嵌入状态。组件故障时通过 degraded 标识。"""
    db = check_database()
    database = DatabaseHealth(
        status="ok" if db.ok else "down",
        url=db.url,
        latency_ms=db.latency_ms,
        revision=db.revision,
        error=db.error,
    )
    vector = get_vector_store().check()
    vector_health = VectorHealth(
        status=vector.status,
        provider=vector.provider,
        uri=vector.uri,
        latency_ms=vector.latency_ms,
        collections=vector.collections,
        dim=vector.dim,
        error=vector.error,
        detail=vector.detail,
    )
    embedding_status, embedding_detail = embedding_state()
    degraded = not db.ok or vector.status in VECTOR_DEGRADED or embedding_status == "down"
    return StorageHealthResponse(
        status="degraded" if degraded else "ok",
        database=database,
        vector=vector_health,
        milvus=vector_health if vector.provider != "pgvector" else None,
        embedding=ComponentHealth(status=embedding_status, detail=embedding_detail),
    )
