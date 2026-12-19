# 后端服务｜模块子块

[返回父块](../../CODEBASE.md)

## 每日学习（2026-12-19 增量，dev dc63753 加工作区）

[LearningJob](../../backend/app/services/forecast/learning/job.py) 由 main.lifespan 独立调度，配置默认关闭，日常 Docker 已开启。cases.refresh 保存 60 分钟档误差，按赛程、已知比赛和登记档位核实日报完整性。已完赛但未登记的比赛计为漏记，该日从试算、审批复算和生效证据中排除。reflection.reflect 每个美东比赛日及每个调用自然日最多一次。缺供应商单价时，成功正文和返回的 token 用量按 `unknown_provider_price` 保存，实付金额留空。调用次数可约束，实际费用上限无法由配置验证。pregame.prepare 在 worker.tick 锁定前试算或应用已核准版本。GET /api/statistics/learning 与 POST /api/statistics/learning/decision 复用本机统计限制。修复已在工作区离线验证，日常 Docker 待上线核对。[验收与边界](../handoff/2026-12-19-今日预测与赛后学习缺陷修复.md)

## 今日自动预测（2026-12-19 增量，`dc63753` 加工作区）

工作区保留开放日已见的比赛 ID、最少场数和快照时间。后续快照漏场或比已见资料更旧时，结日继续等待。明确取消、延期、同一比赛 ID 被移至未来日期时可以核销原比赛日。自动更新盘口成功后重新读取输入，赛程变化时重新核定开放日，仍开放原日时用新盘口在本轮重试。证据写入既有 JSON 字段。[修复与复审](../handoff/2026-12-19-今日预测与赛后学习缺陷修复.md)

[`services/forecast/daily_auto.py`](../../backend/app/services/forecast/daily_auto.py) 与 [`services/forecast/daily_progress.py`](../../backend/app/services/forecast/daily_progress.py) 提供每日自动调度、单一开放预测日和今日预测服务，默认关闭：`forecast_daily_auto=false` 不启动后台任务，只返回规则结论。配置新增 `forecast_daily_auto`、`forecast_daily_max_calls`（默认 20，1–10000）、`forecast_daily_max_cost`（默认 10，>0–100000）、`forecast_daily_currency`（默认 CNY）、`forecast_daily_approval_ref`（默认空）、`forecast_daily_interval_seconds`（默认 25，5–300）与 `forecast_daily_workers`（默认 2，1–3）。AI 复核仅在自动开关开启、批准号非空且单价为正时启用，并按每日次数/金额、赛前窗口和并发约束调用；否则只展示规则结论。调度不写现金账本，关停时取消循环并等待在途任务/模型收尾。

[`migrations/versions/0014_daily_prediction_progress.py`](../../backend/migrations/versions/0014_daily_prediction_progress.py) 与 [`models/forecast_daily_progress.py`](../../backend/app/models/forecast_daily_progress.py) 新增持久化单例表 `forecast_daily_progress`（`id=1` 约束），保存唯一开放日 `active_day`、已核实关闭到的日期 `closed_through`、更新时刻与最近评估详情。只有官方终场状态（`final` / `final/NOT` 且为非负整数比分、总分大于 0 且不平；或 `canceled` / `cancelled`）才可核销比赛，还必须满足全部比赛已终场且赛程完成时刻落在该日开始至当前时刻之间。过去比赛日结果未全部核实会返回 `past_day_unverified` 并阻塞推进，不跳过、不回填已结束日期；全部核实后才按顺序前进，没有下一可玩日返回 `next_day_unknown`。`reconcile` 在事务内对单例行 `FOR UPDATE` 加锁，避免并发工作进程重复推进或回退；`read` 只读取已提交结果，不发新预测、不改指针。

路由新增 `GET /api/v1/predictions/today`、`GET /api/v1/predictions/status` 与 `POST /api/v1/predictions/refresh`。今日接口读取持久化的当前开放日，逐场返回玩法结论、锁定状态、AI 复核与失败原因；已锁定快照即使后续版本参数变更仍优先展示。只有开放日返回比赛，尚无开放日时返回 `phase=waiting`、`day=null`、空比赛及等待原因/进度；显式传 `day=YYYY-MM-DD` 且不是当前开放日返回 409，非法日期 422。自动刷新仅在当日取数窗口与预算/调用限制内运行；手动刷新返回冷却/冲突等明确状态，不覆盖上次成功结果。提示词为 `backend/app/prompts/forecast/daily_analyst_v1.md`（独立于聊天提示词锁）。

