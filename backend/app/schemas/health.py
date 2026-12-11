from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    app: str
    environment: Literal["development", "test", "production"]
    version: str


class DatabaseHealth(BaseModel):
    status: Literal["ok", "down"]
    url: str = Field(description="去掉密码的连接串")
    latency_ms: int
    revision: str | None = Field(default=None, description="Alembic 当前版本；还没跑迁移时为空")
    error: str | None = Field(default=None, description="连接失败原因（已脱敏）")


class ComponentHealth(BaseModel):
    status: Literal["ok", "down", "fake", "configured", "not_configured", "not_loaded"]
    detail: str | None = None


class VectorHealth(BaseModel):
    status: Literal["ok", "down", "not_initialized", "fake"] = Field(
        description="ok 可用；down 连不上、超时、维度不符或集合未加载；not_initialized 缺少向量表或旧集合；"
                    "fake 用的是内存假实现（DOGHUNT_VECTORSTORE_PROVIDER=fake）")
    provider: Literal["pgvector", "milvus", "fake"]
    uri: str = Field(description="去掉账号、密码和查询参数的地址；不含 token")
    latency_ms: int
    collections: dict[str, str | None] = Field(default_factory=dict, description="别名 → 实际集合名；别名不存在时为空")
    dim: int | None = Field(default=None, description="配置的向量维度（DOGHUNT_EMBEDDING_DIM）；检查向量表或旧集合后返回，"
                                                      "维度不一致时 status=down；连不上或未初始化时为空；fake 时为配置值")
    error: str | None = Field(default=None, description="失败原因（已脱敏）")
    detail: str | None = None


class StorageHealthResponse(BaseModel):
    status: Literal["ok", "degraded"] = Field(
        description="database 为 down、vector 为 down / not_initialized 或 embedding 为 down 时为 degraded")
    database: DatabaseHealth
    vector: VectorHealth
    milvus: VectorHealth | None = None  # Compatibility for existing Milvus and fake clients.
    embedding: ComponentHealth
