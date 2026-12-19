# 本机存储与 Docker 运行

[返回父块](../../CODEBASE.md) · [后端模块](backend.md)

## 每日学习（2026-12-19 增量，dev dc63753 加工作区）

[0015](../../backend/migrations/versions/0015_forecast_learning.py) 接续 0014，新增 learning_cases、learning_days、learning_calibrations 三表。赛前试算存在原分析快照，审核事件复用既有研究审核簿。[Dockerfile](../../deploy/backend.Dockerfile) 包含 research 依赖。隔离 PostgreSQL 44 项与独立 330 场模拟通过，日常 Docker 已升级到 revision `0015`。 [验收与边界](../handoff/2026-12-19-每日自动复盘与持续学习.md)

2026-12-14 本机日常 Docker 由 `0004` 升至 `0013`，原 PostgreSQL 容器及数据卷未换。旧整库恢复比对 9 张表，升级后 8 张原业务表内容一致。新整库再次独立恢复，27 张表逐表一致。本机启用聊天归档，`data/strategy_lab/review.sqlite3` 是单独的空审核簿，试点采用带时间的独立只读副本。这两项文件不包含在 PostgreSQL 备份中。备份位置及恢复边界见[本机验收](../handoff/2026-12-14-效果统计修复与验收.md)。

2026-12-11 依据 `dev` 的 `c5bba25` 及本次工作区改动核对。日常运行组名为 **doghunt**，网页、FastAPI、PostgreSQL 17 一起启停。[使用说明](../../deploy/README.md)

2026-12-12 增量核对 `dev` 的 `6ebf937` 加工作区改动。日常组保留原 PostgreSQL 容器与 `doghunt_pgvector_data`，前后端更新后启动迁移至 `0004`。`scripts/check_storage.py` 全通过，注单列表 HTTP 200，pgvector 正常。升级前整库备份在隔离库成功恢复并演练迁移。[注单上线交接](../handoff/2026-12-12-注单布局修复与本机上线.md)