同一工作区另新增只读手动历史接口 `GET /api/v1/predictions/history/days` 与 `GET /api/v1/predictions/history?day=YYYY-MM-DD`，实现见 [`services/forecast/daily_history.py`](../../backend/app/services/forecast/daily_history.py)。它只从已保存的每日预测投影比赛日列表和历史赛前规则结论/AI 复核，不按当前时钟或配置补跑；读取会话在 PostgreSQL 使用只读事务、在 SQLite 使用 `query_only`。缺 `day` 或格式非法返回 422，无记录返回空 `games` 与提示，数据库不可用返回 503；HTTP 都带 `no-store`，不取盘口/赛程、不调用模型，也不写预测记录、调度进度或现金账本。

完整后端离线复测与真实 PostgreSQL 验收结果见最新交接。新增覆盖 0014、0015 升降级、约束、并发对账行锁与等待态；学习专项 `test_forecast_learning.py` 10 项、`test_pregame_reports.py` 16 项通过。当前 Docker 的 `/api/v1/health/storage` 返回数据库 revision `0015`，自动调度 `enabled=true/running=true`。真实赛后取数、技术统计补查和模型 `usage` 仍待首个终场日核对。

## 日常预测协议（2026-12-14，日常版已部署，自动采样未开启）

[本机程序采样](../../backend/app/services/forecast/local_day.py)按美东日期执行一次，也可显式指定 `--watch` 每 30 秒读一次已有资料，到该日结束为止。没有安装定时任务，不请求行情或真实模型。[调度](../../backend/app/services/forecast/worker.py)对正在等回答的时点持有 PostgreSQL 独立事务锁，清理跳过占用项，事务结束或断开时释放。支持保留迟到回答，不给迟到回答补分，不把已结束档位改回待办。

[身份核对](../../backend/app/services/forecast/identity.py)只接受原本一致或同美东日、唯一同主客、盘口恰好晚 10 分钟。保留两个原始时间，以较早的赛程限定截止。聊天冲突保留回答和请求号待人工核对，不生成判断。评价的 `decision` 在首次或最终选择后过滤，撤销及不能确认的更新不会复活旧方向。

[赛程登记](../../backend/app/services/forecast/slots.py)与[比分导入](../../backend/app/services/forecast/scoring.py)分别记录最近有效采集时间。内容重复时不增加版本，迟到或同一时刻的冲突不能覆盖新记录。明确待定、延期、取消时撤回原开赛时间，比赛进度与终场状态没有开赛时间时保留原修订及锁定记录。

[五层评价](../../backend/app/services/forecast/evaluation.py)按美东比赛日、协议、引擎、阶段、版本与玩法分组，逐场提供覆盖率分子及分母、估值误差、推荐与观望、Wilson 区间及首次与最终判断的成对证据。[人机对比](../../backend/app/services/forecast/comparison.py)只使用显式关联的成交前判断，分别统计注单笔数和 AI 比赛场次。[逐笔规则确认](../../backend/app/services/forecast/rules.py)按请求号去重，注单修订后旧确认失效。只影响严格比较，不修改实际结算。

[单场复盘](../../backend/app/services/forecast/timeline.py)读取指定比赛修订，按时间排列时点、快照、判断、参考、成交、终场和核对，缺失时间单列。校验来源摘要，判断与场次不符返回 404。只读接口不触发结算。列表按同一赛程修订与玩法的最新复盘分类、状态过滤，纯终场手工复盘可按玩法查到，不推断分析引擎或注单来源。[原因复盘](../../backend/app/services/forecast/notes.py)按赛程版本和玩法重建事实，终场后校验证据摘要和预期版本，追加草稿或人工确认。请求号幂等，旧赛程仅可查看。[跨场候选](../../backend/app/services/forecast/candidates.py)只使用最新已确认复盘。按玩法、分类和假设分组，使用有效引用的评分区分支持、反例和缺失。至少两场有效且有一场方向失误才可提议。提交时重新验证证据，共用实验室审核簿。

