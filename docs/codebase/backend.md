# 后端服务｜模块子块

[返回父块](../../CODEBASE.md)

| 项目 | 当前记录 |
| --- | --- |
| 模块标识 | backend |
| 核对日期 | 2026-12-05 仅复核试点路由（`bebf959` 加本轮未提交改动）；模型管理和三种模型协议沿用 2026-12-01 核对。其他范围沿用历史记录。 |
| 核对范围 | 应用骨架（`main.py`、`core/config.py`、`api/router.py`）、健康检查和模型状态路由、`schemas/`、`integrations/llm.py`、预留目录、`pyproject.toml`、`.env.example`、`Makefile`；聊天、数据源、功能块、日志各自见下级子块；本机 `backend/.env` 的实际值未核对 |
| 实现状态 | 部分实现：FastAPI 应用、健康检查（含存储就绪检查，Milvus 为真实状态）、模型连接、聊天、盘口和后台取数、调用日志已实现；数据库迁移到 `0002`（五张记忆表）、记忆读写接口和 Milvus 连接已实现；记忆召回与自动抽取均默认关闭；正式预测保存和通用任务框架未实现 |
| 验证程度 | 2026-11-17 本轮运行验证（P4 复核修复后，实现方运行的 `coding_check`）：302 项离线测试通过（10 项集成默认跳过），真实 Postgres 集成 6 项、真实 Milvus 集成 4 项通过；真实模型和真实外部 API 只有历史记录，本轮未调用 |

## 负责什么

FastAPI 是提供后端接口的 Python 框架。后端提供：
- 连通检查、存储就绪检查（PostgreSQL 与 Milvus）和模型状态；
- 长期记忆列表、详情和管理动作（编辑、确认、停用、忘记、恢复）；聊天召回与异步抽取各自默认关闭。写入、维护与重建见[存储子块](storage.md)；
- 经中转站调用模型的聊天；
- 盘口快照读取和手动更新，以及更新后在后台补取赛程、伤病、实力和效率；
- `GET /api/v1/predictions/spread-pilot` 读取本机 SQLite 的 [全场让分台账](spread-pilot.md)，按清单合格样本汇总；`include_score_status=true` 加入未结算场次的比分就绪状态。候选与锁定共用本地赛前快照选择；浏览器锁定提交两份来源指纹，若已变化则拒绝写入。路径、平台由 `Settings.spread_pilot_ledger_path`、`spread_pilot_book` 配置。
- `GET /api/v1/predictions/calibration` 按把握档位（高/中/低 × 让分、总分）给出样本、胜负走、命中率与平均误差：读 `data/traces/*.json` 的分析卡与 `data/season/*/season.json` 的最终比分，只读、不改台账，响应带 `Cache-Control: no-store`（成功与 503 都带），读取失败 503；`counts.settled` 是样本条数、`counts.games` 是场次。实现见 [services/calibration.py](../../backend/app/services/calibration.py)。
- `GET /api/v1/chat/usage` 返回聊天用量面板数据：读 `data/traces/*.json` 里最近 50 次完成的回答，算平均与最慢耗时、首字延迟、输入输出 token、各工具调用次数；配置了 `chat_price_*_per_million` 时折算成本（任一侧配价即按各自单价算、没配的那侧按 0；两侧都没配才是 `null`），窗口按最近 50 次已完成的回答计，断连记录不占名额，响应带 `Cache-Control: no-store`，读取失败 503。实现见 [services/chat/usage.py](../../backend/app/services/chat/usage.py)。
- 调用日志查询。

所有接口都挂在 `/api/v1` 下，接口说明在 `/api/docs`。聊天除了 `web_fact`（受限联网，只查伤病/首发/交易/赛程四类、按域名分 A/B/C 级）以外只读网站已保存的数据。本块只写应用骨架、配置和模型连接，其余内容拆到下级子块：

