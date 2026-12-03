# API 地址清单

API 可以理解成程序之间的“服务窗口”：地址决定去哪里，请求方法和参数决定办什么事。本目录集中记录 Operation DogHunt 实际使用的接口，避免改了代码却漏改说明。

核对日期：2026-12-02（P4：新增内部只读路由 `GET /api/v1/chat/usage`（聊天成本与延迟面板），不新增外部地址、未调用供应商）；2026-12-02（P3：新增内部只读路由 `GET /api/v1/predictions/calibration`，读聊天归档与赛季比分算按档位命中率；不新增外部地址，未调用供应商）、2026-12-02（受限联网：新增 Tavily 与 Brave 检索地址；Tavily 用真实 Key 检索两次均成功，Brave 只核对端点与控制台、未配置 Key）；2026-12-01（模型管理和三种协议；验证使用模拟上游）；2026-11-18（P5：新增可选 HTTP 嵌入说明及健康状态；未联网调用）。历史核对：2026-11-17（Asia/Shanghai），本轮新增 `/api/v1/memory` 两条只读接口（P3），`/health/storage` 的 Milvus 改为真实状态、Milvus 19530 改为后端已连接（P4）；2026-11-16 新增 `/api/v1/health/storage` 和“本机开发存储”一节；其余各节为 2026-11-15 在 Git HEAD `ed9c1cf` 上的核对结果。本清单只核对实现和配置位置，未调用供应商，不代表接口当前联网可用。

## 外部服务

Base URL 是服务的基础地址，Endpoint 是最终请求的具体地址。表中的 `{变量}` 表示需要从配置读取或拼接，不能原样复制访问。

| 服务 / 用途 | 方法与地址 | 地址由哪里决定 | 使用状态 |
| --- | --- | --- | --- |
| 聊天模型与后台默认模型 | `POST {API 根地址}/responses`、`POST {API 根地址}/chat/completions` 或 `POST {API 根地址}/messages` | [llm.py](../../backend/app/integrations/llm.py) 按协议拼接。聊天优先读取本机开发设置页启用的配置，否则使用环境变量或 `backend/.env` 的 `DOGHUNT_MODEL_BASE_URL` 与 `DOGHUNT_MODEL_PROTOCOL`，默认 `responses` | 聊天在用，功能块与后台记忆抽取继续使用各自接入的后台配置 |
| 记忆嵌入（HTTP 备选） | `POST {DOGHUNT_EMBEDDING_HTTP_URL}/embeddings`（去除末尾 `/`；已有 `/embeddings` 不重复追加） | [embeddings.py](../../backend/app/integrations/embeddings.py)；默认无地址、不复用聊天凭证；单独的 `DOGHUNT_EMBEDDING_HTTP_API_KEY` 为可选 Bearer Key | 仅显式选择 `DOGHUNT_EMBEDDING_PROVIDER=http` 且启用召回才请求；会发送查询文字及配置允许的前文；本轮只做模拟验证 |
| The Odds API：NBA 赛前让分、大小分 | `GET https://api.the-odds-api.com/v4/sports/basketball_nba/odds/` | [fetch_nba_odds.py](../../scripts/fetch_nba_odds.py) 的 `ENDPOINT`；后端通过 [integrations/odds.py](../../backend/app/integrations/odds.py) 复用 | 网页手动刷新和独立脚本在用 |
| BALLDONTLIE：近期赛程、比分与整季比分 | `GET https://api.balldontlie.io/v1/games` | [balldontlie.py](../../backend/app/integrations/balldontlie.py) 的 `ENDPOINT` | 更新盘口后的后台补充数据；未配置 Key 则跳过 |
| DunkAPI：伤病 | `POST https://mcp.dunkapi.com/v1/get_injuries` | [dunkapi.py](../../backend/app/integrations/dunkapi.py) 的 `BASE_URL` + 工具名；[injuries.py](../../backend/app/services/odds/injuries.py) 调用 | 更新盘口后的后台补充数据；未配置 Key 则跳过 |
| DunkAPI：球队节奏、攻防效率等 | `POST https://mcp.dunkapi.com/v1/get_team_stats` | 同一 `BASE_URL`；[team_stats.py](../../backend/app/services/odds/team_stats.py) 调用 | 更新盘口后的后台补充数据；未配置 Key 则跳过 |
| DunkAPI：排名 | `POST https://mcp.dunkapi.com/v1/get_standings` | 同一 `BASE_URL`；`CREDITS` 允许名单 | 仅适配层允许调用，当前没有业务调用入口 |
| Tavily 检索（受限联网） | `POST https://api.tavily.com/search` | [websearch.py](../../backend/app/integrations/websearch.py) 的 `TAVILY_URL`；`DOGHUNT_WEB_SEARCH_PROVIDER=tavily` 与 `DOGHUNT_WEB_SEARCH_API_KEY` | 已在用：Agent 模式查伤病、轮换、交易、赛程四类事实时调用；2026-12-02 用真实 Key 实测可达（免费档每月 1000 次）；未配置 Key 时不发请求 |
| Brave 检索（受限联网） | `GET https://api.search.brave.com/res/v1/web/search` | 同一模块的 `BRAVE_URL`；`DOGHUNT_WEB_SEARCH_PROVIDER=brave` | 备选，本机未配置：不支持域名限定，只查一段全网结果；按域名分级后只把 A/B/C 级结果交给模型 |