[研究对照](../../backend/app/services/forecast/evolution.py)根据 `research_inputs` 白名单逐日审计，完整批次再交实验室独立重放，核对两次摘要。接口不接收路径，审核簿不可用单独提示，研究端失败不阻断个人核对。P0-08 仅跟踪原美东 12 月 14 日授权的四档和 80 credits 预扣上限。超额、缺日志、未终结的试点均排除。[版本演练](../../backend/app/services/strategy_lab/releases.py)按玩法独立使用本机 SQLite。`record` 先锁定并重放，按预期序号追加版本组合、证据摘要、操作者和理由。切换消费批准，回滚仅恢复前一组合。[路由](../../backend/app/api/routes/evolution.py)只读，拒绝传路径。演练不改变正式版本。

[三档计划和快照](../../backend/app/services/forecast/protocol.py)只接收调用方提供的快照，复用实验室赛程和双边报价校验。`daily-v1` 按美东比赛日和 UTC 瞬时计算 240、60、15 分钟截止，60 为正式档，不借用实验室锁定、额度或赛果。时间差按上面的身份规则处理。[时点登记](../../backend/app/services/forecast/slots.py)按比赛修订和版本组登记程序和模型，先冻结共享输入，分别锁定。[双轨留档](../../backend/app/services/forecast/autonomous.py)分开保存程序卡和公开回答，以冻结输入、版本组与完成时刻校验重放。迟到不计分，超时不代填。模型默认关，改期废止旧待办，过窗记缺失。[单次调度](../../backend/app/services/forecast/worker.py)按本地快照执行程序轨，窗口内资料未齐可重试。[模型预算](../../backend/app/services/forecast/budget.py)要求供应商和任务双层授权，以美东自然日和累计次数、费用控制。先提交预扣再派发，同一时点不重发，费用未知保留预扣，超额停用。未设置网页刷新或定时任务。

## 注单核对（2026-12-14，本机已部署）

已保存的全场含加时规则或当次逐笔确认是采用比分建议的前提。尚未导入的本地终场、比分与人工结果矛盾、规则未确认均须先处理，不能混进正常批次。读取赛果用共享锁，写入比分仍独占，同批注单按确定顺序锁定。

[注单路由](../../backend/app/api/routes/wagers.py) 复用本机写入边界；[增量请求与响应](../../backend/app/api/wager_inputs.py) 保留旧请求，另收带时区的成交、实际结算时间和显式金额口径。`POST /api/wagers/reconciliations` 预览不落账，提交按请求键防重、按注单版本整批核对；[核算服务](../../backend/app/services/reconciliation.py) 只计算已声明的美式赔率和风险额/目标额，不推断赛果。差异单逐笔处理；订正、撤销和失效保留历史。旧 `settled_at` 仍只代表状态更新时间。[存储边界](storage.md) 与[接口清单](../api/README.md)。本轮 PostgreSQL 验证含并发、重启、重复提交和失败回滚。

[统计路由](../../backend/app/api/routes/statistics.py) 的 `overview` 和 `samples` 共用[个人战绩服务](../../backend/app/services/personal_statistics.py)。全量最新有效核对按北京实际结算日分组，今日与待办不受趋势筛选影响。ROI 只用明确风险额的有效子集；逐笔明细携带口径、排除原因和查询游标。账本或日期变化后旧版本返回 409。原试点、演示及研究不混入，读取失败不是空账。

## 正式预测与账本（2026-12-14，本机已开启聊天归档）

[比分刷新](../../backend/app/services/forecast/scoring.py)按真实采集完成时间处理，非终场也推进已观察时间，旧资料不能覆盖新状态。有效终场被撤回时追加撤回事件，战绩、对比、建议和复盘共同排除该版本，不回退到更旧的比分。下一份有效终场重新评分。个人现金仍由本人核实。

