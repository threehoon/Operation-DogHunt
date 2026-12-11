# Operation DogHunt｜代码现状总览

这是一个以聊天为入口的 NBA 分析项目。“比赛与盘口”页查看已开盘比赛、让分与大小分，并手动更新报价。聊天读取保存的快照，服务端给出分析卡，模型负责解释。[预测记录页](docs/codebase/frontend.md)直接写 [NBA 全场让分试点](docs/codebase/spread-pilot.md)台账：页面上方是今日候选，可在锁定窗口内一键锁定、赛后结算并保存当日清单，下方是台账明细与同样本对照；命令行仍可做同样的事和离线回测。效果统计页默认展示这份真实台账的指标，沙盘演示数据要显式开启，真实样本仍待积累。设置可调整本机偏好和聊天模型，长期记忆可在网页管理。前端还提供 3D 启动页和 3v3 沙盘比赛原型。
父块像一本书的目录：先在这里看各部分做到哪，再进入子块找具体代码。这里的文档描述开发项目；产品内部计划中的“父子块记忆”是另一项尚未实现的功能。

## 这份文档核对到哪里

| 项目 | 当前记录 |
| --- | --- |
| 2026-12-11 增量核对 | 本机 Docker、数据库迁移、精确搜索、3 秒检索预算及真实网页聊天验收，旧三容器已清理且全部卷保留。基准 `c5bba25` 加本轮改动。见[整库迁移验收](docs/handoff/2026-12-11-长期记忆整库迁移与Docker验收.md)。 |
| 2026-12-05 增量核对 | `dev` 基准 `bebf959` 加本轮未提交改动；仅核对全场让分网页选源、清单可用性、结算预检及正式台账展示，见[试点子块](docs/codebase/spread-pilot.md)、[前端子块](docs/codebase/frontend.md)、[后端路由](docs/codebase/backend.md)。 |
| 最近核对 | 2026-12-02（聊天 Agent 模式：工具层、决策轮、会话层、开关，以及 Agent 工具规则迁入提示词版本锁，基准 `a30623e` 加本次改动）。2026-12-01（模型配置、预测记录页、让分试点只读台账与聊天提示词，基准 `a30623e` 加本次改动）。P5.1–P5.3 沿用 2026-11-18 核对。 |
| 核对范围 | 2026-12-03（试点台账网页闭环）：核对 `spread_pilot/web.py`（新增）、`spread_pilot/prediction.py` 的 `prospective_issues`、`spread_pilot/ledger.py`、`routes/predictions.py`、`tests/test_predictions_web.py`（新增）、前端 `components/records/SpreadPilotCandidates.vue`（新增）、`SpreadPilotRecords.vue`、`components/stats/SpreadPilotScore.vue`（新增）、`StatisticsView.vue`、`api/spreadPilot.ts`、`types/spreadPilot.ts`、`docs/api/README.md`；更新 spread-pilot、frontend 子块与本块。此前 2026-12-02（受限联网 P2）：核对 `integrations/websearch.py`、`services/chat/tools.py` 的 `web_fact` 与 `WEB_KINDS`、`services/chat/agent.py` 的联网计数、`config.py` 的四个 `web_search_*`/`max_web_calls` 字段、`tests/test_chat_web.py`、`prompts/chat/modules/agent/chat_agent_v2.md` 与锁文件、`docs/api/README.md` 与 `local-addresses.local.md`；更新 chat、data-sources 子块与本块。2026-12-02：本次核对 `integrations/llm.py`（新增 `ToolCall`、`ModelTurn`、`request_json` 与三协议工具解析）、`services/chat/tools.py`、`services/chat/agent.py`、`services/chat/session.py`、`services/chat/service.py` 的两条入口与会话钉住、`schemas/chat.py` 的 `session_id`、`config.py` 的三个 Agent 字段、`tests/test_chat_agent.py`、`tests/test_chat_session.py`、`tests/test_memory_lifecycle.py` 的 `_build` 桩、`.env.example`、前端 `api/chat.ts` 与 `views/ChatView.vue` 的 `session_id` 传递、`prompts/chat/modules/agent/chat_agent_v1.md` 与提示词包的附加块（`ADDONS`、`addon`、`agent_prompt`、`_check_addons`）、`agent.py` 的 `rules`/`version`、锁文件的 `addons`；更新 chat 子块、本块与交接索引，其他模块未重新核对。2026-12-01：本次只核对 `spread_pilot/backtest.py`、`spread_pilot/__main__.py`、`tests/test_spread_pilot.py`、`Makefile` 与 docs 清理涉及的链接；更新 spread-pilot 子块、本块与 `docs/README.md`，其他模块未重新核对。之前 2026-11-18：嵌入、记忆仓储查询、召回、健康和聊天接入（storage、backend、chat 子块）。2026-11-17 数据库接入 P3、P4：后端 `models/memory.py`、迁移 `0002`、`repositories/memory.py`、`schemas/memory.py`、`routes/memory.py`、`router.py`、`services/memory/`（`parents.py`、`__main__.py`、`vector_init.py`）、`integrations/vectorstore.py`、`config.py` 的 Milvus 字段、`main.py` 的 Milvus 启动检查、`/health/storage`、测试隔离、`Makefile` 的 `memory-*`、`.env.example`、`pyproject.toml`/`uv.lock`；更新 storage、backend 子块，其他模块未重新核对。之前 2026-11-16 数据库接入 P2：后端 `db/`、`config.py` 数据库字段、`main.py` 启动检查、`/health/storage`、`migrations/`、`Makefile` 的 `db-*`、测试隔离；更新 storage、backend 子块，其他模块未重新核对。之前同日 P1：新建 storage 子块（`deploy/`、`scripts/check_storage.py`、`make storage-*`），backend 子块只改了相关几行；其他模块未重新核对。上一次：2026-11-15 main 合并审查：核对 `73d2400..50f5355` 差异，重点为聊天分析卡、数据源、流式断连、日志权限与前端调用方；修复所选平台缺玩法时跨平台补线的问题，更新 chat 子块。此前阶段 4.4 的代码地图拆分和其他模块历史核对见各子块；未重新全量核对 |
| 最近全量核对 | 2026-11-11；覆盖当时已登记模块的代码与关键配置，不含依赖、生成产物和密钥文件 |
| Git 基准 | 2026-11-17 P3、P4 以 `dev` 的 `2f6eb9a`（P2 提交）加当时改动为基准，已提交 `8bc09cf` 并推送 `origin/dev`；2026-11-16 P2 以 `dev` 的 `90b131c` 加未提交改动为基准；P1 以 `f528ea5` 加当时未提交改动为基准；此前 main 合并审查以 `50f5355` 为起点，确切合并与远程状态见最新交接 |
| 运行验证 | 2026-12-03：试点台账网页闭环。后端离线 543 项通过（12 项集成默认跳过），新增 `test_predictions_web.py` 31 项覆盖候选阶段（无 issue / lock 窗口内 ready / 窗口前 waiting / 窗口后 closed / 已锁定 frozen / 旧场次不列 / 没存清单 plan_missing）、CLI 报错文本与顺序不变、旧盘口不静默使用（窗口内 `sources_stale`、窗口后 `closed`）、freeze 只写一次且重复被拒、没清单拒绝锁定、settle 三态与 `score_not_ready`、清单外记录进 `diagnostics`、plan 条件与只存一次、冻结后补清单给 `plan_after_freeze`，路由 200/422 中文/503（含 `KeyError` 归 503）都带 `no-store`，独立复核的 H1/H2/M1–M5/L1/L2 已修；试点 31 项、生产构建（323 modules）、`frontend-component-imports`、`frontend-focus-ring` 通过。真实进程冒烟（Uvicorn :8000）：候选 200 返回 4 场 `waiting` 与四条阻挡原因、`POST /plan`/`freeze`/`settle` 均 422 中文原因、`GET /spread-pilot` 空台账；冒烟后已停进程。**未做浏览器内视觉核对**（本机前端依赖里没有 Playwright），未调用付费模型。2026-12-02：后端离线测试 512 项通过（12 项集成默认跳过），`prompt check` 通过，其中 `test_chat_agent.py` 44 项覆盖工具分发、事件信封取球队一侧、路径白名单、截断标记、三协议工具解析、决策轮上限、两条入口的开关分支、复核补的 5 项回归、Agent×会话交叉与工具规则来自版本锁（缺附加块按 503 报错），`test_chat_session.py` 20 项覆盖同会话复用/未选场不钉住/失败轮次不推进/流式 429 不留会话也不删别人的会话/换场作废/过期与上限/存档记 Agent 提示词版本，`test_chat.py` 54 项含附加块登记与哈希校验、块名不符或未登记时拒绝加载、编码损坏返回问题列表、锁文件丢失后自动重建，`test_chat_web.py` 15 项覆盖域名分级（含 `nbaanalysis.example` 不误判 A）、联网规则不再要求写来源（`rules` 里不出现「A 级｜」与抓取时间）、丢弃赔率与社交源、两段检索的 `attempts` 与 `include_domains`、联网预算、网页摘要的闭合标签转义；P4 另新增 18 项（含复核补的 3 项：窗口按完成的回答计、单侧价格也折算、被拒流式不删他人会话）：同会话第二条请求 429 且完成后恢复、两段对话并行不被挡住（service 层与 Agent 层各一条）、`_plan_stream` 的起止事件与失败原因、`done` 事件带 `tools`/`rounds`/`elapsed_ms` 且存档 `meta.tool_calls` 同形，以及 `test_chat_usage.py` 10 项覆盖延迟与 token 平均、未完成与坏文件跳过、老归档按 `started_at`/`ended_at` 兜底、工具按名字计数、价格折算（任一侧配价即算）与「没配价格返回 null」、窗口按 50 次完成回答而不是 50 个文件、路由 200/503 都带 `no-store`；`/chat/usage` 在仓库真实归档上跑通（16 次完成回答、平均 19.4 秒、最慢 37.0 秒、输入 200438 / 输出 12618 token）；前端 `npm run type-check` 与 `npm run build`（317 modules）通过（补回 `ChatTurn` 导入后从 310 升到 317：之前该组件根本没进依赖图），打字机节奏用临时脚本实测（一次性到达 1600 字约 1.2 秒线性展开、`prefers-reduced-motion` 直接整段、`flush` 立即补齐）；用真实快照跑了一次 8 个工具的冒烟（盘口 12 场、分析卡 12 张、回测 225 场）；另用真实模型（gpt-6.2-sol，同一会话三轮：首轮取数作答、追问钉住快照、换场重算）跑了 9 次调用，逐轮核对答案与存档（`session.round`/`reused`、`sources.carried`、`prompt_locked`、`agent_prompt_locked` 均符合预期）；另用带 `web_fact` 的真实模型跑两轮（Tavily 已配置，模型自行联网 2 次、引用 A 级官方链接并如实写「抓取时间未提供」，追问轮按官方/媒体/无链接分类），存档 `agent_prompt` 为 `chat_agent_v2`；真实检索两段策略各测一次，第一段域名限定即可命中 A/B 级；P3 校准 21 项覆盖让分（主队热门赢/输盘、客队受让与客队热门）、总分判定、走盘、样本不足、同场去重、坏文件、场次与条数分开计数、缺区间计数、卡片缺 `event_id` 时按归档键区分、高把握样本不足提示、路由 200 与 503 都带 `no-store`，召回/审核补一条「候选召回不到、确认后才召回」的断言，`calibration.report()` 在仓库现有归档上跑通（17 次归档 / 20 条卡片样本 / 去重后 5 场 10 条可结算；让分 1 胜 4 负、命中率 0.2，总分 3 胜 2 负、0.6，高把握一条也没有，页面如实提示）。2026-12-01：让分试点 31 项离线测试通过（`cd backend && .venv/bin/python -m unittest tests.test_spread_pilot`），`pilot backtest` 在真实本地数据实际运行一次并复现上述误差；未调用真实模型、未刷新盘口。之前 2026-11-17 P3、P4：302 项离线测试通过（10 项集成默认跳过），真实 Postgres 集成 6 项、真实 Milvus 集成 4 项、`storage-check` 通过（P4 复核修复后实现方运行）；8010 端口停 Milvus 等实测为实现方报告；P3、P4 独立复核问题已修复并复查；未调用真实模型或外部数据。2026-11-16 P2：208 项离线测试通过（4 项集成默认跳过），`make storage-up` 起的真实 Postgres 上集成测试 4 项通过，日常库迁移往返、8010 端口停库启动实测；未调用真实模型或外部数据。P1：本机 Docker 实际起停四个存储容器，`make storage-check` 通过，后端 177 项离线测试通过；没有改后端代码。2026-11-15 main 合并审查：后端 177 项离线测试与 `prompt check` 通过，前端 `npm run build`（含类型检查，295 modules）通过，本轮没有调用真实模型或刷新外部数据。此前同日真实模型核心回归与浏览器分析卡验证为历史结果，见 chat、frontend 子块。另：同日起真后端 + 前端开发服务器，用 CDP 驱动的无头 Chromium 在 1440/768/390 三种宽度截图核对 P4 界面（工具条、元信息、命中率表、用量面板），并补上「组件未导入」这类构建查不出的缺陷（新增 `frontend-component-imports` 检查，已做负向测试），详见 [P4 视觉验收](docs/handoff/2026-12-02-P4视觉验收.md)；同日第二轮把键盘 Tab 顺序与焦点可见性、768 宽断点、输入法组字逐条实测，修掉聊天输入框关掉 outline 后没有替代焦点环（`ChatComposer.vue` 补 `textarea:focus-visible`）与 768 宽「合计」被拆成两行，新增 `frontend/scripts/check-focus-ring.mjs`（`check:focus`）与 `.uma/coding.json` 第 14 项检查 `frontend-focus-ring`（同样做过负向测试），另确认站点只有暗色主题、对比度告警属检查器误报、页面级无横向溢出、输入法组字回车不发送 |

