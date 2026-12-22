# 篮球数据分析师｜模块子块

[返回父块](../../CODEBASE.md) · 同级：[后端服务](backend.md) · [前端网站](frontend.md) · [聊天与提示词](chat.md)

## 固定控制批次 r4（2026-12-21 增量，dev a7cbe93 加工作区）

固定控制登记切到 [r4 批次](../../data/strategy_lab/v2-control-20261221-r4.json)（批次编号 `a019c097…`，23 场，旧 r3/r2 文件保留）。原因是引擎指纹覆盖 `match_analysis/*.py`，决策门槛改动后按原流程新建基准；r4 输入自带 `rotation` 分钟快照，回放不依赖当前球员历史库；`control.py` 的核验逻辑、只读边界与入口未改。r4 重放：让分 23 场全观望；总分 22 场观望、1 场保留方向（事件 `968478b4…`，命中）。前端报告标签同步为 r4。

2026-12-21 后端离线全量 `Ran 1233 tests` / `OK (skipped=57)`；未跑真实 PostgreSQL、未部署 Docker、未调用模型、未重测浏览器。

## 单场综合预测（2026-12-20，dev a7cbe93 加工作区）

[归档复核](../../backend/app/services/analyst/archive.py) 核对模型估分与归档记录。[AnalystReportView.marketSummary](../../frontend/src/components/stats/analyst/AnalystReportView.vue) 合并重复报价时效说明，优先呈现能改变方向的比分或节奏。一个来源缺分、另一来源有分时，不再把整项写成无估分。原始核查、分来源解释保留在可展开明细。核验固定 r3 和原始报告，未重算历史战绩。

本机已部署。[测试与交接](../handoff/2026-12-20-单场综合预测与盘口判断.md)

## 个人版验收修复（2026-12-20 增量，dev a7cbe93 加工作区）

[分析师重放](../../backend/app/services/analyst/archive.py) 按原归档支持 explicit-lines-v3、v4、v5。赛后技术统计见[数据来源](data-sources.md)。仍未引入经核实的赛前首发与球员影响来源，不能据赛后分钟推断赛前状态。 [验证与限制](../handoff/2026-12-20-个人版验收修复.md)

## 固定控制批次 r3（2026-12-19 增量，`dc63753` 加工作区）

固定控制登记切到 [r3 批次](../../data/strategy_lab/v2-control-20261219-r3.json)（批次编号 `f61c4f66…`，23 场），原 [r2 批次](../../data/strategy_lab/v2-control-20261213-r2.json) 文件保留，不覆盖。控制入口、摘要校验和重放仍按 AGENTS 规定的只读边界执行，不新增采集、模型调用、数据库写入或前端入口。r3 是本机工作区改动，尚未部署 Docker。

2026-12-19 15:30 前后复测：后端离线全量 `Ran 1057 tests` / `OK (skipped=56)`；真实 PostgreSQL `test_wagers_postgres.py` 44 项 `OK`；`vue-tsc --noEmit`、Vite 生产构建（461 modules）、组件导入检查和焦点样式检查通过。本机 544px 浏览器从 `/welcome` 进入效果统计「系统进化」，展开「分析师报告 · 本机资料与固定批次 r3」，显示固定 23 场、批次摘要与已核终场列表，console 0 error、无横向溢出；本轮未重测 1440/390 宽度及其它入口，未调用真实模型或开启自动调度。详见[交接](../handoff/2026-12-19-分析师r3控制批次更新.md)。

## 逐场证据和战绩识别（2026-12-17 增量，`dc63753` 加工作区）

[分析师历史复核](../../backend/app/services/analyst/archive.py) 读取模型轨 `decision_version`，分别调用 [public_decisions](../../backend/app/services/forecast/conversation.py) 的 v3 或 v4。v4 只放过无方向的章节标题，v3 维持原判。没有重建历史策略对照或更改冻结批次。专项解析回放有效，分析师整套验收仍受旧版研究对照校验影响。

已实现，部署本机 Docker。2026-12-17 后端专项 `unittest` 323 项通过。完整命令、全量测试的 7 项遗留失败及实测边界见[核对记录](../handoff/2026-12-17-官方伤病与出场核对实测.md)。

## 负责什么

2026-12-15，基于 `dev dc63753` 加工作区修复，报告格式 `analyst-v2`。按[开发主文档第 9.2 节](../plans/2026-12-14-篮球数据分析师策略框架与开发文档.md)从冻结研究批次、聊天和日常预测归档读取赛前判断，另列赛后核对。报告版本独立于正式算法版本。没有新增采集、模型调用、评分写入或数据库迁移。

## 入口与关键符号

### 后端接口

[路由](../../backend/app/api/routes/analyst.py)在 [main.py](../../backend/app/main.py) 注册。以下均为 `GET /api/statistics/analyst` 下的相对地址。`market` 只接受 `spread` 和 `total`。首版 `/api/analyst/reports` 的五个路径作为别名保留，详见[接口清单](../api/README.md)。