检索服务的申请入口也留一份，方便换 Key：Tavily 控制台 <https://app.tavily.com/home>（API Key 在控制台首页或 API Keys 页，文档 <https://docs.tavily.com>）；Brave 入口 <https://brave.com/search/api/>，Key 在控制台 <https://api-dashboard.search.brave.com/app/keys>。这些是申请与管理密钥的地方，不是程序调用的地址；程序只请求上表的两个 Endpoint。

网页的公开供应商预设及协议见 [ModelSettings.vue](../../frontend/src/components/settings/ModelSettings.vue)。预设只填表单，不访问供应商；实际使用的根地址可以在保存前调整。阿里云百炼、LINK42 和自定义项需要填写供应商给出的地址。

想在一份文档里查看模型真实地址和其他 API 的完整地址，请打开本机完整清单 [local-addresses.local.md](local-addresses.local.md)；该文件同时收录中转、The Odds API、BALLDONTLIE、DunkAPI 与内部接口，被 Git 忽略，其他人克隆仓库后不会自带。共享文档里的 `https://relay.example` 是脱敏占位符，不能用于连接。项目不读取 Codex 或其他应用的模型配置。

## 参数、认证和触发方式

认证信息像“通行证”，只记录放在哪里，不把真实 Key 写进文档或请求示例。

| 服务 | 关键参数 | 认证与配置位置 | 何时请求 |
| --- | --- | --- | --- |
| 聊天模型 | Responses 使用 `instructions`、`input`；Chat Completions 使用 `messages`；Anthropic Messages 使用 `system`、`messages`。三种协议均发送 `model`、`stream=true` 和生成上限 | Responses 与 Chat Completions 使用 Bearer；Anthropic Messages 使用 `x-api-key` 与 `anthropic-version`。后台默认模型可配置额外请求头；网页配置使用自己的密钥 | 发起聊天时，可能计费；模型管理只访问本机 |
| The Odds API | Query：`regions=us`、`markets=spreads,totals`、`oddsFormat=decimal`、`dateFormat=iso`、`commenceTimeFrom` | Query 中的 `apiKey`；`THE_ODDS_API_KEY`，环境变量优先，其次根目录 `.env.local`；[示例](../../.env.example) | 点击“更新盘口”或手动执行脚本；不要复制带 Key 的完整 URL |
| BALLDONTLIE | 近期：`dates[]`；整季：`seasons[]`、可选 `start_date` / `end_date`；分页：`per_page=100`、`cursor` | `Authorization: …`，没有 `Bearer` 前缀；`BALLDONTLIE_API_KEY`，环境变量优先，其次根目录 `.env.local` | 盘口成功保存后后台更新；整季比分约 6 小时内不重复；两类取数共用限速器 |
| DunkAPI | 伤病 JSON：`{"league":"nba"}`；效率 JSON：`{"season":赛季年份,"season_type":"regular"}` | `x-api-key: …`；`DUNKAPI_API_KEY`，环境变量优先，其次根目录 `.env.local` | 盘口成功保存后后台更新；伤病约 4 小时、效率约 20 小时内不重复 |
| Tavily 检索 | JSON：`query`、`max_results`、`search_depth=basic` | Key 放在请求体的 `api_key`；`DOGHUNT_WEB_SEARCH_API_KEY`，环境变量优先，其次 `backend/.env` | 模型调用 `web_fact` 时；一次回答最多 3 次，失败不重试 |
| Brave 检索 | Query：`q`、`count` | `X-Subscription-Token` 请求头；同一个 Key 变量 | 同上 |