## 父块：模块与完成情况

| 模块 | 负责什么 | 实现状态与实际可用边界 | 详细子块 |
| --- | --- | --- | --- |
| 前端网站 | 用户看到的页面和操作入口（3D 启动页与比赛另见下一行） | 聊天、比赛与盘口、本机偏好、长期记忆可用。预测记录页可以保存清单、锁定、结算；效果统计先展示正式台账，演示须显式开启 | [前端子块](docs/codebase/frontend.md) |
| 3D 启动页与沙盘比赛 | `/welcome` 3D 指挥室和 3v3 街机篮球 | 部分实现：启动页与进入流程可用，比赛可打完一场（第三轮：身体对抗、协防掏球、完美出手必进）；不支持触屏，未经真人试玩 | [启动页与比赛子块](docs/codebase/frontend-game.md) |
| 后端服务 | 应用、配置、健康检查、模型连接 | 日常 FastAPI 在 Docker 中运行，读取原有 data/。存储接口报告 PostgreSQL 和 pgvector 状态。Compose 默认读取记忆、自动抽取默认关闭。 | [后端子块](docs/codebase/backend.md) |
| 本机存储与 Docker | 日常启动网页、后端、PostgreSQL 17 + pgvector | 整库已恢复，迁移 0003 在新卷建立 1024 维精确搜索。日常组名 doghunt，网页入口只绑定本机。 | [存储子块](docs/codebase/storage.md) |
| 聊天与提示词 | 聊天接口、拼资料、分析卡、提示词版本、Agent 模式 | 同一对话一次一条、不同对话并行（匿名请求不占名额，同会话重复提问 429）。服务端算分析卡，模型按卡解释。静态提示词 2678 字（版本锁管五个模块），送模型的上下文省略重复字段；回答里不写资料来源、等级与采集时间，平台名保留。Agent 工具规则另存为版本锁的附加块 `chat_agent_v3`（611 字，不并入静态哈希）：缺登记、块名不符或文件损坏时 `check` 与离线测试报错，Agent 路径在响应头前按 503 失败；内容与哈希不一致只记 warning，存档 `agent_prompt_locked` 标出。Agent 模式（`DOGHUNT_CHAT_AGENT_MODE`，默认关）先让模型调 9 个只读工具取数再作答（其中 `web_fact` 会联网，结果只用于判断、写进回答时不标来源）；带 `session_id` 且已选场时同一对话复用钉住的盘口快照，追问要先说明改了哪一条结论（未选场不钉，避免换队追问拿到上一队的比赛）；关闭时仍是单次调用 | [聊天子块](docs/codebase/chat.md) |
| 外部数据与后台取数 | 盘口接口、更新后台取数、赛程比分与伤病效率 | 已实现：`/odds` 读快照与手动更新，更新后 `start_extras` 在后台取 BALLDONTLIE 赛程比分与整季比分、DunkAPI 伤病与球队效率，只用免费档；市场信号 | [外部数据子块](docs/codebase/data-sources.md) |
| 全场让分试点 | 按日固定赛程、独立估计、赛前锁定、赛后结算、同样本对照和离线回测 | 网页与 CLI 写同一份 SQLite，共用 `prospective_issues`；清单和预测等待账本读写锁后重新核时，提交前越界即回滚。网页保留合规赛前盘口并在锁定时核对预览来源，区分采集、锁定和比分就绪状态。统计在赛果未齐时也展示覆盖率。`make backtest` 只读本地资料；已核对的盘口对照里方法误差高于市场。真实比赛日闭环和连续前瞻样本仍待验证 | [让分试点子块](docs/codebase/spread-pilot.md) |
| 功能块框架 | 功能块提示词的读取、检查与纠正 | 部分实现：四层检查和纠正一次可用，只有草稿实力块 strength_v2；`run_block` 没有调用方，结果不保存，从未用真实模型跑过 | [功能块子块](docs/codebase/blocks.md) |
| 调用日志 | 调用编号、结构化日志、聊天存档与 `/logs` 页 | 已实现：每个请求有编号，日志按日写 JSONL（14 天），聊天存档最近 200 次（含分析卡），读取接口只限本机；前端 `/logs` 页按编号查步骤，报错提示附编号链接 | [调用日志子块](docs/codebase/logs.md) |
| 盘口工具 | 获取并保存比赛盘口，供网站和聊天使用 | 脚本及网页手动取数已验证，聊天可读历史快照。新快照保留微秒精度的采集完成时间供让分试点核对 | [盘口工具子块](docs/codebase/odds.md) |