[判断查询与标记](../../backend/app/api/routes/references.py) 以调用编号或判断编号定位，标记独立幂等。[参考服务](../../backend/app/services/forecast/references.py) 按有效轮次取首次和最终，观望不回退。建单和订正时核对关联场次与玩法。[终场服务](../../backend/app/services/forecast/scoring.py) 只在显式刷新时导入已保存的本机终场，订正追加版本，建议须人工核实全场含加时规则。建议与差额不覆盖个人现金。[资金路由](../../backend/app/api/routes/bankroll.py) 读成交行为和可选账本，写入阈值与转账，不改变个人净额和 ROI。

[隔离 PG 测试](../../backend/tests/test_wagers_postgres.py) 41 项通过，包含流式模型替身、真实判断归档和重启、参考、注单与终场回查，见[存储边界](storage.md)。

## 聊天预测统计（2026-12-13，6ebf937 加工作区）

[calibration.py](../../backend/app/services/calibration.py) 的 `report` 按比赛和玩法保留最新有效赛前回答，过滤失败、赛中和来源越界记录，V1 档位报表与 `v2.markets` 分开。V2 观望不计胜负，单列覆盖率及成对估计 / 共识误差。`tests/test_calibration.py` 离线验证，既有路径不变。V2 报表是接口字段，非旧分档表。

## 本机运行与存储（2026-12-11）

后端在本机 Docker 组内运行。启动时执行 Alembic 升级，迁移 `0003` 管理 pgvector，`0004` 建立 PostgreSQL 注单表。lifespan 核对存储，Docker 打开记忆读取时在接受请求前用 BGE-M3 试运行一次只读检索。Docker 聊天的检索上限默认 3 秒。常规接口在 `/api/v1`，手动注单单列 `/api/wagers`。 [本机存储与验证](storage.md)

| 项目 | 当前记录 |
| --- | --- |
| 模块标识 | backend |
| 核对日期 | 2026-12-14 增量核对注单核对链路，2026-12-12 增量核对本机注单，基准 `6ebf937` 加本轮工作区改动。Docker 与长期记忆沿用 2026-12-11 核对，试点路由沿用 2026-12-05 核对，模型管理和三种模型协议沿用 2026-12-01 核对。 |
| 核对范围 | 应用骨架（`main.py`、`core/config.py`、`api/router.py`）、健康检查、模型状态、手动注单路由、模型、校验、仓储与迁移；其他模块见下级子块。本机 `backend/.env` 的实际值未核对。 |
| 实现状态 | 应用、模型、聊天、盘口、注单和日志均有入口。迁移 `0003` 建立向量表，`0004` 建立注单表。 |
| 个人核对（工作区） | [0005](../../backend/migrations/versions/0005_wager_reconciliation.py) 增可空字段与历史表；[输入](../../backend/app/api/wager_inputs.py)沿用原建单哈希语义。[核对](../../backend/app/services/reconciliation.py) 在 `/api/wagers/reconciliations` 预览或原子提交，按 ID 加锁，保留原回执、历史、当前版本；空净额可只核对赛果，旧金额不猜含义。状态时间与实际结算时间不同。隔离 PG 14 项通过（含失败回滚、订正和撤销、重启、迁移往返）；未动日常库。 |
| 2026-12-12 验证程度 | 本轮真实隔离 PostgreSQL 后端集成测试 7 项通过。验证了迁移 `0004` 的升级与回退、同键重试、并发订正和结算、重启读回及事务回滚。环境未安装 pgvector，测试从真实 `0002` 结构标记 `0003` 后执行 `0004`。 |

## 负责什么

