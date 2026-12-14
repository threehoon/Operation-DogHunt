---
artifact: qa
status: draft
owner: reviewer
updated: 2026-12-14T01:52:51.634Z
---

# 2026-12-14｜独立复核：个人战绩 1A 与策略实验室

## 结论

`dev` 6ebf937 加本轮工作区增量。只核对指定模块，未把并存的历史未提交文件归给本轮。个人战绩常规路径、现金分母和隔离迁移通过；1A-10 日期边界修复后，独立复核建议通过，不代表工作台全绿或上线批准。策略实验室离线核验通过，不代替真实日和前瞻验收，继续保留 V2。

## 测试范围与环境

按两份计划第 4、7 节及设计交接核对手动注单、核对、汇总与分页、回撤与连胜负、单日实验审计、共同样本与冻结、假设审核。工作台 `coding_check` 因无关参数报 `Element observations require locate.`，没有可交付的原生检查 ID；以下为 reviewer 独立运行白名单等效命令。未运行 changed、未接日常库、未刷新来源或调用外部模型、未改运行采样；未新建浏览器或重复提交界面表单。

## 验证结果

| 检查 | 结果及证据 |
| --- | --- |
| 后端离线 | `uv --no-cache run --offline --locked --no-sync python -B -m unittest discover -s tests -q`：749 项，30 跳过，无失败。 |
| 隔离库 | `python3 scripts/test_memory_postgres.py --wagers`：18/18，临时 PostgreSQL 已停止。0004↔0005 旧值与原请求摘要、并发与整批回滚、同键重放、重启、撤销及 409、101 笔跨日分页、美东夏令时与恢复。宿主缺 pgvector，仅临时库按脚本从 0002 标记 0003，不含向量迁移。 |
| 样本对账 | 已核对投入 260 元、净额 0、ROI 0%、命中 1/2；加缺风险额赢单 +30 元后净额 30 元、ROI 仍为 0%，排除项可追。使用当前版本而非按页聚合。 |
| 实验室 | `test_lab*.py` 130/130、`test_spread_pilot.py` 32/32。只读重算冻结批次 `479849cd0fc0accdebbf02d47212f0cc0b465af7f407c7553c1cda7fc2da0faa`：总分及让分各 21 个共同样本；A/V2/市场 MAE 分别 16.78/16.70/17.48 与 12.54/11.27/10.95，均 `insufficient_evidence`。 |
| 前端与文档 | `npm run type-check`、`check:components`、`check:focus`（70 文件）通过。`storage-docs-links` 525 个链接，14 个文件通过。未由 reviewer 重建生产产物。 |

## 浏览器与视觉验收

`frontend/doghunt/effect` sourceFingerprint `924f6c6c546dac5546a3a66505856e8f4cbc418da3464d608597a578291f6ddc`。lead 交付三尺寸 Chrome 主流程与局部故障恢复结果；reviewer 只查看既有截图。第一轮 `2c149c95-118a-4395-8ac1-a01210bf9d89/tablet-dark.png`（768）可见正式页顶栏误报演示；`StatusStrip` 已改为同时校验显式演示参数。第二轮 `c663095f-8d35-45cc-bc27-91b0a9ddae3f/desktop-dark.png`（1440）与 `mobile-dark.png`（375）未再看到误报：个人实际净额 +30 元、无 ROI 分母、已知待结算 200 元。桌面双栏、窄屏折行，首屏无明显页面横向裁切。隔离预览顶栏未连接不代表生产状态。桌面还有一处 label-content-name-mismatch 待 lead 归因；截图不能替代交互、读屏或对比度验收。

## 问题与风险

1. `backend/app/api/wager_inputs.py:24` 接受 `actual_settled_at=9999-12-31T20:00:00Z`，实测 `backend/app/services/personal_statistics.py:40` 的 `Entry.day` 转北京日期触发 `OverflowError: date value out of range`。该笔若写入，任一默认概览读取都可能失败。需在输入时验证账本时区可表示。
2. `backend/app/api/statistics_types.py:24` 接受 `from=to=0001-01-01`，实测 `personal_statistics.trend([], scope)` 第 173 行将北京零时转换为 UTC 时同样下溢。需返回参数错误或安全计算。上述两项已通知 lead，不改源码。