上表间隔来自项目缓存规则；DunkAPI 本地账本上限为每月 450 credits，允许名单记录伤病 2、球队效率 5、排名 2 credits。这些是当前代码的预算约束，不代表已重新核实供应商最新套餐。维护文档无需刷新真实数据或消耗模型额度。

## 网页访问本项目后端

浏览器先访问本项目后端，再由后端访问外部服务；浏览器不持有供应商 Key。

开发时，浏览器在 `http://127.0.0.1:5173` 请求 `/api/...`，Vite（启动前端页面的工具）将它转发给后端。默认目标是 `http://127.0.0.1:8000`，可用 `frontend/.env.local` 的 `BACKEND_PROXY_TARGET` 覆盖，见 [vite.config.ts](../../frontend/vite.config.ts) 和 [示例配置](../../frontend/.env.example)。本地 `preview` 使用 `4173` 端口和相同转发规则；正式部署的代理地址尚未在这里配置。

下表写出默认后端直连完整地址；经开发网页访问时，把 `8000` 换成 `5173`，路径保持不变。

| 方法 | 默认完整地址 | 用途 / 是否请求外部服务 | 源码 |
| --- | --- | --- | --- |
| `GET` | `http://127.0.0.1:8000/api/v1/health` | 检查后端能否响应；不检查供应商连通 | [health.py](../../backend/app/api/routes/health.py) |
| `GET` | `http://127.0.0.1:8000/api/v1/health/storage` | 存储就绪检查：PostgreSQL 执行 `SELECT 1` 并读迁移版本；Milvus 查别名、维度和加载状态（P4，`milvus` 字段为 `MilvusHealth`：`status` 为 `ok` / `down` / `not_initialized` / `fake`，另有 `provider`、去账号密码的 `uri`、`latency_ms`、`collections`、`dim`、`error`、`detail`）；嵌入状态不触发联网或模型加载：`ok` 已加载、`not_loaded` 尚未加载、`down` 本机加载失败、`configured` HTTP 已配置但未探测、`not_configured` HTTP 地址无效或未配置、`fake` 离线测试。存储断开时仍 200，`database=down` 或 `milvus` 为 `down`/`not_initialized`，或嵌入为 `down` 时整体 `degraded`；Milvus 被停止（连接被拒）时立即返回（实测约 0.005 秒），不响应时最多等 `DOGHUNT_MILVUS_TIMEOUT_SECONDS`（默认 2 秒），连不上后 5 秒内直接报 `down`；连接串和地址不带密码；前端暂未调用 | 同上、[session.py](../../backend/app/db/session.py) 的 `check_database`、[vectorstore.py](../../backend/app/integrations/vectorstore.py) 的 `check` |
| `GET` | `http://127.0.0.1:8000/api/v1/memory` | 长期记忆只读列表（P3），返回 `{parents, children, log}`，字段对齐前端 `types/memory.ts`。Query：`include_forgotten`（默认 false）、`status`（可重复，六个状态值）、`parent_id`、`limit`（默认 200，1–500）、`offset`（≥0）、`log_limit`（默认 50，1–200）；参数非法 422，数据库不可用或未迁移 503；读取本机 PostgreSQL，由记忆页调用 | [memory.py](../../backend/app/api/routes/memory.py) |
| `GET` | `http://127.0.0.1:8000/api/v1/memory/children/{child_id}` | 一条记忆子块，已忘记的也返回（`forgottenAt` 非空）；`sourceTraceId` 是可选聊天编号；不存在 404，数据库不可用 503 | 同上 |
| `POST` | `http://127.0.0.1:8000/api/v1/memory/children/{child_id}/actions` | 本机记忆操作。仅接收 JSON：`action=edit/disable/forget/restore/confirm`；编辑还需 `title`、`body`、`version`。返回更新后的条目；状态或版本冲突 409、非 JSON 415、输入错误 422、数据库不可用 503。 | [memory.py](../../backend/app/api/routes/memory.py) · [前端调用](../../frontend/src/api/memory.ts) |
| `GET` | `http://127.0.0.1:8000/api/v1/model` | 返回实际生效的聊天模型配置状态；不调用模型 | [chat.py](../../backend/app/api/routes/chat.py) |
| `GET` / `POST` | `http://127.0.0.1:8000/api/v1/model/settings` | 仅本机开发。GET 列出配置与后台默认状态。POST 校验本机浏览器来源，JSON 支持 `save`、`activate`、`delete`；`activate` 的 `id: null` 恢复后台默认。返回值均无密钥，也不调用供应商 | [model_settings.py](../../backend/app/api/routes/model_settings.py) |
| `POST` | `http://127.0.0.1:8000/api/v1/chat` | 等完整回答后返回；调用模型，可能计费 | 同上 |
| `POST` | `http://127.0.0.1:8000/api/v1/chat/stream` | 逐段返回回答；调用模型，可能计费 | 同上 |
| `GET` | `http://127.0.0.1:8000/api/v1/odds` | 只读本地盘口快照；不刷新供应商 | [odds.py](../../backend/app/api/routes/odds.py) |
| `GET` | `http://127.0.0.1:8000/api/v1/predictions/spread-pilot` | 预测记录页读取已配置的 SQLite 让分台账。返回清单、记录、正式样本汇总和锁定覆盖率。账本不存在时返回空台账，读取失败返回 503 | [后端路由](../../backend/app/api/routes/predictions.py) · [前端调用](../../frontend/src/api/spreadPilot.ts) |
| `GET` | `http://127.0.0.1:8000/api/v1/predictions/spread-pilot/candidates` | 记录页锁定前的候选：读最新本地盘口与赛季快照，逐场给出阶段（`waiting` 没到窗口 / `ready` 可锁定 / `blocked` 条件不齐 / `closed` 已过期 / `frozen` 已锁定）、阻挡原因码与中文说明、当前报价和估计，并用 `plan_saved` 说明今天的清单是否已存；早于美东今天的场次不列。只读，不调用供应商；响应 `Cache-Control: no-store`，读取失败 503 | [后端路由](../../backend/app/api/routes/predictions.py) · [实现](../../backend/app/services/spread_pilot/web.py) · [前端调用](../../frontend/src/api/spreadPilot.ts) |
| `POST` | `http://127.0.0.1:8000/api/v1/predictions/spread-pilot/plan` | 保存今日清单，JSON `{"day": "YYYY-MM-DD"}`；要求赛季快照已覆盖当日、且在第一场锁定窗口开启前，等同 `pilot plan`。条件不满足 422 并给出中文原因，写入失败 503 | 同上 |
| `POST` | `http://127.0.0.1:8000/api/v1/predictions/spread-pilot/games/{event_id}/freeze` | 锁定一场，判据与 CLI 完全一致（赛前 60–45 分钟、盘口与赛季快照采集时间合格），写入 `data/app/spread-pilot.sqlite3`，等同 `pilot freeze`。不在窗口、不满足条件或当天还没存清单 422 中文原因，重复锁定 422，写入失败 503 | 同上 |
| `POST` | `http://127.0.0.1:8000/api/v1/predictions/spread-pilot/games/{event_id}/settle` | 用最新赛季快照的最终比分结算，返回 `settled` / `already_settled` / `pending`，等同 `pilot settle`。账本还不存在 422，写入失败 503 | 同上 |
| `GET` | `http://127.0.0.1:8000/api/v1/predictions/calibration` | 按把握档位（高/中/低 × 让分、总分）统计样本、胜负走、命中率与平均误差：读本机聊天归档的分析卡与赛季最终比分，只读；样本不足或高档位没跑赢低档位时带 `warnings`；响应 `Cache-Control: no-store`，读取失败 503 | [后端路由](../../backend/app/api/routes/predictions.py) · [实现](../../backend/app/services/calibration.py) · [前端调用](../../frontend/src/api/calibration.ts) |
| `GET` | `http://127.0.0.1:8000/api/v1/chat/usage` | 最近 50 次完成回答的延迟与成本：平均/最慢耗时、首字延迟、输入输出 token、各工具调用次数；配置了每百万 token 价格时折算成本；响应 `Cache-Control: no-store`，读取失败 503 | [后端路由](../../backend/app/api/routes/chat.py) · [聚合](../../backend/app/services/chat/usage.py) · [前端调用](../../frontend/src/api/chatUsage.ts) |
| `POST` | `http://127.0.0.1:8000/api/v1/odds/refresh` | 请求新盘口并后台补充赛程、伤病、球队效率和整季比分；可能消耗额度 | 同上、[board.py](../../backend/app/services/odds/board.py) |
| `GET` | `http://127.0.0.1:8000/api/v1/logs/traces` | 调用日志列表（Query：`days` 1–14、`kind`、`problems_only`、`q`、`cursor`、`limit`）；只读本机日志文件，只接受本机请求，这里的请求不记日志 | [logs.py](../../backend/app/api/routes/logs.py) |
| `GET` | `http://127.0.0.1:8000/api/v1/logs/traces/{trace_id}` | 一次调用的全部日志、触发的后台任务和聊天存档；编号格式 12 位十六进制，后台任务带 `task-` 前缀 | 同上 |
| `GET` | `http://127.0.0.1:8000/api/docs` | 自动生成的接口说明页面 | [main.py](../../backend/app/main.py) |
| `GET` | `http://127.0.0.1:8000/api/openapi.json` | OpenAPI：供程序读取的接口格式说明 | 同上 |