实现状态与验证分开：本表说明代码中有什么，本轮是否实际运行见各子块。

## 各部分怎样连接

启动页链路：每个标签页首次打开任何地址 → 路由守卫转到 `/welcome` → `StartupView` 显示标题、进入按钮和模块菜单，并懒加载 `startup/stage` 绘制 3D 指挥室 → 点击“进入系统”前往原本要打开的地址，或从菜单、场景里的设备直接进入某个模块。启动页不套公共布局，停留期间不请求后端。

网站当前链路：进入系统后，内页外壳 `AppShell` 通过 `stores/system.ts` 读一次后端连接、模型是否已配置和最新盘口快照（Docker 用 Nginx、独立开发用 Vite 转发 `/api` → FastAPI 的 `/api/v1/health`、`/model`、`/odds`，都是只读，不调用模型、不取新盘口）→ 顶部状态条显示这些读数（设置页也读取同一运行状态）。Vite 是本地开发和构建工具；FastAPI 是提供后端接口的 Python 框架。

演示数据链路：`preferences.demo` 统一控制比赛、记录、统计和记忆。真实盘口存在时比赛页优先显示真实数据。可从设置、提示带、顶部演示按钮或 Ctrl/⌘+K 修改。演示内容不发送给后端。

记录与统计链路：`RecordsView` 上方经 `GET /api/v1/predictions/spread-pilot/candidates` 读今日候选，按 `phase` 决定是否显示「锁定」，写入走 `POST .../spread-pilot/games/{id}/freeze`、`.../settle`、`.../plan`；下方经 `GET /api/v1/predictions/spread-pilot` 读台账，详情展示锁定报价、结算与来源。`StatisticsView` 默认渲染真实台账的四项指标（`SpreadPilotScore`），带 `?demo=1` 才进入沙盘演示，此时与记录页共享 `useRecordScope` 筛选和 `domain/metrics.ts` 汇总，演示记录可导出 CSV。