| 子块 | 内容 |
| --- | --- |
| [聊天与提示词](chat.md) | `/chat`、`/chat/stream`、资料组装、服务端分析卡、提示词版本与锁文件 |
| [外部数据与后台取数](data-sources.md) | `/odds` 路由、盘口表、BALLDONTLIE 赛程和整季比分、DunkAPI 伤病和球队效率、盘口信号 |
| [功能块框架](blocks.md) | `services/analysis` 四层检查框架和实力块草稿（暂无调用入口） |
| [调用日志](logs.md) | 调用编号、结构化日志、聊天存档、`/logs` 接口和前端查看页 |
| [盘口取数工具](odds.md) | `scripts/fetch_nba_odds.py` 和 The Odds API 取数 |
| [本机开发存储](storage.md) | `deploy/compose.dev.yml` 的 PostgreSQL + Milvus 容器、`make storage-*`、`scripts/check_storage.py`；后端的数据库连接（`db/`）、Alembic 迁移、`/health/storage`；记忆表、仓储、`/memory` 接口、父块种子；向量库封装与 `make memory-init` |

## 到哪里找实现

| 源码或配置 | 入口或关键符号 | 用途 |
| --- | --- | --- |
| [main.py](../../backend/app/main.py) | `create_app`、`lifespan`、`_register_known_secrets`、`_startup_database_check`、`app` | 创建应用，挂中间件和路由；启动时登记密钥（含数据库密码、Milvus token）、打开日志文件、各做一次最多 1 秒的连库检查和 Milvus 检查（`_startup_milvus_check`，见 [storage](storage.md)）；退出时释放连接池并关闭向量库连接 |
| [config.py](../../backend/app/core/config.py) | `Settings`、`get_settings`、`model_configured`、`database_url` | 读取基础配置、模型配置、数据库配置和 Milvus 配置（`db_*`、`milvus_*`、`vectorstore_provider`、`embedding_dim` 见 [storage](storage.md)） |
| [router.py](../../backend/app/api/router.py) | `api_router` | 注册 health、odds、chat、logs、memory 与 model settings 路由 |
| [routes/health.py](../../backend/app/api/routes/health.py) / [schemas/health.py](../../backend/app/schemas/health.py) | `GET /health`、`HealthResponse`；`GET /health/storage`、`StorageHealthResponse` | `/health` 返回 status "ok"、app、environment、version（`__version__ = "0.1.0"`），不查存储；`/health/storage`（数据库与 Milvus 真实状态）见 [storage](storage.md) |
| [routes/chat.py](../../backend/app/api/routes/chat.py) | `GET /model`、`ModelStatus` | 返回是否已配置、模型名和超时秒数，不请求中转站；聊天路由见 [chat.md](chat.md) |
| [schemas/chat.py](../../backend/app/schemas/chat.py) | `ChatMessage`、`OddsSelection`、`ChatRequest`、`ChatResponse` | 聊天请求和回复的字段限制 |
| [schemas/odds.py](../../backend/app/schemas/odds.py) | `OddsBoard`、`OddsEvent`、`OddsBookmaker` | 来源、采集时间、新鲜度、比赛、平台、玩法、盘口和十进制赔率；不返回 Key 或路径 |
| [routes/model_settings.py](../../backend/app/api/routes/model_settings.py) / [services/model_settings.py](../../backend/app/services/model_settings.py) | `GET/POST /model/settings`、`chat_settings` | 本机开发模式列出、新增、修改、切换或删除聊天模型配置。后端原子写入 Git 忽略的 `data/app/model-settings.json`，文件权限 `0600`。API 不回显密钥，生产模式不读取配置文件 |
| [llm.py](../../backend/app/integrations/llm.py) | `stream_model`、`request_model`、`TextDelta`、`ModelError` | 适配 Responses、Chat Completions 和 Anthropic Messages 的流式回答 |
| [routes/memory.py](../../backend/app/api/routes/memory.py) / [schemas/memory.py](../../backend/app/schemas/memory.py) | `GET /memory`、`GET /memory/children/{child_id}`；`MemoryTreeResponse` | 只读；返回 `{parents, children, log}`，字段对齐前端 `types/memory.ts`；数据库不可用 503，不存在 404；详情见 [storage](storage.md) |
| [embeddings.py](../../backend/app/integrations/embeddings.py) | `get_embedder`、`embedding_state` | 本机/HTTP/假嵌入，按选择惰性使用；健康状态不发嵌入请求。见 [storage](storage.md) |
| [vectorstore.py](../../backend/app/integrations/vectorstore.py) | `get_vector_store`、`MilvusVectorStore`、`FakeVectorStore` | 向量库封装，业务代码只经它访问 Milvus；详情见 [storage](storage.md) |
| [pyproject.toml](../../backend/pyproject.toml) | `requires-python`、`dependencies` | Python 3.12 起；依赖 alembic（>=1.14,<2）、fastapi、httpx、jsonschema（>=4.23,<5）、psycopg[binary]（>=3.2,<4）、pydantic-settings、pymilvus（>=2.5.18,<2.6）、sqlalchemy（>=2.0.36,<2.1）、uvicorn；`[tool.uv] package = false`；具体版本见 uv.lock（2026-11-16 锁定 alembic 1.20.1、psycopg 3.3.9、sqlalchemy 2.0.57；2026-11-17 锁定 pymilvus 2.5.18，连带 pandas、pyarrow、grpcio、milvus-lite、faiss-cpu 等，体积大） |
| [backend/.env.example](../../backend/.env.example) | `DOGHUNT_*` | 模型和基础配置示例；开发存储的密码、端口、数据库连接变量与 Milvus 连接变量（见 [storage](storage.md)） |
| [Makefile](../../Makefile) | `make setup`、`make backend`；`storage-*`、`db-migrate`、`db-current`、`memory-init`、`memory-seed` 见 [storage](storage.md) | 安装依赖；在 127.0.0.1:8000 启动并自动重载 |
| [models](../../backend/app/models/__init__.py)、[repositories](../../backend/app/repositories/memory.py)、[services/memory](../../backend/app/services/memory/__main__.py) | 记忆表模型、仓储、父块目录、命令行与 Milvus 初始化（P3、P4） | 见 [storage](storage.md) |
| [tasks](../../backend/app/tasks/__init__.py) | 只有文档字符串 | 预留目录 |