| 入口 | 职责 |
| --- | --- |
| [Compose](../../deploy/compose.local.yml)、[网页入口](../../deploy/nginx.conf) | 只发布回环网页端口。前端和 API 同源，通过共享 Unix socket 转发至后端。后端在容器网络内登录 postgres。|
| [记忆迁移 0003](../../backend/migrations/versions/0003_memory_vectors.py) | 保留五张业务表，在 PostgreSQL 中启用 vector 并建立带原记录外键的两张 vector(1024) 派生表。SQLite 离线测试沿用假向量存储。|
| [注单迁移 0004](../../backend/migrations/versions/0004_wagers.py) | 在 `0003` 之后建立 `wagers`，保存比赛快照、实际录入内容和结算状态。唯一 `client_request_id` 防重，`revision` 用于并发订正。|
| [核对迁移 0005](../../backend/migrations/versions/0005_wager_reconciliation.py) | 在旧注单上增 8 个可空字段，追加 `wager_reconciliation_requests` 和 `wager_reconciliations`；由外键指向当前核对版本。早期在隔离 PostgreSQL 验证 0004 ↔ 0005，旧记录和请求键保留。本机缺 pgvector，从真实 0002 标记 0003，不含向量迁移。降级会丢弃核对历史和新增字段；须先备份并验证可恢复，不是日常回退命令。 |
| [档案迁移 0006](../../backend/migrations/versions/0006_forecast.py) | 比赛别名与修订、轮次快照、程序和模型判断、独立参考、终场及评分。除比赛当前版本指针外，档案按版本追加。来源冲突拒绝合并。 |
| [账本迁移 0007](../../backend/migrations/versions/0007_bankroll.py) | `bankroll_events` 保存阈值、开关与转账，默认空且停用。新增迁移只在隔离库演练，临时 PostgreSQL `--wagers` 24 项通过，含退至 0003 再升级。降级会丢失新表，应先停写并验证备份能恢复。 |
| [对比规则迁移 0010](../../backend/migrations/versions/0010_comparison.py) | `comparison_rules` 保存本人对标准全场含加时、无提前结算的确认和撤回，以注单版本为准。历史注单默认未知。临时 PG 30/30，SQLite 迁移往返通过。 |
| [单场复盘迁移 0011](../../backend/migrations/versions/0011_forecast_notes.py) | `reviews` 按比赛、赛程修订、玩法连续保留草稿与人工确认。快照、证据编号与备注分开，PostgreSQL 禁止更新与删除。临时 PG 34 项和 SQLite 升降级通过。 |
| [撤回迁移 0013](../../backend/migrations/versions/0013_result_withdrawals.py) | `result_withdrawals` 引用比赛、赛程修订与赛果版本，保留观察时刻和原因。已有撤回时拒绝直接降级，避免旧比分复活。 |
| [每日预测进度迁移 0014](../../backend/migrations/versions/0014_daily_prediction_progress.py) | 新建单例表 `forecast_daily_progress`（`id=1` 约束），持久化唯一开放比赛日、已核实关闭水位、最近核对时刻与评估详情。`reconcile` 只在全部官方终场证据齐全后推进并锁行；等待或未核实不回填过去日期。降级只删除该表；真实 PostgreSQL 升降级和行锁并发已验证。 |
| [每日预测进度迁移 0014](../../backend/migrations/versions/0014_daily_prediction_progress.py) | 新建单例表 `forecast_daily_progress`（`id=1` 约束），持久化唯一开放比赛日、已核实关闭水位、最近核对时刻与评估详情。`reconcile` 只在全部官方终场证据齐全后推进并锁行；等待或未核实不回填过去日期。降级只删除该表；真实 PostgreSQL 升降级和行锁并发已验证。 |
| [采集时间迁移 0012](../../backend/migrations/versions/0012_schedule_watermark.py) | `games` 分别保存最近赛程和有效终场采集时间。只按已有赛程修订、分析时点和赛果回填。旧库未保留的重复观察无法恢复。降级删除两列，保留历史修订。 |
| [模型预算迁移 0009](../../backend/migrations/versions/0009_forecast_budget.py) | 供应商授权、任务授权及预扣核销三表，初始无授权。时点唯一，PG 仅允许停用和首次核销。早期临时 PG 29/29。 |
| [日常计划迁移 0008](../../backend/migrations/versions/0008_slots.py) | `analysis_slots` 以比赛修订、协议、时点、引擎与版本组唯一。PG 触发器阻止改写登记、冻结输入和完成记录。临时 PostgreSQL 25 项通过，包括双轨分开、迟到及拒绝改写。 |
| [pgvector 适配](../../backend/app/integrations/pgvector_store.py) | 与原行按 ID 和内容哈希关联，按当前模型、有效状态、忘记标记、有效期及查询范围筛选，精确排序。分数为 1 减余弦距离。|
| [索引维护](../../backend/app/services/memory/maintenance.py) | 现有 BGE-M3 编码标题和正文或分类摘要。向量写入与索引标记同事务。迁移用 rebuild --preserve-records，不整理到期条目、不刷新分类摘要。日常维护保留旧行为。|
| [启动](../../backend/app/main.py)、[健康接口](../../backend/app/api/routes/health.py) | Docker 记忆读取默认 on，启动时试运行完整只读检索，日常每次最多等 3 秒。存储健康报告 database、vector、embedding。旧 Milvus 适配保留给单独显式配置的环境。|
| [日常命令](../../Makefile)、[检查](../../scripts/check_storage.py) | storage-up 构建并启动，storage-down 停止并保留容器，storage-check 检查容器、端口、数据库和网页的存储就绪结果。|

`doghunt_pgvector_data` 保存 PostgreSQL 数据，包括手动注单。`data/` 绑定至后端的 `/opt/doghunt/data`，存放盘口和赛程快照、全场让分试点 SQLite、归档和模型权重。试点 SQLite 记录不会导入 `wagers`。日常原库有 5 条分类、0 条笔记。恢复后对六张原表和三个序列做全量比较，重建后再次核对五条分类的业务字段，均相同。

真实 pgvector 集成 7 项通过；固定样例在默认检索模式命中 10/10，一个无关对照超过原阈值。三次整组重启后共九次网页检索全部首位命中。真实网页聊天也验证了同一轮的首位编号和模型回复。Milvus、etcd、MinIO 旧容器已移除，原卷与备份保留。原日常数据库没有可用于聊天验收的旧笔记。[本轮验收](../handoff/2026-12-11-长期记忆整库迁移与Docker验收.md)