所有经过后端的响应都带 `X-Trace-Id` 响应头（调用编号，由 [trace_middleware.py](../../backend/app/core/trace_middleware.py) 生成，`/api/v1/logs` 除外），前端报错提示据此链接到 `/logs?trace=编号` 页面。接口总前缀由 `main.create_app` 的 `/api/v1` 决定，具体路由由 [api/router.py](../../backend/app/api/router.py) 注册。前端调用位置：[client.ts](../../frontend/src/api/client.ts)、[chat.ts](../../frontend/src/api/chat.ts)、[health.ts](../../frontend/src/api/health.ts)、[odds.ts](../../frontend/src/api/odds.ts)。试点台账的网页写入（清单、锁定、结算）与 CLI 写同一份 SQLite，判据共用 `prospective_issues`；效果统计页默认显示真实台账指标，「演示数据」要显式带 `?demo=1` 才进入，页顶「按把握档位的命中率」读真实聊天归档（`calibration.ts`）。长期记忆从页面调用 [memory.ts](../../frontend/src/api/memory.ts) 读取或管理本机库。

## 本机开发存储（Docker）

P1（2026-11-16）起，[deploy/compose.dev.yml](../../deploy/compose.dev.yml) 在本机起数据库和向量库，用法见 [deploy/README.md](../../deploy/README.md)。P2（2026-11-16）起后端连接 PostgreSQL（`DOGHUNT_DB_HOST`、`DOGHUNT_DB_PORT`、`DOGHUNT_DB_USER`、`DOGHUNT_DB_PASSWORD`、`DOGHUNT_DB_NAME` 拼成 `postgresql+psycopg://` 连接串，`DOGHUNT_DATABASE_URL` 可整体覆盖，测试用它指向临时 SQLite）。P4（2026-11-17）起后端连接 Milvus：地址 `DOGHUNT_MILVUS_URI`（默认 `http://127.0.0.1:19530`），可选 `DOGHUNT_MILVUS_TOKEN`（本机无认证，留空）、`DOGHUNT_MILVUS_DB_NAME`；代码只用别名 `DOGHUNT_MILVUS_CHILD_ALIAS` / `DOGHUNT_MILVUS_PARENT_ALIAS`，集合名为 `<别名>_<DOGHUNT_MILVUS_COLLECTION_VERSION>`，由 `make memory-init` 创建；`DOGHUNT_VECTORSTORE_PROVIDER=fake` 时不连 Milvus。端口只绑 `127.0.0.1`；括号里是端口冲突时可改的变量，写在 `backend/.env`。