## 输入、输出和依赖

- 启动：`create_app` 先配置控制台日志，再创建 FastAPI（文档 `/api/docs`，接口格式 `/api/openapi.json`）。随后挂上 `TraceMiddleware`（见 [调用日志](logs.md)），并以 `/api/v1` 注册路由。
- `lifespan` 启动时：
  - 登记需要脱敏的已知密钥：模型 Key、附加请求头的值，以及用 `local_keys.read_key` 读到的 BALLDONTLIE、DunkAPI、The Odds API 三个 Key；
  - 打开按天日志文件。

  退出时关闭日志文件。
- 配置（`Settings`）：前缀 `DOGHUNT_`，读 `backend/.env`，忽略多余变量。

  | 字段 | 默认或限制 |
  | --- | --- |
  | app_name | "Operation DogHunt" |
  | environment | development / test / production |
  | model_base_url、model_name | 无默认；`model_configured` 要求地址、Key、模型名都有 |
  | model_api_key | SecretStr |
  | model_reasoning_effort | none / minimal / low / medium / high / xhigh，默认 high |
  | model_extra_headers | SecretStr，JSON 文本，默认 "{}" |
  | model_timeout_seconds | 默认 120，范围 5–300 |
  | model_max_output_tokens | 默认 4096，范围 128–16384；思考 token 也计入 |
  | db_host、db_port、db_user、db_password、db_name 等 | 数据库连接，见 [storage](storage.md)；`DOGHUNT_DATABASE_URL` 可整体覆盖 |
  | milvus_uri、milvus_token 等、vectorstore_provider、embedding_dim | Milvus 连接与维度，见 [storage](storage.md)；默认 `http://127.0.0.1:19530`、`milvus`、1024 |

  `get_settings` 有 lru_cache，改配置后要重启后端。
- `backend/.env` 提供默认模型。本机开发时，网页启用的配置覆盖下一次聊天的地址、协议、模型和密钥。后台默认的额外请求头不继承给网页配置。已保存配置无法读取时，管理接口提示错误，聊天恢复后台默认。数据源 Key 仍取根目录 `.env.local`。
- 聊天请求限制（`schemas/chat.py`）：
  - 消息 1–41 条，user 和 assistant 交替，以 user 开头和结尾；单条 1–12000 字，合计不超过 60000 字；
  - `odds_selection` 的 `event_id`、`bookmaker_key` 各 1–200 字，不允许多余字段（多余时返回 422）。
- 依赖：[前端](frontend.md) 通过 Vite 代理调用这些接口；地址清单见 [API 清单](../api/README.md)。

## 模型连接（`integrations/llm.py`）