FastAPI 是提供后端接口的 Python 框架。后端提供：
- 连通检查、存储就绪检查（PostgreSQL 与 pgvector）和模型状态；
- 长期记忆列表、详情和管理动作（编辑、确认、停用、忘记、恢复）；聊天召回与异步抽取各自默认关闭。写入、维护与重建见[存储子块](storage.md)；
- 经中转站调用模型的聊天；
- 盘口快照读取和手动更新，以及更新后在后台补取赛程、伤病、实力和效率；
- `/api/wagers` 记录手工录入的 NBA 注单，支持赛程/盘口选场、创建、列表和详情读取、订正、手动结算。`GET /api/wagers/games` 同时给出 `board`：最新盘口快照（`data/odds/<run>/snapshot.json`）里的全部 NBA 比赛，跨比赛日列出，带 `fetched_at` 与 `stale`（超过 15 分钟），新快照解析失败时不回退旧快照；`game_ref` 可用 `bdl:`（已存赛程）或 `odds:`（盘口事件），日期与对阵由快照推导。已保存的日期与对阵独立于后续快照，写入使用 PostgreSQL。创建使用请求标识防重复，且 `odds:` 引用在保存时再查一次快照新鲜度：超过 15 分钟抛 409 `odds_stale`，快照里找不到比赛抛 409 `game_stale`，`bdl:` 与手填照旧写入。修改使用版本校验拒绝过期提交。
- `GET /api/v1/predictions/spread-pilot` 读取本机 SQLite 的 [全场让分台账](spread-pilot.md)，按清单合格样本汇总；`include_score_status=true` 加入未结算场次的比分就绪状态。候选与锁定共用本地赛前快照选择；浏览器锁定提交两份来源指纹，若已变化则拒绝写入。路径、平台由 `Settings.spread_pilot_ledger_path`、`spread_pilot_book` 配置。
- `GET /api/v1/predictions/calibration` 按把握档位（高/中/低 × 让分、总分）给出样本、胜负走、命中率与平均误差：读 `data/traces/*.json` 的分析卡与 `data/season/*/season.json` 的最终比分，只读、不改台账，响应带 `Cache-Control: no-store`（成功与 503 都带），读取失败 503；`counts.settled` 是样本条数、`counts.games` 是场次。实现见 [services/calibration.py](../../backend/app/services/calibration.py)。
- `GET /api/v1/chat/usage` 返回聊天用量面板数据：读 `data/traces/*.json` 里最近 50 次完成的回答，算平均与最慢耗时、首字延迟、输入输出 token、各工具调用次数；配置了 `chat_price_*_per_million` 时折算成本（任一侧配价即按各自单价算、没配的那侧按 0；两侧都没配才是 `null`），窗口按最近 50 次已完成的回答计，断连记录不占名额，响应带 `Cache-Control: no-store`，读取失败 503。实现见 [services/chat/usage.py](../../backend/app/services/chat/usage.py)。
- 调用日志查询。

常规接口挂在 `/api/v1` 下，注单接口挂在 `/api/wagers` 下，接口说明在 `/api/docs`。聊天除了 `web_fact`（受限联网，只查伤病/首发/交易/赛程四类、按域名分 A/B/C 级）以外只读网站已保存的数据。应用骨架、配置和模型连接见本块，其余内容见下级子块：

| 子块 | 内容 |
| --- | --- |
| [聊天与提示词](chat.md) | `/chat`、`/chat/stream`、资料组装、服务端分析卡、提示词版本与锁文件 |
| [外部数据与后台取数](data-sources.md) | `/odds` 路由、盘口表、BALLDONTLIE 赛程和整季比分、DunkAPI 伤病和球队效率、盘口信号 |
| [功能块框架](blocks.md) | `services/analysis` 四层检查框架和实力块草稿（暂无调用入口） |
| [调用日志](logs.md) | 调用编号、结构化日志、聊天存档、`/logs` 接口和前端查看页 |
| [盘口取数工具](odds.md) | `scripts/fetch_nba_odds.py` 和 The Odds API 取数 |
| [本机存储与 Docker](storage.md) | 网页、后端与数据库启动组、卷、数据库连接与原有记忆表。 |

## 到哪里找实现