## 修复复验（09:53）

以上两项日期问题已由 lead 修复；reviewer 使用相同参数复测，`ReconciliationItem` 和 `Period` 均在入口拒绝；`test_statistics_api.py` 2/2，隔离 PostgreSQL `--wagers` 更新后 19/19，服务已停止。未再重跑全套，前述 749 为修复前结果。桌面品牌链接 `StationRail.vue:14-18` 已改为可见文字与读屏补充「首页」，静态复核通过；按轮次限制未再截屏，自动无障碍记录保留上次告警，不宣称清零。

## 回退与未验证项

停止新写入，核实未知回执，优先回退应用并保留账本。0005 降级丢失新增历史，仅允许备份验证后在隔离库演练。未验证日常库、真实整日与长期样本、真实三档或正式发布。本记录不代表用户批准。

## 2026-12-14 10:24｜task-19 预测档案及可选账本独立复核

1B-08、2-01/02 建议通过离线开发门槛，可继续 1C。未启用日常采集、未接日常库、未提交界面表单或另行截图。

- 缺陷与复验：`forecast/conversation.py` 原先把「让分：推荐客队 +3.5」后接「撤销上面的推荐，最终观望。」或「最终结论：撤销让分推荐，这场观望。」记为推荐。lead 改为完整结构化判断块校验后，reviewer 用 `test_forecast_chat.snapshot()` 复验两例与同市场重复冲突例均不再提取，`test_forecast*.py` 从 18/18 增至 19/19。混合说明文字保留原答但不作模型判断，真实模型可识别率未测。
- reviewer 在改前和改后各执行 `python3 scripts/test_memory_postgres.py --wagers`，临时 PG 均为 24/24，均停库；缺 pgvector，沿用 0002 标记 0003，仅验证其后至 0007 的业务链。相同请求并发写入一致、拒绝改写、关闭连接池后重新读取不依赖轮换日志；另有注单新进程重读用例。流式模拟模型回答→四条分轨记录→标记不建单→成交显式关联→本机模拟终场 106:104，客队 +3.5 胜、理论净额 100，注单仍待定；比分修订保留历史，核对现金不改。
- 冻结批次复算 `479849cd0fc0accdebbf02d47212f0cc0b465af7f407c7553c1cda7fc2da0faa`、`batch.digest(rows)` 为 `cf9d2bc81d5f2a2f7d8db4ea8b72198fac6f41c5bdadef73133cf0edd02ede3a`，均与改前一致。未触碰原实验进程。
- `test_bankroll.py` 4/4。默认关闭、按北京成交日和玩法分组、缺成交时刻单列；PG 复算初始 1000 + 25 − 10 + 100 = 1115，待结算 150，可用 965，开关不改统计，缺风险不报可用额。同键重试不重记，不同请求同版本并发一方 409。
- reviewer 静态核对 `PredictionLink`→`RecordsView`→`WagerDrawer` 与 `BankrollPanel`；`npm run type-check`、`check:components`、`check:focus`（73 文件）通过。lead 提供 768 宽预填零写、确认一次 201、回查与缺时间提示；375 宽键盘开启和转入 42.25 各一次 200。未独立重跑浏览器。回退先关归档和账本入口并保留历史，不降级日常库。

## 2026-12-14｜task-45 最终复核（第一轮）

独立 reviewer 在 0011 所在工作区执行白名单验证，未连接日常库、联网调用模型、变更实采进程或创建浏览器会话。保留原 1A、1B 结果；本轮初检记录不是修复后的最终回执。