- 请求：
  - Responses 请求 `/responses`，Chat Completions 请求 `/chat/completions`，使用 Bearer 认证。Anthropic Messages 请求 `/messages`，使用 `x-api-key` 和 `anthropic-version`。
  - 后台默认 Responses 配置沿用 `reasoning.effort`。网页配置由供应商决定思考强度。
- 地址校验：只接受 https 或 http，不能带查询参数、片段或用户名。
- 不跟随重定向，连接超时 10 秒，总超时用 `asyncio.timeout` 控制。
- 不自动重试，也不自动降低思考强度。
- 体积上限：中转站返回普通 JSON 时最多 1MB，流式最多 2MB。
- 结果：`stream_model` 边收边产出 `TextDelta`，最后产出完整结果；`request_model` 收齐后返回。流式完成分别检查 `response.completed`、`finish_reason=stop` 加 `[DONE]`、`message_stop` 与有效的结束原因。截断或失败不交付完整结果。
- 错误对照（`ModelError`，默认 502）：

  | 情况 | 返回 |
  | --- | --- |
  | 401 / 403 | 提示检查 Key |
  | 429 | 429，提示额度不足或请求太频繁 |
  | 404 | 提示检查地址是否带 `/v1` |
  | 400 | 提示检查模型名和思考强度 |
  | 超时 | 504 |
  | `httpx.InvalidURL`（如代理变量 `NO_PROXY` 含 `::1/128`） | 503，提示检查代理环境变量并重启 |
  | 其他连接错误 | 连接失败提示 |

  解析错误只给安全提示，不转发中转站原文。
- 日志：`llm.start`、`llm.first_token`、`llm.done`（首字秒数、总秒数、输入、输出和思考 token）、`llm.http`（上游状态码）、`llm.error`。

## 已实现与缺口

| 能力 | 当前情况 | 依据 |
| --- | --- | --- |
| 应用、健康检查、模型状态 | 已实现；`/health` 不查外部服务或存储，`/health/storage` 查 Postgres 和 Milvus | `create_app`、`health`、`storage_health`、`model_status` |
| 模型连接 | 已实现，流式和完整返回两种 | `llm.py` |
| 聊天、盘口与后台取数、调用日志 | 已实现，见下级子块 | [chat](chat.md)、[data-sources](data-sources.md)、[logs](logs.md) |
| 功能块框架 | 部分实现，无调用入口 | [blocks](blocks.md) |
| 数据库和持久化 | 部分实现：PostgreSQL 迁移到 `0002`（五张记忆表）、仓储、只读记忆接口；Milvus 连接、集合初始化、健康检查（[storage](storage.md)）；向量还没有写入流程 | `db/`、`migrations/`、`models/memory.py`、`repositories/memory.py`、`vectorstore.py` |
| 通用任务、超时恢复、定期维护 | 未实现；只有盘口更新后的后台线程，没有持久任务和失败恢复 | `tasks`、[data-sources](data-sources.md) |
| 记忆召回、写入和正式预测保存 | 可选召回；完整聊天可排入异步抽取队列（默认关），一次聊天只提交一条抽取结果；正式预测保存后置 | [service.py](../../backend/app/services/chat/service.py) · [memory_jobs.py](../../backend/app/tasks/memory_jobs.py) |

## 验证记录

2026-12-01：`python -m unittest discover -s tests -q` 通过。`test_model_settings.py` 用临时文件核对配置生效、回退、密钥不回显、文件权限及访问限制，并用模拟上游验证流式协议。