设置链路：`SettingsView` → `stores/preferences.ts` → 本机 localStorage 保存赔率格式、默认报价平台、动态背景与演示偏好，修改即时生效；运行状态复用 `stores/system.ts`，检查只读，不触发真实模型或供应商刷新。本机开发的「模型管理」经 `/api/v1/model/settings` 保存或切换聊天模型。未启用本机配置时使用后台默认模型。

盘口链路：独立 `/matches` 页面 `MatchesView` → `MatchBoard` → `GET /api/v1/odds` 只读本地快照；点击“更新盘口” → `POST /api/v1/odds/refresh` → 复用 `scripts/fetch_nba_odds.py` 的取数与保存函数 → The Odds API → 新建快照 → 网站显示；随后 `board.start_extras` 在后台线程取一次 BALLDONTLIE 赛程与比分存到 `data/schedule/`（未配置 Key 跳过），再取 DunkAPI 伤病存到 `data/injuries/`（4 小时内不重复）、DunkAPI 球队效率存到 `data/team_stats/`（20 小时内不重复）、BALLDONTLIE 本季整季比分存到 `data/season/`（6 小时内不重复，增量更新）；失败只记日志，不影响盘口更新结果。脚本仍可独立运行。

模型聊天链路：`ChatView` → `POST /api/v1/chat/stream`（历史消息、可选比赛与平台标识）→ 服务端 `read_board` 只读最新快照，并读历史快照、赛程比分、伤病、整季比分与球队效率 → `context/payload.py` 的 `build_payload` 按选场或球队聚焦（`context/teams.py`）取比赛，再由 `match_analysis.analyze` 给每场算分析卡（进程内缓存，`chat.context` 记耗时与命中）；未选场时每场只留分析卡用到的平台报价 → `prompt/` 包把五个版本文件拼成静态提示（锁文件记录哈希）+ 北京时间 + 资料与历史消息 → Agent 模式可先调只读工具（`web_fact` 是唯一会联网的：只查四类时效事实并按域名分 A/B/C 级）→ 先推 `analysis` 事件，再按所选模型协议请求服务商并逐段转发文字（SSE），收到完整完成事件才算交付 → 网页先显示分析卡（`AnalysisCards.vue`），文字逐段显示，完成后安全 Markdown 排版（不执行 HTML），失败丢弃半截内容。不自动更新外部盘口，选场失效时返回 409，正在处理别的请求时返回 429；`App.vue` 保留切页前的聊天。密钥仅在后端；`GET /api/v1/model` 只检查配置，不消耗额度。

调用日志链路：`TraceMiddleware` 给每个请求生成编号并放进响应头 → 各处 `applog.event` 写日志（脱敏后按日写 JSONL；后台线程显式带父编号）→ 聊天结束时 `save_archive` 存完整输入、分析卡与回答 → `/logs` 页面经 `GET /api/v1/logs/traces` 读文件、按编号归组显示；前端报错提示从 `TraceError` 取编号链接过去。只在后端真正启动时写文件，离线测试不写。

功能块链路（框架，尚无入口）：`prompts/blocks/*.md` + `.schema.json` → `registry` 自检 → `checks.prepare_input` 只收本块指标 → `assemble` 拼装指令与 `<game_data>` → `runner.run_block` 调用 `request_model` → `check_reply` 做结构与业务检查，错误时纠正一次。设计见 [功能块提示词与校验开发文档](docs/design/功能块提示词与校验开发文档.md)。

## 重要缺口与未决事项

- [前端](docs/codebase/frontend.md)：正式预测/复盘保存、赛果、真实统计、多人隔离和汇总分析待实现；旧版复盘填写/归档入口已退出当前路由。模型管理入口限本机开发模式。用户已确认保留自动演示，并要求三页界面、数据与交互一起切换到深色方案。2026-11-14 的样式取向是本地按使用者要求定的，未经项目负责人或美术评审。手机实机及低性能设备未验证。
- [后端](docs/codebase/backend.md)：正式预测记录与通用任务恢复未实现；记忆召回和聊天后的自动写入已经接入并各自默认关闭，未调用付费模型验证抽取。
- [本机存储](docs/codebase/storage.md) 的日常库有 5 条分类、0 条旧笔记。换词找回笔记使用隔离样例验收，原阈值对部分无关问题也会返回结果。
- [聊天](docs/codebase/chat.md)：新版提示词有离线校验，实际模型回答、耗时及计费 token 待复测。
- [功能块](docs/codebase/blocks.md)：提示词内容是草稿，角色与分析方法待定义；指标程序、批量运行和结果记录未实现，未做真实模型调用。
- [调用日志](docs/codebase/logs.md)：多个后端进程同时写同一天的日志没有加锁；`/logs` 页顶部位置栏显示“未知位置”（`StatusStrip` 只认启动页模块列表）。
- [盘口工具](docs/codebase/odds.md)：已选择手动更新；赛程与比分已由后端接 BALLDONTLIE 免费档（休息天数与近 30 天战绩，需用户配置 Key），伤病、节奏与攻防效率接 DunkAPI 免费档，整季实力分由 BALLDONTLIE 比分推算；聊天不会自动请求供应商更新盘口。

## 从哪里开始看

- 启动项目、配置与常用命令：[README](README.md) 和 [Makefile](Makefile)。
- 外部 API 与内部接口地址：[统一清单](docs/api/README.md)；地址改动后使用 [api-address-maintenance](.agents/skills/api-address-maintenance/SKILL.md) 同步。
- 目录的设计理由：[项目目录说明](docs/guides/项目目录说明.md)；产品目标：[需求文档](docs/requirements/NBA预测网站需求文档.md)。
- 开发接手记录：[交接索引](docs/handoff/INDEX.md)。需求说明目标，本说明书记录代码现状。
- 维护文档：调用 `$codebase-map`；流程与跨库复制方式见 [Skill](.agents/skills/codebase-map/SKILL.md)。

## 最近维护