| 源码或配置 | 入口或关键符号 | 用途 |
| --- | --- | --- |
| [main.py](../../backend/app/main.py) | `create_app`、`lifespan`、`_register_known_secrets`、`_startup_database_check`、`app` | 创建应用，挂中间件和路由；启动时登记密钥（含数据库密码、Milvus token）、打开日志文件、各做一次最多 1 秒的连库检查和 Milvus 检查（`_startup_milvus_check`，见 [storage](storage.md)）；退出时释放连接池并关闭向量库连接 |
| [config.py](../../backend/app/core/config.py) | `Settings`、`get_settings`、`model_configured`、`database_url` | 读取基础配置、模型配置、数据库配置和 Milvus 配置（`db_*`、`milvus_*`、`vectorstore_provider`、`embedding_dim` 见 [storage](storage.md)） |
| [router.py](../../backend/app/api/router.py) | `api_router` | 注册 health、odds、chat、logs、memory 与 model settings 路由 |
| [routes/wagers.py](../../backend/app/api/routes/wagers.py) / [services/wagers.py](../../backend/app/services/wagers.py) / [services/wager_games.py](../../backend/app/services/wager_games.py) | `/api/wagers`、`/api/wagers/games`、`/api/wagers/{id}`、`/api/wagers/{id}/settlement` | 注单读取、创建、订正和结算，以及本机赛程与盘口选场（`board`）；`board_options` 与 `resolve_reference` 同时认 `bdl:` 和 `odds:` 引用。`create_app` 单独注册，PostgreSQL 结构见 [storage](storage.md) |
| [健康路由](../../backend/app/api/routes/health.py) | storage_health | 读取 database、vector 和 embedding 状态，旧 provider 保留 milvus 兼容字段。 |
| [routes/chat.py](../../backend/app/api/routes/chat.py) | `GET /model`、`ModelStatus` | 返回是否已配置、模型名和超时秒数，不请求中转站；聊天路由见 [chat.md](chat.md) |
| [schemas/chat.py](../../backend/app/schemas/chat.py) | `ChatMessage`、`OddsSelection`、`ChatRequest`、`ChatResponse` | 聊天请求和回复的字段限制 |
| [schemas/odds.py](../../backend/app/schemas/odds.py) | `OddsBoard`、`OddsEvent`、`OddsBookmaker` | 来源、采集时间、新鲜度、比赛、平台、玩法、盘口和十进制赔率；不返回 Key 或路径 |
| [routes/model_settings.py](../../backend/app/api/routes/model_settings.py) / [services/model_settings.py](../../backend/app/services/model_settings.py) | `GET/POST /model/settings`、`chat_settings` | 本机开发模式列出、新增、修改、切换或删除聊天模型配置。后端原子写入 Git 忽略的 `data/app/model-settings.json`，文件权限 `0600`。API 不回显密钥，生产模式不读取配置文件 |
| [llm.py](../../backend/app/integrations/llm.py) | `stream_model`、`request_model`、`TextDelta`、`ModelError` | 适配 Responses、Chat Completions 和 Anthropic Messages 的流式回答 |
| [routes/memory.py](../../backend/app/api/routes/memory.py) / [schemas/memory.py](../../backend/app/schemas/memory.py) | `GET /memory`、`GET /memory/children/{child_id}`；`MemoryTreeResponse` | 只读；返回 `{parents, children, log}`，字段对齐前端 `types/memory.ts`；数据库不可用 503，不存在 404；详情见 [storage](storage.md) |
| [embeddings.py](../../backend/app/integrations/embeddings.py) | `get_embedder`、`embedding_state` | 本机/HTTP/假嵌入，按选择惰性使用；健康状态不发嵌入请求。见 [storage](storage.md) |
| [vectorstore.py](../../backend/app/integrations/vectorstore.py) | get_vector_store | 日常选择 PgVectorStore，旧 Milvus 和离线 FakeVectorStore 显式选择。 |
| [pyproject.toml](../../backend/pyproject.toml) | `requires-python`、`dependencies` | Python 3.12 起；依赖 alembic（>=1.14,<2）、fastapi、httpx、jsonschema（>=4.23,<5）、psycopg[binary]（>=3.2,<4）、pydantic-settings、pymilvus（>=2.5.18,<2.6）、sqlalchemy（>=2.0.36,<2.1）、uvicorn；`[tool.uv] package = false`；具体版本见 uv.lock（2026-11-16 锁定 alembic 1.20.1、psycopg 3.3.9、sqlalchemy 2.0.57；2026-11-17 锁定 pymilvus 2.5.18，连带 pandas、pyarrow、grpcio、milvus-lite、faiss-cpu 等，体积大） |
| [backend/.env.example](../../backend/.env.example) | `DOGHUNT_*` | 模型和基础配置示例；开发存储的密码、端口、数据库连接变量与 Milvus 连接变量（见 [storage](storage.md)） |
| [Makefile](../../Makefile) | `make setup`、`make backend`；`storage-*`、`db-migrate`、`db-current`、`memory-init`、`memory-seed` 见 [storage](storage.md) | 安装依赖；在 127.0.0.1:8000 启动并自动重载 |
| [models](../../backend/app/models/__init__.py)、[repositories](../../backend/app/repositories/memory.py)、[services/memory](../../backend/app/services/memory/__main__.py) | 记忆表模型、仓储、父块目录、命令行与 Milvus 初始化（P3、P4） | 见 [storage](storage.md) |
| [tasks](../../backend/app/tasks/__init__.py) | 只有文档字符串 | 预留目录 |