| 路径 | 查询参数 | 服务入口 |
| --- | --- | --- |
| `/inventory` | 无 | `evidence.inventory()` |
| `/control` | 无 | `control.list_events()` |
| `/control/{event_id}` | 可选 `market` | `control.report_for_event()` |
| `/predictions/{prediction_id}` | 可选 `market` | `archive.report_for_prediction()` |
| `/events/{event_id}` | 可选 `market`、聊天轮次 `request_id` | `archive.report_for_event()` |

[本机边界](../../backend/app/api/wager_boundary.py)和 `WagerRoute` 限制来源、请求体并设置 `Cache-Control: no-store`。拒绝额外和重复参数，浏览器不能传路径。未知对象 404，身份、摘要或轮次冲突 409，参数非法 422，核心登记不可核 503。资料盘点可单独报告 r4 缺失（旧 r3/r2 文件保留）。指定聊天轮次或预测不依赖研究文件。

### 服务拆分

| 文件 | 责任 |
| --- | --- |
| [evidence.py](../../backend/app/services/analyst/evidence.py) | 本机目录、固定锚点和快照格式核验。明确完成、仅知上界和未留存读取时刻分开。发布与采集完成取较晚者。12 小时伤病和 36 小时球队统计按原取数时间核对。 |
| [control.py](../../backend/app/services/analyst/control.py) | 核对 r4 指定批次、文件及 `diagnostics.inspect` 的重放结果。美东比赛日和标准主客唯一对应，核对赛程与盘口时间。仅用冻结的已完赛历史重算至多十场近况。历史 V1 只展示原始摘录。 |
| [archive.py](../../backend/app/services/analyst/archive.py) | 归档按轮次、比赛版本、事件、引擎和玩法读取。日常档另核验 `AnalysisSlot`。复用时间线只读事务设置，不读取注单。只核对同预测同终场修订的评分，复盘笔记独立验真。 |
| [calculations.py](../../backend/app/services/analyst/calculations.py) | 统一所选侧盘口符号、双边报价、900 秒边界、情景反证、市场共识拆分、方向与误差。展示过滤后重新计数并计算报告摘要。 |

### 数据契约与边界

- `identity` 保留原队名、标准队码、赛程和盘口时刻，只有原规则允许的同日同主客 0 或正 10 分钟差可以通过。`evidence` 按原分析时点说明来源可用性。普通聊天没有该时刻时只按原锁定核对报价，不倒推来源准时。
- `comparisons` 分引擎列出原分差、总分、市场隐含值、两队近似拆分和最大差异。`markets[].tracks` 保留程序与公开回答的原状态、原线、置信依据及预测编号。反证保留情景的原数组位置，观望不补方向。
- `postgame` 在开赛前无比分和终场版本字段。终场只看最新有效修订，撤回时不恢复旧版。赛后按预测减实际计算偏差，另给绝对误差。反推得分不纳入正式球队得分成绩，未知加时不做节奏和效率归因。
- `readiness` 中五个来源行按场报告资料可用和终场可核数量，两个报价行按玩法另计时效及可结算方向。目录份数仅描述本机存量。命中分母仅为赢加输。
- 旧卡、过期资料、缺失值和冲突保持可识别。聊天原文、提示词、现金、个人注单均不作为报告内容。摘要对报告内容、算法版本、身份及来源做规范化校验，不是对外签名。

### 前端入口

[请求模块](../../frontend/src/api/analyst.ts)核对响应结构和编号。[折叠入口](../../frontend/src/components/stats/analyst/AnalystDisclosure.vue)供聊天卡、复盘事件、研究清单共用。关闭、切换和卸载时取消旧请求。[批次面板](../../frontend/src/components/stats/analyst/AnalystReportPanel.vue)挂在策略实验室研究区。[报告视图](../../frontend/src/components/stats/analyst/AnalystReportView.vue)独立显示赛前、历史摘录和终场，窄屏表格改为带字段名的逐项显示。

## 验证与限制

2026-12-15 本机 Docker 已部署。日常库记录 187 场终场、0 条预测，聊天存档只有 V1。研究区用原始 r2 验证。聊天编号与预测编号关联另用隔离 PostgreSQL 重放 22 场，88 个编号均与各自聊天报告摘要相同。浏览器仅模拟了对话流与模型配置，报告来自实际服务。无真实 V2 日常聊天正样本，未测真机触屏。详见[部署复验](../handoff/2026-12-15-分析师本机部署与PostgreSQL复验.md)。

2026-12-15，分析师专项 18 项通过，后端离线共 927 项，其中 53 项跳过。前端类型、构建、组件和焦点检查通过。Chrome 在 390、1440 宽度使用真实本机 r2 和隔离样例，验证三个入口、筛选返回、取消、错误和旧卡。聊天卡使用隔离挂载，未启动模型。详情见[差异复核与修复](../handoff/2026-12-15-分析师报告差异复核与修复.md)。