| 日期 | 范围 | 主要变化 |
| --- | --- | --- |
| 2026-12-02 | 回答里不再标注资料来源（提示词改版） | 起因：用户看真实回答时指出因素表整列「资料（北京时间）」和 A 级、采集时间让阅读变累，只要结论和理由；平台名保留（不同平台的线不同）。新增四个版本：`chat_sources_v7`（398→314 字，等级只用于内部取舍、冲突与缺失用自然语言说明）、`chat_odds_v12`（1333→1386 字，报价只写玩法与平台、过期只说可能过期）、`chat_output_v8`（407→417 字，因素表从四列改三列）、`chat_agent_v3`（610→611 字，联网结果只用于判断、正文不写来源与链接）。锁文件 `static_chars` 2699 → 2678、`static_sha256` 改为 `88b4045f764b`，`addons.agent = chat_agent_v3`；`records/CHANGELOG.md`、`records/issues.md`（I-011）、`eval/eval_cases.md`（E-016）与 `README.md` 版本表同步。`test_chat_web.py` 的版本断言改读 `agent.version()` 并新增「规则里不再要求写来源」用例，离线 512 项通过；E-016 未跑真实模型。 |
| 2026-12-02 | P4 视觉验收（真后端 + 真数据） | 起后端与前端开发服务器，用 CDP 驱动的无头 Chromium 在 1440 / 768 / 390 三种宽度截图核对聊天工具条、回答元信息、命中率表与用量面板。发现并修复：`frontend/src/views/ChatView.vue` 漏了 `import ChatTurn`（模板里三处用到，`vue-tsc` 与 `vite build` 都不报，页面只打一条 Vue warn 后什么都不渲染）；元信息同时显示客户端与服务端耗时导致「10.8 秒 … 服务端 10.7 秒」重复；本地工具 0 ms 显示成「0 ms」。新增 `frontend/scripts/check-component-imports.mjs`（`npm --prefix frontend run check:components`）与 `.uma/coding.json` 的 `frontend-component-imports` 检查，扫描 `src/**/*.vue` 模板里用到的 PascalCase 组件是否都有导入，`RouterView`/`RouterLink`/`Transition` 等走白名单；已做负向测试（删掉导入 → 退出码 1 并指名组件）。页面读到的真实数字：命中率让分 5 条 1 赢 4 输（平均误差 15.7）、总分 5 条 3 赢 2 输（14.8），用量面板 16 次回答、平均 19.4 秒。截图见 [P4 视觉验收](docs/handoff/2026-12-02-P4视觉验收.md) |
| 2026-12-02 | P4 视觉验收第二轮：键盘焦点与 768 宽 | 用 CDP 发 `Tab` 走完聊天页与统计页：24 步到输入框，除输入框外每个可聚焦元素都有 2px 描边。`frontend/src/components/chat/ChatComposer.vue` 的 `textarea { outline: 0 }` 带 scope 属性压过全局 `:focus-visible`，实测没有焦点环，补 `textarea:focus-visible`（2px 青色内描边）；同轮补 `MemoryInspector.vue` 的编辑器 textarea 与 `CommandPalette.vue` 的搜索框（`.palette-search:focus-within`）。768 宽下 `ConfidenceCalibration.vue` 的「合计」被挤成两行、命中率格的「（1 赢 / 4 输）」从中间断开，改首列 `nowrap` 并让胜负走单独成行。新增 `frontend/scripts/check-focus-ring.mjs`（`check:focus`）与第 14 项检查 `frontend-focus-ring`，负向测试通过（删掉焦点样式 → 指名文件并退出 1）。另确认：站点只有暗色主题（`tokens.css` 的 `color-scheme: dark`），对比度告警是检查器认不出 `color(srgb …)` 的误报，768/390 无页面级横向溢出，输入法组字提交后不重复发送。截图见 [P4 视觉验收](docs/handoff/2026-12-02-P4视觉验收.md) |
| 2026-12-02 | P4 并发与用量面板 | 并发从全局 `Semaphore(1)` 改成按会话：新增 [services/chat/gate.py](backend/app/services/chat/gate.py) 的 `Gates`（正在跑的会话编号集合，同会话第二条请求直接 429、不排队，不同会话并行，匿名请求不占锁），`service.py` 拆出 `_chat_under_lock`、流式入口用 `hold()` 包住登记与生成器。工具活动：`agent.py` 的 `_plan_stream` 产出 `ToolStarted`/`ToolFinished(name, index, ok, ms, error)`，`service.py` 转成 SSE `event: tool`（`phase: start/done`），`ChatResponse` 增 `elapsed_ms`、`first_token_ms`、`rounds`、`tools`，存档 `meta` 同步记一份。新增 [services/chat/usage.py](backend/app/services/chat/usage.py) 与 `GET /api/v1/chat/usage`（最近 50 次完成回答的平均/最慢耗时、首字延迟、token、工具次数，配置价格时折算成本，`Cache-Control: no-store`，失败 503）、配置 `chat_price_input_per_million`/`chat_price_output_per_million`（默认 0 = 不折算）。前端：`ChatView.vue` 边收边显示工具条（新增 [ToolTrace.vue](frontend/src/components/chat/ToolTrace.vue)）、回答元信息补工具次数与轮次，统计页新增 [ChatUsage.vue](frontend/src/components/stats/ChatUsage.vue) 面板。新增 18 项测试（并发与工具事件、非流式元信息、用量聚合；其中 3 项为复核后补），离线测试 511 项通过（12 跳过）；独立复核后修正：流式入口在拿锁前不再写会话（被 429 的请求不能删掉赢家的钉住快照）、窗口改成按「已完成的回答」计 50 条、工具事件按 `index` 配对、成本口径写明「任一侧配价即算」 |
| 2026-12-02 | P3 校准与经验审核 | 新增 [services/calibration.py](backend/app/services/calibration.py)：读 `data/traces/*.json` 的 `analysis_cards` 与 `data/season/*/season.json` 的最终比分，按「让分 / 总分 × 高 / 中 / 低」算样本、胜负走、命中率与平均误差；同场只取最近一次轨迹（按真实时间比较，缺时间才退回文件修改时间）；样本 <10、高把握不足 3 条、或高档位命中率不高于低档位时给 warnings。新增 `GET /api/v1/predictions/calibration`（`Cache-Control: no-store`，失败 503）与统计页组件 [ConfidenceCalibration.vue](frontend/src/components/stats/ConfidenceCalibration.vue)（加载/错误/无样本三态，两张表 + 提示列表）。经验库侧补一条召回断言：候选召回不到、`confirm` 后 `status=active`/`kind=explicit` 才召回得到。新增 `test_calibration.py` 21 项。离线测试 492 项通过（12 跳过） |
| 2026-12-02 | 受限联网 P2（`web_fact` + 来源分级） | 新增 `integrations/websearch.py`：调 Tavily 或 Brave 检索四类时效事实（伤病、首发轮换、交易签约、赛程变动），按域名分 A（官方）/B（署名媒体）/C（其它），赔率预测类与社交、论坛、视频来源直接丢弃；第一段用 `include_domains` 限定官方与署名媒体、不够两条才补全网检索（Brave 只查一段）；未配置 Key 时失败闭合、不发请求。`tools.py` 增加第 9 个工具 `web_fact`，`agent.py` 单独记联网次数（`chat_agent_max_web_calls` 默认 3，超出回「联网次数已用完」）。配置新增四个字段，提示词新增附加块 `chat_agent_v2`（806 字，替换 v1，写清四类范围、引用格式与「联网不进数值链路」）。`tests/test_chat_web.py` 12 项覆盖分级、请求形状、禁止来源、失败闭合、预算与闭合标签转义。未配置检索 Key，真实联网未核对。 |
| 2026-12-02 | 聊天打字机效果 | 真实试跑里上游常把整段回答放进一个 SSE `delta`，前端直接拼接等于一次性蹦出全文。新增 `frontend/src/composables/useTypewriter.ts`（`push`/`flush`/`reset`，整批约 1.2 秒线性摊开、每帧至少 2 字、`prefers-reduced-motion` 时直接显示），`ChatView.vue` 的 `partial` 改由它提供：`onText` 走 `push`、`streamChat` 返回后 `flush`、开始与 `finally` 走 `reset`。前端类型检查与构建通过（301 modules），网络层未改。 |
| 2026-12-02 | Agent 预算：工具额度 6 → 10、轮次 3 → 4 | 真实模型试跑发现 6 次额度在 8 个只读工具上不够：第一轮在取到 `team_efficiency` 之前就打「已达上限」，只能引用分析卡推算值。额度改 10（8 个各取一次 + 2 次看结果补取）；再跑一次发现真正的瓶颈是轮次——只给两次决策轮时额度还剩 4 次就被截断，且日志把「轮次用完」也写成「已达上限」，故 `chat_agent_max_rounds` 3 → 4（3 次决策），并把 `plan()` 的日志区分为「轮次用完 / 工具额度用完」。`test_chat_agent.py` 新增 5 项（默认额度够工具数、默认额度一轮取全 8 个、默认轮次留 3 次决策、两种停表原因各一项）。带联网工具（第 9 个 `web_fact`）的真实试跑又把 3 次决策轮用满，轮次 4 → 5（4 次决策），默认轮次用例的断言同步提到 4。离线测试 470 项通过 |
| 2026-12-02 | Agent 工具规则迁入提示词版本锁 | 更新 chat 子块、本块与交接索引。新增可选附加块机制（`prompt/__init__.py` 的 `ADDONS`、`addon`、`agent_prompt`、`_check_addons`，锁文件 `addons`，CLI `--addon`），把 `agent.py` 里的 `AGENT_PROMPT` 常量改为 `modules/agent/chat_agent_v1.md`（219 字，`{max_calls}` 由后端按 `chat_agent_max_tool_calls` 替换）；附加块不并入 `static_sha256`；缺登记、块名不符或文件损坏由 `check` 与离线测试报出，Agent 路径在响应头前按 503 失败（不退回内置文本）；内容与哈希不一致只记 warning，存档 `summary.agent_prompt` 记本轮版本、`summary.agent_prompt_locked` 记是否已记录；锁文件丢失重建时 `_discover_addons` 在该块只有一个版本时自动采用，多个版本要求 `--addon` 显式指定。离线测试 451 项通过（12 跳过），`prompt check` 通过，未调用真实模型 |
| 2026-12-03 | 试点台账网页闭环 | 更新 spread-pilot、frontend 子块、本块、`docs/api/README.md` 与交接索引。新增 `spread_pilot/web.py`（最新快照选取、候选阶段 `waiting/ready/blocked/closed/frozen`、原因码中文、写入编排、`diagnostics` 清单外计数）与四个接口（`GET /spread-pilot/candidates`、`POST /spread-pilot/plan`、`POST /games/{id}/freeze`、`POST /games/{id}/settle`）；从 `prediction.py` 抽出 `prospective_issues` 让网页与 CLI 共用冻结判据，CLI 报错文本与顺序不变。记录页可锁定与结算，统计页改为默认真实台账（`?demo=1` 才是演示）。`test_predictions_web.py` 31 项、试点 31 项、离线 543 项通过，生产构建与两项前端检查通过；真实进程冒烟验证候选/422 中文/空台账。独立复核提出的「没清单也能锁、把已有锁定误报成已有清单、英文 422 漏出、快照对不上被折叠成 event_unavailable、已锁定仍显示可锁定、清单外计数恒 0」已修并补测试。**未做浏览器内视觉核对**（无 Playwright），未安装新依赖，未调用付费模型 |
| 2026-12-02 | 聊天会话层 P1b | 新增 `services/chat/session.py`（`Pin`/`Sessions`/`pin_from`/`block`，TTL 30 分钟、最多 32 个会话、超限淘汰最久未用）、`ChatRequest.session_id`（8–64 位 `[A-Za-z0-9._:-]`）、`service.py` 的 `_pin_for`/`_keep`（命中不读数据源、换选场即作废）；前端 `api/chat.ts` 与 `views/ChatView.vue` 按对话生成并传递 `session_id`，新对话与示例转真实时换新。独立复核后修正：只钉已选场会话、轮次只按已交付回答推进（`hit` 不推进、`answer` 才推进）、流式登记移进锁内、来源时间戳与统计随快照复用、`events` 恢复整表场数并另记 `events_selected`、`get()` 增加创建时间上限。离线测试 439 项通过（12 跳过），前端类型检查通过。第二批复核后：取消选场那一轮作废旧会话（重新选回同一场不复活旧快照）、首轮 `session.round` 写 1、`analysis.reused` 标记追问轮统计重放、TTL 用例改成真能失败的写法 |
| 2026-12-02 | 聊天 Agent 模式 P1a | 更新 chat 子块、本块、交接索引与 `.env.example`。新增 `services/chat/tools.py`（8 个只读工具，读本轮快照、按球队取其一侧、结果 6000 字符截断、回测只允许 `data/` 内路径）与 `services/chat/agent.py`（决策轮 + 回答轮，工具调用上限 6、模型轮次上限 3、结果拼 `<tool_results>`）；`llm.py` 增加非流式 `request_json` 与三协议函数调用解析；`service.py` 两条入口按 `DOGHUNT_CHAT_AGENT_MODE`（默认关）分支。离线测试 416 项通过（12 跳过），未调用真实模型 |
| 2026-12-01 | Agent 化改造方案与离线回测 | 更新 spread-pilot 子块、本块与 `docs/README.md`；新增《Agent 化改造方案》，定下「模型主导判断、代码主导事实、知识库主导标准」三条边界与 P1–P4 门槛。新增 `spread_pilot/backtest.py` 与 `pilot backtest`／`make backtest`，输出模型与朴素基线误差、盘口对照和分歧命中率；`TestBacktest` 7 项覆盖跳过原因、盘口匹配、门槛样本数和命令行 JSON。实测 225 场模型 MAE 11.77（基线 12.55），28 场盘口对照市场 11.96、模型 15.91、2 分分歧命中 5/21。清理 2 份过期方案与 14 份「已被取代」交接，修正指向已删除文档的链接。让分试点 31 项离线测试通过，未调用模型 |
| 2026-12-01 | 让分试点与聊天精简 | 更新 spread-pilot、frontend、backend、chat 子块。网页和 CLI 统一正式样本口径，网页接只读台账。静态提示词及模型输入精简，保留完整网页分析卡。 |
| 2026-12-01 | 聊天模型管理 | 更新 frontend、backend、chat 子块。设置页可新增、编辑、切换、删除和恢复后台默认。后端增加三种协议，构建、隔离浏览器验证和离线测试通过，未使用真实供应商密钥验收新增配置。 |
| 2026-11-17 | 数据库接入 P3 记忆表、P4 Milvus 接入 | storage、backend 子块和本块：新增五张记忆表与迁移 `0002`、仓储、`GET /api/v1/memory`（含 `/children/{id}`）、固定父块种子 `make memory-seed`；`pymilvus` 2.5.18、`vectorstore.py` 封装与假实现、`make memory-init`、启动 Milvus 检查，`/health/storage` 报 Milvus 真实状态；302 项离线、6 项 Postgres 与 4 项 Milvus 集成测试通过；P3、P4 独立复核问题已修；已提交 `8bc09cf` 并推送 `origin/dev` |
| 2026-11-16 | 数据库接入 P2 关系库与迁移 | storage、backend 子块和本块：新增 `db/`（懒加载 engine、`session_scope`、`UTCDateTime`）、`/health/storage`、Alembic 空基线与 `make db-migrate`，测试隔离扩展；208 项离线测试、4 项真实 Postgres 集成测试通过 |
| 2026-11-16 | 数据库接入 P1 本地基础设施 | 新建 storage 子块，backend 子块改链接、Makefile、`.env.example` 与缺口几行，本块加一行模块与缺口；开发编排、检查脚本、`make storage-*` 本机实测通过，177 项离线测试通过；后端代码未改 |
| 2026-11-15 | 推送前审查修正 | 只更新 chat、logs 子块和本块：网页在发送中断开时由 `ClosingStreamingResponse` 在请求内关闭事件流和模型流，存档不再丢失、模型锁立即释放；调用编号改用 fullmatch；进行中的聊天按步骤归为 chat；详情找到编号后不再读满 14 天；`backend_log.txt` 加进 `.gitignore`。175 项离线测试通过 |
| 2026-11-15 | 聊天分析卡与代码地图拆分 | 阶段 3 新增 `match_analysis` 分析卡、SSE `analysis` 事件、存档 `analysis_cards`、前端 `AnalysisCards.vue`，提示词 odds_v8/method_v8/output_v6；阶段 4.4 拆出 chat、data-sources、blocks、logs、frontend-game 五个子块，本块核对范围只留最近一次；`docs/` 根目录分类后更新了本块的文档链接 |
| 2026-11-15 | 调用日志与查看页 | 更新后端、前端子块及本块；新增 `applog`、`TraceMiddleware`、日志读取接口与 `/logs` 页面，聊天、模型、盘口与后台取数加日志点，报错提示附编号链接；126 项离线测试、前端构建与浏览器核对通过；真实聊天一次核对时间线与存档；未更新盘口 |
| 2026-11-14 | 取消选场后聚焦修复与整表资料 | 只更新后端子块及本块；未选场时不再把之前消息里的选场标签当作提到球队，问全部、其他或哪几场比赛时给整张盘口表；整表也附带开赛最早至多 15 场的伤病、战绩、实力分等资料，提示词 chat_odds_v7；108 项离线测试通过，未调用模型 |
| 2026-11-14 | 伤病来源换成 DunkAPI | 更新后端子块、盘口工具子块一行及本块；伤病改取 DunkAPI（2 credits，4 小时内不重复），没有报告时间，改由服务端比对快照给出 `new_since_last_game`；提示词升到 sources_v5/odds_v6/method_v7/output_v5；106 项离线测试通过，真实取数一次；`espn.py` 已删除 |
| 2026-11-14 | 整季实力分与 DunkAPI 球队效率 | 更新后端子块、盘口工具子块一行及本块；BALLDONTLIE 比分扩到整季并推算 SRS 式实力分，新接 DunkAPI 免费档球队效率（pace、攻防效率、四要素），聊天新增 `season_strength`、`team_efficiency`，提示词升到 sources_v4/odds_v5/method_v6；105 项离线测试通过，两个数据源真实取数并互相核对一致；伤病仍用 ESPN，未调用模型 |
| 2026-11-14 | 聊天流意外断开修复 | 只更新后端子块及本块；`NO_PROXY` 含 `::1/128` 时 httpx 抛 `InvalidURL`，原来漏捕获，`/chat/stream` 发完响应头就断开，网页一直等到超时；现在返回 503 提示检查代理变量，其他意外异常也转成 error 事件。93 项离线测试通过；环境本身未修，需在干净终端重启后端；本机 `.env` 改为 `medium`、240 秒 |
| 2026-11-14 | 沙盘篮球比赛第三轮：防守与完美出手 | 只更新前端子块及本块；球员相撞按分量让位、冲筐路线被身体挡住就扣不了、协防补位、掏球看球护得好不好；完美出手必进，窗口随距离、起跳时的防守和跑动收窄，超远没有；出手条画出实际窗口。构建通过（275 modules），离线模拟与完美出手穷举通过，无头浏览器进入真实比赛核对；没有真人试玩，后端与盘口模块未动 |
| 2026-11-14 | 统计页累计盈亏图重做 | 只更新前端子块及本块；三条叠在一起的线改为整体一张图加分玩法的小图，按结算日累计，盈亏区分色，期末、最高、最低、最大回撤直接标出，悬停或方向键逐天查看；构建通过（272 modules），读数与页面指标核对一致；数据为演示记录 |
| 2026-11-14 | 前端界面样式统一 | 只更新前端子块及本块；全站色板、字体与共用零件重做，内页、启动页界面层与动态背景的样式跟着换，逻辑与数据未动；构建通过（268 modules），无头浏览器加模拟接口逐页截图核对；未连真实后端，未重测 3D 与比赛 |
| 2026-11-14 | PR #6 审核补充 | 核对后端增量，修正固定伤病样例依赖真实时钟的问题；90 项离线测试、提示词校验和 2027 年时钟模拟通过；BALLDONTLIE 只读实测返回 226 场、174 场最终比分，未保存正式数据；新提示词真实模型效果仍未验证，详见后端子块与审核交接 |
| 2026-11-14 | 近期战绩与 ESPN 伤病 | 更新后端子块、盘口工具子块一行及本块；赛程扩到近 30 天并保留比分，新增 `team_form`、ESPN `injuries`，赛程与伤病改为后台取数；提示词 sources_v3/odds_v4/method_v5/output_v4，新增 D-001 与 E-010、E-011；90 项离线测试通过；未调用真实模型 |
| 2026-11-13 | 聊天预测模板 output_v3 | 更新后端子块及本块；单场分析写出因素表、预计推导与把握原因，分档明确休息差为“中”；新增回归用例 E-009；80 项离线测试通过；E-001、E-009 真实试跑通过 |
| 2026-11-13 | 免费赛程与休息天数 | 更新后端子块及本块；BALLDONTLIE 赛程随盘口更新保存，聊天附带 `schedule_rest`，提示词 sources_v2/odds_v3/method_v4；80 项离线测试通过；真实赛程接口实测 13 场全部对上；未调用真实模型 |
| 2026-11-13 | 聊天用户发言复制按钮 | 只更新前端子块的聊天行为与验证记录；类型检查与模拟接口浏览器点击复制通过，未调用真实模型 |
| 2026-11-13 | 聊天提速与必给倾向 | 更新后端、前端子块及本块；思考强度默认 `high`、流式显示、按球队聚焦、市场信号、提示词 odds_v2/method_v3/output_v2；75 项离线测试与模拟后端浏览器验证通过；未调用真实模型 |
| 2026-11-13 | 后端模型思考强度 | 更新后端子块及本块；（已被“聊天提速与必给倾向”改为默认 `high`）新增后端配置，默认显式发送 `xhigh`，本机配置已设为极高；21 项聊天离线测试通过，健康检查正常；未真实调用中转 |
| 2026-11-13 | 聊天分析方法 v2 与固定回归快照 | 只更新后端子块和本块；新增 `chat_method_v2`、`eval_snapshots/S-001.json`（合成数据）与快照检查测试；Windows 本机 50 项离线测试通过（`RouteTests` 未跑），未调用模型 |
| 2026-11-13 | 功能块分数口径与 strength_v2 | 只更新后端子块和本块；glossary 定义基准/修正分数与把握刻度，L1 按字段名推出玩法，L4 通用符号检查与季初警告，新增 strength_v2；功能块 41 项、盘口 6 项离线通过，未调用模型 |
| 2026-11-13 | 聊天预测提示词与维护 Skill | 只更新后端子块和本块；提示词迁到 `prompts/chat/` 并加锁文件、改版记录与 `$chat-prompt-maintenance`；离线测试 57 项通过，未调用模型 |
| 2026-11-13 | 功能块提示词与校验框架 | 只更新后端子块和本块；新增 jsonschema 依赖、`prompts/` 目录与 `services/analysis/`；离线测试 50 项通过，未调用模型 |
| 2026-11-13 | 聊天输入区 Enter 发送并清空 | 只更新前端子块的聊天行为与验证记录；类型检查和模拟接口浏览器测试通过，未调用真实模型 |
| 2026-11-13 | 三页深色方案与演示交互接入 | 更新前端子块、父块和状态说明；记录/统计共享数据，设置本机偏好生效；构建与三页浏览器验证通过，正式后台未接入 |
| 2026-11-12 | 在最新 `threehoon/dev` 上提交并整理文档 | 记录、统计、设置三页采用远端实现，其余前端改动保留；本块与前端子块按提交后状态改写；构建通过（255 modules） |
| 2026-11-12 | 前端内页整体重做（第二个提交） | 只更新前端子块；构建通过，六个页面和 404 在无头浏览器里用模拟接口逐页核对了桌面与手机宽度、筛选、导出、偏好、记忆操作、键盘与减少动态效果；本机后端未运行，没有连接真实后端、盘口或模型，后端与盘口模块未动 |
| 2026-11-12 | 复盘档案 UI（远端 `dev`） | 更新前端子块与父块，保留同期设置/统计说明；81 modules 构建、归档/补充/清单及桌面/窄屏验证通过；本页内存预览 |
| 2026-11-12 | 设置按钮框架（远端 `dev`） | 更新前端子块及父块；74 modules 构建、五类交互与桌面/窄屏检查通过；配置只作本页预览 |
| 2026-11-12 | A 浅色效果统计 UI（远端 `dev`） | 增量更新前端子块及父块，保留同期记录页说明；73 modules 构建、离线聚合核对与桌面/手机交互检查通过，仅演示 |
| 2026-11-12 | 个人选场复盘 UI（远端 `dev`） | 更新前端子块及父块；类型检查、68 modules 构建、浏览器筛选及空白状态通过；真实数据与存储后续接入 |
| 2026-11-11 | 沙盘篮球比赛第二轮：衔接、难度、球员模型与动作、球馆（第一个提交） | 只更新前端子块；构建通过，电脑对电脑模拟 60 场、逐帧检查各动作、无头浏览器内的进入、暂停、退出、再进入、特写与减少动态效果均已核对；第二轮没有真人试玩，听感、手柄和手机未验证，后端与盘口模块未动 |
| 2026-11-11 | 新增沙盘篮球比赛（第一个提交） | 只更新前端子块；构建通过，电脑对电脑模拟 8 场与无头浏览器内的进入、操作、特写、暂停、退出均已核对；没有真人试玩，听感、手柄和手机未验证，后端与盘口模块未动 |
| 2026-11-11 | 3D 启动页重做为写实风格并加入互动（第一个提交） | 只更新前端子块；构建通过，无头浏览器核对进入流程、菜单直达、点选设备、键盘、降级、竖屏、减少动态效果、闪电与音频；未做手机实机、其他浏览器与低性能设备验证，后端与盘口模块未动 |
| 2026-11-11 | 3D 启动页本地首轮原型（卡通渲染，已被上一行替换） | 当时只更新前端子块；该版本代码已不存在 |
| 2026-11-11 | 独立比赛页与 AI 盘口联动 | 同步三个子块；构建、19 项离线检查与两次真实模型读取通过，未新增盘口取数 |
| 2026-11-11 | 首页比赛与盘口增量更新 | 同步前端、后端与盘口子块；真实更新 14 场、6 项离线测试与浏览器布局通过 |
| 2026-11-11 | 中转模型聊天增量更新 | 接通当前中转配置，更新前后端子块；真实请求、浏览器发送与离线异常检查通过 |
| 2026-11-11 | 首次核对三个模块 | 建立父子块，区分页面骨架、独立取数与尚未实现的业务；未重新调用外部服务 |

## 项目独立模型配置（2026-11-11）

用户要求独立模型凭证并明确同意清空旧值。已清空从 Codex 复制来的 Key 和额外认证，仅保留用户本轮提供的地址 `https://relay.example` 与模型名 `gpt-6.1-sol`。用户随后填写项目 Key，已通过运行中的网站后端真实验证 HTTP 200，回答“项目模型连接成功。”；输入 14358 / 输出 9 tokens。运行时不读取 Codex 或其他应用配置。业务代码未改，配置重载后生效；详情见[专用 Key 验证](docs/handoff/2026-11-11-项目专用模型Key验证.md)。