- `uv --no-cache run --offline --locked --no-sync python -B -m unittest discover -s tests -q`：876 项，跳过 48，无失败。`python3 scripts/test_memory_postgres.py --wagers`：临时 PostgreSQL 36/36，停止成功；约束同上，不含 pgvector 本身。`npm run type-check`、`check:components`、`check:focus`（89 文件）通过。
- 复算 11 场的 33 个日常时点和 44 个实验时点，60/15 分钟可用同源合成输入但不共享锁；原 r2 批次及逐行摘要未变，两个玩法诊断共同样本各 21，结论仍保留 V2。空环境配置实测 `forecast_archive=False`、四个研究路径均为 `None`。读取不会启动三档采样器。任务和供应商授权、额度预留、重启去重、程序/模型独立判断及失败恢复由隔离测试覆盖。
- 代码核查：六个正式页签和显式演示分支、AI 分组与分母下钻、人机规则、时间线、复盘、研究报告和独立版本演练均有路由及调用方。经验入口只允许提议，复验、批准和撤回使用同一实验室审核簿，显式发布名单按每次查询重验。版本演练要求人工确认、五字段版本组合和证据摘要，批准消费后不得重用，回滚只恢复前一组合。未执行正式审批或发布。
- 视觉证据只复用 [既有记录](../.design/doghunt/REVIEW.md#L12-L25) 和此前已审看的三张图。后续 Chrome 交互证据由 lead 提供；未复跑完整 axe、悬停对比、真机及读屏。没有将演练标为真实授权或全量上线。

### 第一轮发现并交给 lead

1. 赛程时点 0、2 分钟两次重申同一比赛，后收到第 1 分钟的旧改期会错误产生修订 2 并停用更晚的有效档位。初版水位修复还将 `Q4` 或 `Final` 当作撤回，使正常终场切到空开赛时间修订。均通过临时 SQLite + `forecast_day` 重放。
2. 同理，比分依次 02:00 为 108:104、02:02 仍为 108:104、02:01 为 105:104，原逻辑会错误产生修订并重评 2 条。
3. 审核材料纯函数复现：2026-12-15 复验 120 条给定统一 `as_of` 的样本，其 12 个比赛日均落在 2027 年，原校验仍接受。未写真实审核簿。
4. 计划的复盘列表缺问题分类与复盘状态筛选，原查询固定返回空值。应按同比赛修订及同玩法最新记录匹配，不得跨玩法拼接条件。

### 修复后复核（0012）

- [0012](../backend/migrations/versions/0012_schedule_watermark.py) 分开持久化赛程与赛果的最新观察时间，原修订内容不被重写。用原输入重放，乱序改期拒绝，`Q4`、`Final`、`Final/OT` 保留已知时间且均拒绝更早的延期；[开赛时间明确改为待定](../backend/tests/test_forecast_slots.py#L76-L84)时产生新修订并停旧任务。终场去掉 `starts_at` 以匹配本机写入格式，旧更正为 `skipped=1, scored=0`，保留 108:104。未来审核复验被拒绝：`invalid game day or future observation`。审核、发布、演练、三档等定向离线复验 60/60。
- 复盘筛选第一版会漏掉没有预测和注单、只有人工复盘的终场，已交 backend 修正。接收 task-47/48 后独立在临时 SQLite 复算 11 组查询：无复盘、草稿、问题分类、纯人工且不虚构来源、双玩法不混淆、同玩法取最新。均通过。静态核对 [列表控件](../frontend/src/components/stats/timeline/GameTimeline.vue#L163-L196) 与 [筛选回显校验](../frontend/src/api/timeline.ts#L112-L125)：无复盘禁用分类，进入详情保留原条件；两玩法同命中不推断无复盘。重新执行前端类型、组件引用、焦点检查（89 文件）通过。
- 最终独立回归：后端离线 884 项，跳过 50 项，无失败；临时 PostgreSQL `--wagers` 38/38（含 0012 观察时间重建及跨事务赛程顺序），服务已停止。两套结果分列，不把跳过项算作通过。以上使用本会话白名单等效命令，无原生工作台新鲜度或人工批准结论。

**复核结论：** 上述阻断和筛选缺口已复验，当前离线开发范围建议通过。日常三档仍为由调用方提供数据的单次调度与受控派发入口，非已启用的定时服务。不得将其视为 1C-09 真实整日通过；P0-08 仍须待原始整日证据，V3 缺少前瞻样本，未验证实际模型格式、费用、长期运行、真实迁移或上线。