| 服务 | 默认地址 | 用途 | 谁在用 |
| --- | --- | --- | --- |
| PostgreSQL | `127.0.0.1:5432`（`DOGHUNT_DB_PORT`），库名与用户 `doghunt`，密码 `DOGHUNT_DB_PASSWORD` | 关系库，存记忆正文和状态（P3 起五张记忆表，迁移 `0002`），以后存预测记录 | [check_storage.py](../../scripts/check_storage.py)；后端 [session.py](../../backend/app/db/session.py)、`/health/storage`、`/memory`、Alembic（[env.py](../../backend/migrations/env.py)）、`python -m app.services.memory seed/list` |
| Milvus gRPC | `127.0.0.1:19530`（`DOGHUNT_MILVUS_PORT`） | 向量库，存记忆向量（P4 起有两个空的 v1 集合和别名，写入在 P5/P6）；本机无认证 | 同上；后端 [vectorstore.py](../../backend/app/integrations/vectorstore.py)（读 `DOGHUNT_MILVUS_URI`，默认 `http://127.0.0.1:19530`）：启动检查、`/health/storage`、`make memory-init`（[vector_init.py](../../backend/app/services/memory/vector_init.py)） |
| Milvus 健康检查 | `GET http://127.0.0.1:9091/healthz`（`DOGHUNT_MILVUS_HEALTH_PORT`） | 返回 `OK` 表示服务就绪 | 编排健康检查、`make storage-check` |

