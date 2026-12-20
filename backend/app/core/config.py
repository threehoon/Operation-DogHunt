from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SPREAD_PILOT_LEDGER_PATH = BACKEND_ROOT.parent / "data" / "app" / "spread-pilot.sqlite3"
ModelProtocol = Literal["responses", "chat_completions", "anthropic_messages"]


class Settings(BaseSettings):
    # 配置文件仅定位本项目 backend/.env，模型凭证由用户提供，不从其他应用导入。
    model_config = SettingsConfigDict(
        env_file=BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        env_prefix="DOGHUNT_",
        extra="ignore",
        populate_by_name=True,
    )

    app_name: str = "Operation DogHunt"
    environment: Literal["development", "test", "production"] = "development"
    model_base_url: str = ""
    model_api_key: SecretStr = SecretStr("")
    model_name: str = ""
    model_protocol: ModelProtocol = "responses"
    model_profiles_path: Path = BACKEND_ROOT.parent / "data" / "app" / "model-settings.json"
    model_reasoning_effort: Literal["none", "minimal", "low", "medium", "high", "xhigh"] | None = "high"
    model_extra_headers: SecretStr = SecretStr("{}")
    model_timeout_seconds: int = Field(default=120, ge=5, le=300)
    model_max_output_tokens: int = Field(default=4096, ge=128, le=16384)

    spread_pilot_ledger_path: Path = DEFAULT_SPREAD_PILOT_LEDGER_PATH
    spread_pilot_book: str = Field(default="fanduel", pattern=r"^[a-z0-9_]{1,64}$")

    # 本机 PostgreSQL（deploy/compose.dev.yml）。密码只在 backend/.env；完整连接串只在内存里拼。
    db_host: str = "127.0.0.1"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_user: str = "doghunt"
    db_password: SecretStr = SecretStr("")
    db_name: str = "doghunt"
    # 可选覆盖，主要给测试用 SQLite；填了就不再用上面五项拼接。
    database_url_override: SecretStr = Field(default=SecretStr(""), validation_alias="DOGHUNT_DATABASE_URL")
    db_pool_size: int = Field(default=5, ge=1, le=20)
    db_pool_timeout_seconds: int = Field(default=10, ge=1, le=60)
    db_statement_timeout_ms: int = Field(default=2000, ge=100, le=60000)
    db_echo: bool = False
    # 启动时做一次 SELECT 1（最多等 1 秒，失败只记 warning）；离线测试强制关闭。
    db_startup_check: bool = True

    # 本机 Milvus standalone（开发文档第 8、12.2 节）。代码只用别名，集合名由别名前缀 + 版本号拼出，只在初始化时用。
    # DOGHUNT_MILVUS_PORT / DOGHUNT_MILVUS_HEALTH_PORT 只给编排和 make storage-check 用，不进这里。
    milvus_uri: str = "http://127.0.0.1:19530"
    milvus_token: SecretStr = SecretStr("")  # 本机无认证；以后启用认证再填，启动时登记脱敏
    milvus_db_name: str = "default"
    milvus_child_alias: str = Field(default="doghunt_memory_child", pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,200}$")
    milvus_parent_alias: str = Field(default="doghunt_memory_parent", pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,200}$")
    milvus_timeout_seconds: float = Field(default=2, gt=0, le=60)
    milvus_collection_version: str = Field(default="v1", pattern=r"^[A-Za-z0-9_]{1,32}$")
    # 启动时连一次 Milvus 并按需 load（最多等 1 秒，失败只记 warning）；离线测试强制关闭。
    milvus_startup_check: bool = True
    vectorstore_provider: Literal["pgvector", "milvus", "fake"] = "pgvector"
    # 向量维度，必须与 Milvus 集合一致（BGE-M3 为 1024）；不一致时初始化报错退出，不自动重建。
    embedding_dim: int = Field(default=1024, ge=1, le=32768)
    embedding_provider: Literal["local", "http", "fake"] = "local"
    embedding_model: str = "BAAI/bge-m3"
    embedding_device: Literal["cpu", "mps"] = "cpu"
    embedding_wait_for_warmup: bool = False
    embedding_batch_size: int = Field(default=8, ge=1, le=256)
    embedding_max_tokens: int = Field(default=512, ge=1, le=8192)
    embedding_http_url: str = ""
    embedding_http_api_key: SecretStr = SecretStr("")
    embedding_http_timeout_seconds: float = Field(default=10, gt=0, le=120)
    # 默认关聊天记忆读取与自动抽取；定期整理已有记忆由独立开关控制。
    memory_mode: Literal["off", "shadow", "on"] = "off"
    memory_write: bool = False
    memory_explicit_preferences: bool = False
    memory_parent_recall: Literal["off", "boost", "filter"] = "off"
    memory_recall_top_k: int = Field(default=8, ge=1, le=100)
    memory_min_score: float = Field(default=0.35, ge=-1, le=1)
    memory_budget_chars: int = Field(default=1500, ge=1, le=100000)
    memory_timeout_ms: int = Field(default=800, ge=1, le=60000)
    memory_query_context_chars: int = Field(default=200, ge=0, le=10000)
    memory_write_queue_size: int = Field(default=5, ge=1, le=1000)
    memory_shutdown_wait_seconds: float = Field(default=5, ge=0, le=60)
    memory_maintenance_enabled: bool = True
    memory_maintenance_hours: int = Field(default=24, ge=1, le=8760)
    # Agent 模式：先让模型调只读工具取数据，再带着工具结果作答。默认关闭，关闭时聊天仍是单次调用。
    chat_agent_mode: bool = False
    # 两段式分析：有分析卡时先让模型在后台产出内部推演备忘录，再据此写给用户看的回答。
    # 默认开启；Agent 模式自身会多轮推理，开启时不叠加这一段。
    chat_analyst_pass: bool = True
    # 独立于聊天诊断日志和记忆。完成正式档案迁移后才可按需开启。
    forecast_archive: bool = False
    # 实验室审核簿与正式引用名单分别指定。默认均不接入。
    research_journal: Path | None = None
    research_publications: Path | None = None
    research_inputs: Path | None = None
    research_releases: Path | None = None
    # 仅刷新赛季比分和球员终场统计，独立于预测和赛后学习。
    player_daily_auto: bool = False
    # 每日自动预测：后台只处理当前美东比赛日。默认关闭；模型调用还需授权说明，按美东自然日限次。
    forecast_learning: bool = False
    forecast_learning_fetch: bool = False
    forecast_learning_stats: bool = False
    forecast_learning_ai: bool = False
    forecast_learning_approval_ref: str = ""
    forecast_learning_interval_seconds: int = Field(default=900, ge=300, le=86400)
    forecast_daily_auto: bool = False
    forecast_daily_max_calls: int = Field(default=20, ge=1, le=10000)
    forecast_daily_currency: str = Field(default="CNY", pattern=r"^[A-Z]{3}$")
    forecast_daily_approval_ref: str = Field(default="", max_length=160)
    forecast_daily_interval_seconds: float = Field(default=25, ge=5, le=300)
    forecast_daily_workers: int = Field(default=2, ge=1, le=3)

    @field_validator('research_journal', 'research_publications', 'research_inputs', 'research_releases', mode='before')
    @classmethod
    def blank_research_path(cls, value):
        # Path('') points to the working directory. Empty overrides explicitly disable local inputs.
        return None if isinstance(value, str) and not value.strip() else value

    # 只读工具现在有 9 个（含联网的 web_fact），上限低于 9 时模型会在取到效率、伤病这类关键表之前
    # 就把额度用完，然后只能按分析卡的推算作答。默认给 10：九个各取一次，再留一次「看过结果补一次」的余量。
    chat_agent_max_tool_calls: int = Field(default=10, ge=1, le=20)
    # 含最后作答那一轮，所以决策轮是 max_rounds - 1 次。模型常把工具分两三次要：先本地、再联网、
    # 再补一次，只给 3 次决策轮就会在轮次上被截断（2026-12-02 带联网的真实试跑正好用完），默认 5。
    chat_agent_max_rounds: int = Field(default=5, ge=1, le=6)
    # 成本面板用的价格（每百万 token）。留 0 表示不折算成本：页面只显示 token，不编一个钱数。
    chat_price_input_per_million: float = Field(default=0.0, ge=0)
    chat_price_output_per_million: float = Field(default=0.0, ge=0)
    # 受限联网：只查四类时效事实（伤病、首发轮换、交易签约、赛程变动），结果带来源等级。
    # 提供方或 Key 留空时不发任何请求，工具直接回「未配置」，不会偷偷改成用模型自己的印象作答。
    web_search_provider: Literal["", "tavily", "brave"] = ""
    injury_fallback: bool = True
    web_search_api_key: SecretStr = SecretStr("")
    web_search_timeout_seconds: float = Field(default=12, gt=0, le=60)
    # 一次回答最多联网 3 次：查多了既慢又容易把网页说法当依据。
    chat_agent_max_web_calls: int = Field(default=3, ge=1, le=10)
    # 后台推演阶段的自主联网：模型判断资料不够或时效信息会改变判断时自行检索，过程和来源不展示给用户。
    # 次数是硬上限；轮次是允许发起检索的决策轮数，之后强制产出备忘录。
    chat_analyst_max_web_calls: int = Field(default=4, ge=1, le=10)
    chat_analyst_max_web_rounds: int = Field(default=2, ge=1, le=4)
    # 后台推演总时限（含联网与多轮决策）。实际取 min(本值, model_timeout_seconds)，
    # 保证推演加最终回答不超过网页按两倍单次超时计算的等待上限。
    chat_analyst_timeout_seconds: float = Field(default=120, gt=0, le=600)

    @property
    def database_url(self) -> SecretStr:
        override = self.database_url_override.get_secret_value().strip()
        if override:
            return SecretStr(override)
        # 用 quote(safe="") 而不是 quote_plus：SQLAlchemy 解析时用 unquote，"+" 不会还原成空格。
        user = quote(self.db_user, safe="")
        password = quote(self.db_password.get_secret_value(), safe="")
        name = quote(self.db_name, safe="")
        auth = f"{user}:{password}" if password else user
        return SecretStr(f"postgresql+psycopg://{auth}@{self.db_host}:{self.db_port}/{name}")

    @property
    def model_configured(self) -> bool:
        return bool(
            self.model_base_url.strip()
            and self.model_api_key.get_secret_value().strip()
            and self.model_name.strip()
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