| 日期 | 方式或命令 | 实际结果与边界 |
| --- | --- | --- |
| 2026-11-17 | `cd backend && uv run --locked python -m unittest discover -s tests`（`coding_check` 的 `backend-offline-tests`）；集成测试见 [storage](storage.md) | 本轮运行：`Ran 302 tests / OK (skipped=10)`（新增 `test_memory_store` 29、`test_memory_api` 9、`test_vectorstore` 50 项；10 项集成默认跳过） |
| 2026-11-16 | `cd backend && uv run --locked python -m unittest discover -s tests`；集成测试见 [storage](storage.md) | 历史：`Ran 208 tests / OK (skipped=4)`（新增 `test_db` 27 项，4 项集成默认跳过）；所有测试文件第一行导入 `_isolation`，不连真实库 |
| 2026-11-15 | `cd backend && uv run --locked python -m unittest discover -s tests` | 历史：`Ran 172 tests / OK`（blocks 41、chat 41、data_sources 12、logs 18、match_analysis 40、odds 20）；全部离线，不调真实模型或外部 API |
| 2026-11-15 | `uv run --locked python -m app.services.chat.prompt check` | 本轮运行：通过 |
| 2026-11-14 | 聊天流断开修复：临时撤回修复跑新增 3 项，并用 `curl` 请求 8000 和 5173 的 `/chat/stream` | 历史记录：撤回后 3 项报错，恢复后通过；带 `::1/128` 的后端 0.1 秒内返回 503 error 事件。在干净环境下真实调用 3 次（medium，选场掘金 vs 鹈鹕 FanDuel）：首字 8.2–12.0 秒，总用时 26.5–31.3 秒，输入 5106 token |
| 2026-11-11 | 真实中转与网页 | 历史记录：`gpt-6.1-sol` 返回成功，输入 246、输出 8 token；项目专用 Key 验证为输入 14358、输出 9 token（[交接](../handoff/2026-11-11-项目专用模型Key验证.md)） |
| 2026-11-11 | 项目骨架 HTTP 检查 | 历史记录：后端直连和前端转发的健康检查、`/api/docs` 均为 HTTP 200（[交接](../handoff/2026-11-11-Vue与FastAPI项目骨架.md)） |

启动命令为根目录 `make backend`，启动后可请求 `http://127.0.0.1:8000/api/v1/health`。首次运行先执行 `make setup`。

## 限制、未决事项与下一步

- `/health` 只说明应用能响应，不检查外部服务或存储；存储状态看 `/health/storage`。
- 并发限制只在单个进程内有效；盘口更新的锁和冷却也是。公网多进程部署前，需要另行设计认证和共享限流。
- 超时后中转站可能仍已计费。代码默认 120 秒、思考强度 high。旧文档记录本机 `.env` 自 2026-11-14 起为 240 秒、medium，本轮未核对。
- 运行环境里 `NO_PROXY` 含 `::1/128` 时，聊天会立即返回 503，要在去掉该项的终端里重启后端。在项目启动入口固定 NO_PROXY 的方案尚未实施。
- [routes/README.md](../../backend/app/api/routes/README.md) 写了 health、chat、memory，没写 odds 和 logs；[tests/README.md](../../backend/tests/README.md) 仍提到 ESPN（本次未改）。
- 数据库接入按 [数据库与向量库接入开发文档](../plans/2026-11-15-数据库与向量库接入开发文档.md) 进行，P1–P4 已完成；P5.1–P5.3 新增嵌入适配、召回和聊天灰度（默认关闭）。真实召回质量评测、记忆写入、生产部署和正式预测保存仍待完成。

## 历史

- 2026-11-11：Vue 与 FastAPI 骨架；接入中转模型（10 项测试）；清空复制来的 Key，改用项目专用配置，不从 Codex 或其他应用读取凭证。`get_settings` 缓存旧配置，曾需重载才生效。
- 2026-11-11：加 `/odds` 和 `/odds/refresh`，聊天开始读取保存的盘口（19 项测试）。
- 2026-11-13：加入 `reasoning.effort`，当时默认 xhigh，后改为 high；加 `/chat/stream`。
- 2026-11-14：`httpx.InvalidURL` 不属于 `RequestError`，原来没捕获，导致流式回复已发响应头后直接断开，前端一直等到超时。修复后返回 503，并且流开始后的任何意外异常都转成 error 事件（[交接](../handoff/2026-11-14-聊天超时排查与断连修复.md)）。
- 2026-11-15：加调用日志（`lifespan`、`TraceMiddleware`、logs 路由）；聊天加服务端分析卡。本块拆成 chat、data-sources、blocks、logs 四个子块，原来按日期追加的增量小节合并为当前状态，历史保留在各子块的“历史”一节。
- 2026-11-16：数据库接入 P2：加 SQLAlchemy、psycopg、Alembic，`db/` 连接与会话，`/health/storage`，启动连库检查，测试隔离扩展到数据库与记忆开关。
- 2026-11-17：数据库接入 P3、P4：记忆表与迁移 `0002`、仓储、`/memory` 只读接口、父块种子；`pymilvus` 2.5.18、向量库封装、`make memory-init`、启动 Milvus 检查，`/health/storage` 报 Milvus 真实状态。