etcd（2379）和 MinIO（9000、控制台 9001）只在容器网络内，不发布到宿主机。

## 地址变更时怎样同步

调用项目 Skill：`$api-address-maintenance`，入口为 [SKILL.md](../../.agents/skills/api-address-maintenance/SKILL.md)。[AGENTS.md](../../AGENTS.md) 已要求 AI 改动 API 地址时使用它。

| 变更内容 | 应同步核对的位置 |
| --- | --- |
| 模型 API 根地址、预设或协议端点拼接 | `backend/.env` / 环境变量、`config.py`、`llm.py`、本清单、本机地址文件；按需要核对配置示例与 README |
| 体育供应商域名、版本、路径或工具名 | `scripts/fetch_nba_odds.py`、对应 `integrations/` 及 `services/odds/` 调用方、本清单；有行为变化再更新相关代码地图 |
| 后端路由、总前缀、接口说明地址 | `main.py`、`api/router.py`、`api/routes/`、`frontend/src/api/`、本清单与 README 中的使用示例 |
| 后端主机、端口或前端代理目标 | 实际启动配置、`frontend/vite.config.ts`、`frontend/.env.local`、示例配置、本清单与 README；区分默认值和本机覆盖值 |
| 本机数据库或 Milvus 端口 | `deploy/compose.dev.yml`、`backend/.env.example`、`scripts/check_storage.py`、`deploy/README.md`、`config.py`（`db_port`、`milvus_uri`）、本清单与本机地址文件；改 `DOGHUNT_MILVUS_PORT` 要同步改 `DOGHUNT_MILVUS_URI` |
| 新增、停用或替换供应商 | 更新“外部服务”状态及配置入口；同步检查在用调用方，历史交接保留原貌 |