2026-12-14 本机日常 Docker 由 `0004` 升至 `0013`，原 PostgreSQL 容器及数据卷未换。旧整库恢复比对 9 张表，升级后 8 张原业务表内容一致。新整库再次独立恢复，27 张表逐表一致。本机启用聊天归档，`data/strategy_lab/review.sqlite3` 是单独的空审核簿，试点采用带时间的独立只读副本。这两项文件不包含在 PostgreSQL 备份中。备份位置及恢复边界见[本机验收](../handoff/2026-12-14-效果统计修复与验收.md)。

2026-12-11 依据 `dev` 的 `c5bba25` 及本次工作区改动核对。日常运行组名为 **doghunt**，网页、FastAPI、PostgreSQL 17 一起启停。[使用说明](../../deploy/README.md)

2026-12-12 增量核对 `dev` 的 `6ebf937` 加工作区改动。日常组保留原 PostgreSQL 容器与 `doghunt_pgvector_data`，前后端更新后启动迁移至 `0004`。`scripts/check_storage.py` 全通过，注单列表 HTTP 200，pgvector 正常。升级前整库备份在隔离库成功恢复并演练迁移。[注单上线交接](../handoff/2026-12-12-注单布局修复与本机上线.md)

| 入口 | 职责 |
| --- | --- |
| [Compose](../../deploy/compose.local.yml)、[网页入口](../../deploy/nginx.conf) | 只发布回环网页端口。前端和 API 同源，通过共享 Unix socket 转发至后端。后端在容器网络内登录 postgres。|
| [记忆迁移 0003](../../backend/migrations/versions/0003_memory_vectors.py) | 保留五张业务表，在 PostgreSQL 中启用 vector 并建立带原记录外键的两张 vector(1024) 派生表。SQLite 离线测试沿用假向量存储。|
| [注单迁移 0004](../../backend/migrations/versions/0004_wagers.py) | 在 `0003` 之后建立 `wagers`，保存比赛快照、实际录入内容和结算状态。唯一 `client_request_id` 防重，`revision` 用于并发订正。|
| [核对迁移 0005](../../backend/migrations/versions/0005_wager_reconciliation.py) | 在旧注单上增 8 个可空字段，追加 `wager_reconciliation_requests` 和 `wager_reconciliations`；由外键指向当前核对版本。早期在隔离 PostgreSQL 验证 0004 ↔ 0005，旧记录和请求键保留。本机缺 pgvector，从真实 0002 标记 0003，不含向量迁移。降级会丢弃核对历史和新增字段；须先备份并验证可恢复，不是日常回退命令。 |
| [档案迁移 0006](../../backend/migrations/versions/0006_forecast.py) | 比赛别名与修订、轮次快照、程序和模型判断、独立参考、终场及评分。除比赛当前版本指针外，档案按版本追加。来源冲突拒绝合并。 |
| [账本迁移 0007](../../backend/migrations/versions/0007_bankroll.py) | `bankroll_events` 保存阈值、开关与转账，默认空且停用。新增迁移只在隔离库演练，临时 PostgreSQL `--wagers` 24 项通过，含退至 0003 再升级。降级会丢失新表，应先停写并验证备份能恢复。 |
| [对比规则迁移 0010](../../backend/migrations/versions/0010_comparison.py) | `comparison_rules` 保存本人对标准全场含加时、无提前结算的确认和撤回，以注单版本为准。历史注单默认未知。临时 PG 30/30，SQLite 迁移往返通过。 |
| [单场复盘迁移 0011](../../backend/migrations/versions/0011_forecast_notes.py) | `reviews` 按比赛、赛程修订、玩法连续保留草稿与人工确认。快照、证据编号与备注分开，PostgreSQL 禁止更新与删除。临时 PG 34 项和 SQLite 升降级通过。 |
| [撤回迁移 0013](../../backend/migrations/versions/0013_result_withdrawals.py) | `result_withdrawals` 引用比赛、赛程修订与赛果版本，保留观察时刻和原因。已有撤回时拒绝直接降级，避免旧比分复活。 |
| [采集时间迁移 0012](../../backend/migrations/versions/0012_schedule_watermark.py) | `games` 分别保存最近赛程和有效终场采集时间。只按已有赛程修订、分析时点和赛果回填。旧库未保留的重复观察无法恢复。降级删除两列，保留历史修订。 |
| [模型预算迁移 0009](../../backend/migrations/versions/0009_forecast_budget.py) | 供应商授权、任务授权及预扣核销三表，初始无授权。时点唯一，PG 仅允许停用和首次核销。早期临时 PG 29/29。 |
| [日常计划迁移 0008](../../backend/migrations/versions/0008_slots.py) | `analysis_slots` 以比赛修订、协议、时点、引擎与版本组唯一。PG 触发器阻止改写登记、冻结输入和完成记录。临时 PostgreSQL 25 项通过，包括双轨分开、迟到及拒绝改写。 |
| [pgvector 适配](../../backend/app/integrations/pgvector_store.py) | 与原行按 ID 和内容哈希关联，按当前模型、有效状态、忘记标记、有效期及查询范围筛选，精确排序。分数为 1 减余弦距离。|
| [索引维护](../../backend/app/services/memory/maintenance.py) | 现有 BGE-M3 编码标题和正文或分类摘要。向量写入与索引标记同事务。迁移用 rebuild --preserve-records，不整理到期条目、不刷新分类摘要。日常维护保留旧行为。|
| [启动](../../backend/app/main.py)、[健康接口](../../backend/app/api/routes/health.py) | Docker 记忆读取默认 on，启动时试运行完整只读检索，日常每次最多等 3 秒。存储健康报告 database、vector、embedding。旧 Milvus 适配保留给单独显式配置的环境。|
| [日常命令](../../Makefile)、[检查](../../scripts/check_storage.py) | storage-up 构建并启动，storage-down 停止并保留容器，storage-check 检查容器、端口、数据库和网页的存储就绪结果。|