## 输入、输出和依赖

- 启动：`create_app` 先配置控制台日志，再创建 FastAPI（文档 `/api/docs`，接口格式 `/api/openapi.json`）。随后挂上 `TraceMiddleware`（见 [调用日志](logs.md)），并分别以 `/api/v1`、`/api/wagers` 注册路由。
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
  | vectorstore_provider、embedding_dim | pgvector 精确搜索，BGE-M3 为 1024 维；milvus_uri 仅旧适配器使用 |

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
| 应用、健康检查、模型状态 | 已实现；`/health` 不查外部服务或存储，`/health/storage` 查 Postgres 和配置的向量实现 | `create_app`、`health`、`storage_health`、`model_status` |
| 模型连接 | 已实现，流式和完整返回两种 | `llm.py` |
| 聊天、盘口与后台取数、调用日志 | 已实现，见下级子块 | [chat](chat.md)、[data-sources](data-sources.md)、[logs](logs.md) |
| 功能块框架 | 部分实现，无调用入口 | [blocks](blocks.md) |
| 数据库和持久化 | pgvector 与五张业务表共库，写入、重建和整库迁移已验证。 | [存储子块](storage.md) |
| 通用任务、超时恢复、定期维护 | 未实现；只有盘口更新后的后台线程，没有持久任务和失败恢复 | `tasks`、[data-sources](data-sources.md) |
| 记忆召回、写入和正式预测保存 | 可选召回；完整聊天可排入异步抽取队列（默认关），一次聊天只提交一条抽取结果；正式预测保存后置 | [service.py](../../backend/app/services/chat/service.py) · [memory_jobs.py](../../backend/app/tasks/memory_jobs.py) |

## 验证记录

2026-12-01：`python -m unittest discover -s tests -q` 通过。`test_model_settings.py` 用临时文件核对配置生效、回退、密钥不回显、文件权限及访问限制，并用模拟上游验证流式协议。

| 日期 | 方式或命令 | 实际结果与边界 |
| --- | --- | --- |
| 2026-12-12 | 注单盘口选场：`coding_check` 的 `backend-offline-tests`、`backend-wagers-pg-isolated`；并用临时 PostgreSQL + `uvicorn :8016` 实测 `/api/wagers/games` 与 `POST /api/wagers` | 离线 `Ran 578 tests / OK (skipped=19)`；`backend-wagers-pg-isolated` 7 项通过（含 0004 升回滚与真实 `odds:`/`bdl:` 引用）。真实快照下 `board.status=available`、`stale=true`，`odds:` 引用创建 201 并把比赛日推导为 `2026-12-11`、`time_source=odds`。宿主无 pgvector，`backend-pg-isolated`、`storage-check`、`backend-db-integration` 因环境（无 vector 扩展、Docker 未运行、uv 缓存被沙箱拒）未通过，与本改动无关 |
| 2026-12-12 | 盘口快照过期硬拦：`coding_check` 的 `backend-offline-tests`、`backend-wagers-pg-isolated`；`test_wagers.py` 单跑 | 离线 `Ran 581 tests / OK (skipped=19)`；`backend-wagers-pg-isolated` 7 项通过。`test_wagers.py` 17 项通过，其中新增 3 项覆盖 `odds_stale` 的 15 分钟阈值两侧、`odds:` 过期拒绝（409 `odds_stale`）与新鲜时照常解析。未跑端到端 HTTP：`POST /api/wagers` 的 `odds_stale` 分支只经服务层单测，路由用通用 `WagerError` 映射（[routes/wagers.py](../../backend/app/api/routes/wagers.py)），真实浏览器里未触发过 |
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