Skill 是 AI 执行任务时遵循的维护流程，不是后台监听器。手动改地址后，可说“用 `$api-address-maintenance` 核对并同步 API 文档”；供应商自行改地址也不会被自动发现，需在收到通知或排查时核对。

## 已停用与未接入

- ESPN：伤病来源已被 DunkAPI 替换，`integrations/espn.py` 已从当前工作区删除，当前没有在用地址；历史文档中的 ESPN 记录不是现行配置。
- SportsDataverse、NBA CDN、API-Sports 等只在数据源探索中出现，当前没有业务接入，不纳入在用清单。
- Codex 内置搜索和其他应用的 API 不属于本项目运行依赖。

## 维护记录

| 日期 | 变化 | 依据与验证边界 |
| --- | --- | --- |
| 2026-12-02 | P4：新增内部只读路由 `GET /api/v1/chat/usage`（聊天的成本与延迟） | 对照 `routes/chat.py`、`services/chat/usage.py`、`config.py` 的价格项；离线测试 511 项通过，未新增外部地址、未调用供应商 |
| 2026-12-02 | P3：新增内部只读路由 `GET /api/v1/predictions/calibration`（按把握档位命中率） | 对照 `routes/predictions.py`、`services/calibration.py`、`services/odds/season.py`；离线测试 492 项通过（含新增 21 项校准测试），未新增外部地址、未调用供应商 |
| 2026-12-01 | 新增全场让分台账只读路由 | 使用隔离 SQLite 样例经真实后端与 Vite 代理读回台账。外部地址不变 |
| 2026-11-17 | P3：新增 `GET /api/v1/memory`、`GET /api/v1/memory/children/{child_id}`；P4：`/health/storage` 的 `milvus` 改为真实状态（`MilvusHealth`），后端开始连接 Milvus 19530（`DOGHUNT_MILVUS_URI` 等变量） | 对照 `router.py`、`routes/memory.py`、`schemas/memory.py`、`routes/health.py`、`schemas/health.py`、`config.py`、`vectorstore.py`、`.env.example`；离线 302 项与两组集成测试通过（`coding_check`，P4 复核修复后）；8010 端口实测（实现方报告）：`/memory` 200、`/children/nope` 404、`/health/storage` ok 且不含密码，停 Milvus 时 200 + `degraded`、约 0.005 秒；前端未调用；没有新增外部服务 |
| 2026-11-16 | P2：新增 `GET /api/v1/health/storage`；后端开始连接 PostgreSQL，连接变量 `DOGHUNT_DB_*` / `DOGHUNT_DATABASE_URL` | 对照 `router.py`、`routes/health.py`、`config.py`、`db/session.py`；本机 8010 端口实测：库在时 `status=ok`、`revision=0001`，停 Postgres 后 HTTP 200 + `degraded`，两次响应和日志都不含密码；前端未调用 |
| 2026-11-16 | 新增本机开发存储：PostgreSQL 5432、Milvus 19530 与 9091 健康检查 | P1 实际起容器核对：`make storage-check` 通过，三个端口只绑 127.0.0.1；后端尚未接入；没有改动外部服务和后端路由 |
| 2026-11-15 | 新增调用日志两个只读接口与 `X-Trace-Id` 响应头 | 本机后端实测返回响应头，两个接口浏览器读取正常；没有新增或改动外部服务地址 |
| 2026-11-15 | 本机文件补齐全部外部与内部 API 地址，Skill 要求两份清单同步 | 按用户补充要求合并查看入口，模型原有配置记录保留；未调用接口 |
| 2026-11-15 | 建立统一清单、项目维护 Skill 和本机地址记录 | 核对 4 类外部服务、6 个业务接口和 2 个接口说明地址；静态核对，不调用供应商 |