`doghunt_pgvector_data` 保存 PostgreSQL 数据，包括手动注单。`data/` 绑定至后端的 `/opt/doghunt/data`，存放盘口和赛程快照、全场让分试点 SQLite、归档和模型权重。试点 SQLite 记录不会导入 `wagers`。日常原库有 5 条分类、0 条笔记。恢复后对六张原表和三个序列做全量比较，重建后再次核对五条分类的业务字段，均相同。

真实 pgvector 集成 7 项通过；固定样例在默认检索模式命中 10/10，一个无关对照超过原阈值。三次整组重启后共九次网页检索全部首位命中。真实网页聊天也验证了同一轮的首位编号和模型回复。Milvus、etcd、MinIO 旧容器已移除，原卷与备份保留。原日常数据库没有可用于聊天验收的旧笔记。[本轮验收](../handoff/2026-12-11-长期记忆整库迁移与Docker验收.md)

## 验证记录

以下是迁移前各阶段的历史记录。

| 日期 | 方式或命令 | 实际结果与边界 |
| --- | --- | --- |
| 2026-11-16 | `docker compose pull` 等价逐个拉取；`docker image inspect` | 四个镜像都是 `linux/arm64`；原定 `minio/minio:RELEASE.2023-03-20T20-16-18Z` 在 Docker Hub 和 quay.io 都拉不到，换成 Milvus 官方新编排里的 `milvusdb/minio` 镜像，镜像内有 `curl` |
| 2026-11-16 | `make storage-up` → `make storage-ps` / `make storage-check` | 四个容器 healthy；首次约 70 秒、重启约 40 秒到 Milvus healthy；检查 11 项 OK、退出码 0；`docker compose ls` 为 `doghunt-dev`，卷带 `doghunt-dev_` 前缀 |
| 2026-11-16 | 写入测试表和测试集合 → `make storage-down` → `make storage-up` | Postgres 测试行和 Milvus 测试集合的 2 条向量都还在；验证后已删除，库和 Milvus 回到空状态 |
| 2026-11-16 | 停 Postgres、停 Milvus、错误密码各跑一次检查 | 分别报容器没运行 / 连接被拒 / `password authentication failed`，退出码 1；输出不含密码 |
| 2026-11-16 | 按 README 原文执行备份、删行、恢复；改用 55432/29530/29091 端口再改回 | 恢复后测试行回来；改端口后检查通过 |
| 2026-11-16 | `docker stats --no-stream` | 空载约 390 MiB（刚启动），写入并重启后约 560 MiB |
| 2026-11-16 | Milvus 升到 v2.5.27、etcd 升到 v3.5.18，原卷上 `up -d` 原地升级 | 40 秒到 healthy，`make storage-check` 通过；建集合、写入、搜索命中，重启后数据在，测试集合已删除；空载约 450 MiB |
| 2026-11-16 | P2：`cd backend && uv sync --locked`；`uv run --locked python -m unittest discover -s tests` | 依赖 sqlalchemy 2.0.57、psycopg 3.3.9、alembic 1.20.1；`Ran 208 tests / OK (skipped=4)`（新增 `test_db.py` 27 项；4 项是默认跳过的集成测试） |
| 2026-11-16 | P2 门禁：`make storage-up` 后 `DOGHUNT_TEST_INTEGRATION=1 … -p test_memory_integration.py -v` | 4 项通过：空库 `doghunt_test` 上 upgrade head → downgrade -1 → upgrade head，`alembic current` 为 `0001 (head)`；会话时区设成 Asia/Shanghai 时 `UTCDateTime` 读回 UTC、列类型 `timestamp with time zone`；`session_scope` 回滚；`statement_timeout` 为 `2s`；`/health/storage` 为 ok、`revision=0001`、不含密码。跑完测试库已删除 |
| 2026-11-16 | P2：日常库 `doghunt`（0 张表）上 `make db-migrate` → `alembic downgrade -1` → `make db-migrate` | 每步成功，最后 `0001 (head)`；库里只有 `alembic_version` 一张表 |
| 2026-11-16 | P2：`uvicorn` 起在 8010，先库在，再 `docker compose stop postgres` 后重起 | 库在：0.6 秒就绪，`/health/storage` ok；停库：0.3 秒就绪，`/health` 200、`/odds` 200、`/health/storage` 200 + `degraded`（`Connection refused`），启动日志一条 warning；两份日志和 `data/logs` 里检索不到密码；随后 `start postgres`，healthy |
| 2026-11-17 | `coding_check`：`backend-offline-tests`（`cd backend && uv run --locked python -m unittest discover -s tests`） | P4 复核修复后（实现方运行的 `coding_check`）：`Ran 302 tests / OK (skipped=10)`，其中 `test_vectorstore` 50 项；10 项是默认跳过的集成测试。修复前为 293 项；P3 完成时中间结果 257 项、`skipped=6`（实现方报告） |
| 2026-11-17 | `coding_check`：`backend-db-integration`（`DOGHUNT_TEST_INTEGRATION=1 … -p test_memory_integration.py -v`） | 本轮运行：6 项 OK。新增 `test_5`：Postgres 上 JSONB、timestamptz、bigint，部分唯一索引与 SQLite 同序列一致，三条外键规则，CHECK（标题超长先被 `varchar(100)` 拦下），`forgotten_at` CHECK；`test_6`：`seed --parents` 命令跑两次（第二次“未变 5”）、`GET /api/v1/memory` 与详情、404、不含密码。`test_1` 迁移往返到 `0002` 后结构比对 `([], {})` |
| 2026-11-17 | `coding_check`：`backend-vector-integration`（`… -p test_vector_integration.py -v`）、`storage-check` | 本轮运行：4 项 OK、`storage-check` 11 项 OK。初始化两次幂等，索引 HNSW / INVERTED / INVERTED；插入、过期过滤、按比赛与父块过滤、删除后搜不到、对账 id 集合；别名冲突退出码 4，`--force` 切换并保留旧集合；维度 16 对 1024 退出码 3 |
| 2026-11-16/17 | 日常库与日常 Milvus（实现方报告） | 日常库 `0001 → 0002`，`seed --parents` 两次为新建 5 / 未变 5；复核修改迁移后 `downgrade` 到 `0001` 再 `upgrade`、重新 seed，父块 UUID 变了。`make memory-init` 两次退出码 0（第二次全部已存在）；`DOGHUNT_EMBEDDING_DIM=768` 退出码 3，提示“维度不一致：collection dim=1024, config dim=768” |
| 2026-11-17 | 只读核对当前状态（docs 角色） | `alembic current` 为 `0002 (head)`；5 个父块、0 个子块、0 条事件；`MilvusVectorStore().check()` 为 `ok`，两个正式别名指向 `*_v1`，两个集合都是 0 行；四个容器 healthy |
| 2026-11-16/17 | 8010 端口起后端（实现方报告） | Milvus 在：`/health/storage` 中 `milvus=ok`、`collections` 为两个 `*_v1`、`dim=1024`，`database` ok、`revision=0002`；`GET /api/v1/memory` 200（parents 5 / children 0 / log 0），`/children/nope` 404，不含密码。`docker compose stop milvus` 后启动：一条 warning“Milvus 1 秒内没有响应，先不用语义召回启动”，`/health`、`/odds` 200，`/health/storage` 200 + `degraded`、`milvus=down`（复核修复前的代码）；`start milvus` 后约 8 秒 `check_storage` 退出码 0 |
| 2026-11-17 | 复核修复后 8010 复测（实现方报告） | 客户端已缓存后 `stop milvus`：`/health/storage` 连续 3 次 200 + `degraded`、`milvus=down`，每次约 0.005 秒（连接被拒立即返回）；`start milvus` 后 5 秒内 `check_storage` 退出码 0，同一进程缓存的客户端自动恢复，下一次 `ok`。`init` 再跑退出码 0、全部未变；`DOGHUNT_EMBEDDING_DIM=768` 退出码 3 |
| 2026-11-16 | `git status`、在已跟踪和未跟踪文件中检索密码 | `backend/.env` 被忽略，检索不到密码 |
| 2026-11-16 | `cd backend && uv run --locked python -m unittest discover -s tests` | `Ran 177 tests / OK`；离线测试不依赖这些容器 |

## 限制、未决事项与下一步

- Milvus 重启后约 1 分钟内，建表、删集合可能报 `node not match`（etcd 里旧节点登记未过期）；`vector_init` 对它重试 6 次、间隔 10 秒，其他错误不重试。
- MinIO 镜像不是 Milvus 2.5 官方编排原配（原配的 `minio/minio` 拉不到），而是同一官方仓库较新编排里的镜像；P4 的 Milvus 集成测试 4 项在这套编排上通过（2026-11-17）。
- Milvus 已定为 v2.5.27（含 CVE-2026-26190 修复），后端 `pymilvus` 锁定 2.5.18（`>=2.5.18,<2.6`）；两者要一起升级。
- `/health/storage` 检查真实 Milvus（P4），嵌入只报告配置及进程状态（P5，不为检查加载模型或联网）。Milvus 被停止（连接被拒）时这个接口立即返回，实测约 0.005 秒；Milvus 不响应时受 `DOGHUNT_MILVUS_TIMEOUT_SECONDS`（默认 2 秒）限制；连不上后 5 秒内直接报 `down`。
- pymilvus 有自己的日志 handler（`propagate=False`），不经过 `applog` 脱敏：连接失败时打印连接名 `doghunt-<uuid>`，RPC 失败时往 stderr 打含 `127.0.0.1:19530` 的 ERROR。目前没有 token；启用 `DOGHUNT_MILVUS_TOKEN` 后要再核对。
- 停用不单独写维护事件：`memory_events.action` 的 CHECK 没有 `disable` 值。停用、忘记都会在下一次对账时影响父块摘要与索引。
- 日常 Milvus 在 2026-11-17 核对时已有两个空的正式 v1 集合和别名；当前状态未复查。本轮真实演练只用了临时卷和随机别名。
- P4 独立复核（reviewer-p4）首轮 1 个高（float 超时让 pymilvus 重试 75 次，断开后一次调用卡约 210 秒）、2 个中等（删除表达式可注入；建连全程持锁使 timeout 失效）、2 个低（导入时还原环境变量抹掉其他线程改动；非法 URI 使启动失败）问题，都已修复，复查全部 resolved，没有新的高、中问题。
- P4 复核遗留 4 个低问题（未修，P5 要注意）：`get_load_state` 遇 `Loading` 时 pymilvus 内部的 `get_loading_progress` 不带 `retry_times`；Milvus 恢复后 gRPC 默认重连退避可能让状态一段时间仍是 `down`（推断，未实测）；大集合在超时内 load 不完会先报 load 失败、Milvus 后台继续加载；pymilvus 自带日志器在 RPC 失败时往 stderr 打含 `127.0.0.1:19530` 的 ERROR，不经 `applog` 脱敏（目前没有 token）。
- 启动检查超过 1 秒时 `lifespan` 不再等，但那次查询还在线程里跑完；建连由 `connect_timeout=2` 限制（推算，没有单独实测数据库卡住的情况）。
- 迁移只走 Alembic；`0001` 是空基线，记忆表在 `0002`。
- 日志脱敏只登记 8 位及以上的值（`applog.register_secret`），数据库密码短于 8 位时不会被打码；本机密码 32 位。
- 独立复核找出的 4 条问题（非数字端口导致启动失败、并发建多个连接池、进程内迁移改日志配置、读版本吞错）已修并补用例。
- P3 独立复核（reviewer-p3）首轮 2 个中等、3 个低问题已修，复查全部 resolved（见开发文档第 18 节 v0.7）。
- 2026-11-19（基准 `f2417ef` 加工作区改动）：[抽取](../../backend/app/services/memory/extract.py)校验固定目录、比赛上下文及敏感内容；[写入](../../backend/app/services/memory/write.py)按聊天编号认领，处理内容哈希、状态、容量与不可覆盖的自动版本链。[管理动作](../../backend/app/services/memory/actions.py)共享于 API 和 CLI；忘记立即改变关系库状态，默认列表与后续召回排除，维护异步清除向量并重算父块摘要。 [维护](../../backend/app/services/memory/maintenance.py)支持 `expire` 对账与 `rebuild` 原集合补写，不删除 SQL 数据或 Milvus 集合。
- [P5.5 评测](../../backend/app/services/memory/evaluate.py)：固定 10 条正例、3 个无关查询，用同一预热嵌入实例比较 `off` / `boost` / `filter`；报告未过滤的分数、各模式命中及 p95、加载时长与进程峰值内存。2026-11-20 本机 CPU 用固定公开权重实测 `off` 10/10、`boost` 10/10、`filter` 9/10；保留 `off`。不测 Milvus 性能；完整参数和分数见[计划 P5](../plans/2026-11-15-数据库与向量库接入开发文档.md#p5-嵌入与召回真实固定样例评测通过)。
- Milvus 写入按锁定客户端的 `upsert_count` 确认真实条数；短写不标已索引，下次维护可重试。`backend-vector-integration` 严格模式要求 `DOGHUNT_TEST_MILVUS_URI` 指向隔离实例，连接失败不算通过；2026-11-20 隔离 standalone Milvus v2.5.27 的严格集成实际通过 5 项，包括从空集合重建、忘记后立即不召回、对账后删除实际向量。该用例的关系库为临时 SQLite、嵌入为确定性替身；未碰日常卷。
- [隔离 PostgreSQL 验收](../../scripts/test_memory_postgres.py)在 PostgreSQL 16.15 上通过 7 项。默认使用假向量；设置 `DOGHUNT_TEST_RESTORE_MILVUS_URI` 指向独立实例时，同一个恢复用例改用真实 standalone Milvus。2026-11-20 联合演练 7 项通过：档案恢复到新库、实际清空测试向量后，重建恢复原召回，三版历史和忘记状态保留。嵌入是确定性替身，BGE-M3 另测；未使用日常库。

## 历史

- 2026-11-16：新建本子块；P1 完成开发编排、使用说明、检查脚本与 Makefile 目标（提交 `9e6f7af`）。同日 Milvus 从 v2.5.4 升到 v2.5.27，etcd 从 v3.5.16 升到 v3.5.18（提交 `90b131c`）。
- 2026-11-16：P2 关系库与迁移：后端连接 PostgreSQL、Alembic 空基线、`/health/storage`、测试隔离。
- 2026-11-17：P3 记忆表（迁移 `0002`、仓储、只读接口、父块种子）与 P4 Milvus 接入（`pymilvus` 2.5.18、向量库封装、`make memory-init`、启动检查、`/health/storage` 真实状态）；P3、P4 复核问题已修；未提交。
