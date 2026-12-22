# NBA 全场让分｜本地验证试点

[返回代码地图](../../CODEBASE.md) · [数据来源](data-sources.md)

## 个人版验收修复（2026-12-20 增量，dev a7cbe93 加工作区）

[独立试点记录](../../frontend/src/components/records/SpreadPilotRecords.vue) 补齐表格容器样式。Chrome 390 像素文档宽度从 492 恢复为 390，表格内部仍可滚动。锁定和结算规则不变。 [验证与限制](../handoff/2026-12-20-个人版验收修复.md)

2026-12-05 增量核对网页选源、清单预检、结算状态与统计（基准 `bebf959` 加本轮未提交改动）；此前 2026-12-01 核对离线回测。`spread-v1` 的命令行与网页写同一份账本：清单、锁定、结算两边都能做，回测只在命令行。统计页先显示正式试点台账；下一节「按把握档位的命中率」独立读取聊天归档与赛季最终比分，不改这本台账，见 [backend.md](backend.md)。

2026-12-11 增量核对网页和 CLI 的截止时间。网页把实时 UTC 时钟交给[账本](../../backend/app/services/spread_pilot/ledger.py)。清单和锁定在排他事务中取得写入资格，等待其他读写事务后重新核时。插入后、提交前再检查一次，越界即回滚。清单必须早于首场截止点，预测允许到锁定窗最后一刻。两种占锁情况均已通过 HTTP 和临时 SQLite 实测，数据库核对逾期新增为 0。

## 一场球怎么分析

1. **先算分差，不看盘口。** 用当季常规赛最终比分求两队经过对手强度修正的实力差，再加联盟平均主场分差。要求联盟至少 30 场、双方各至少 5 场。用双方近五场的实际表现相对基础实力的偏差做一次小修正：残差差值乘 0.25，最多加减 2 分。同日、快照观测日及之后的赛果一律不进估计；伤病、轮休和休息不在本版建模范围。输出基础分差、主场优势、两队实力和近五场 ID，便于解释，不承诺置信度或胜率。
2. **再比盘口。** 主队让 `-4.5` 表示盘口隐含主队净胜 `4.5` 分；模型若预计主队净胜 `6` 分，差 `1.5` 分，记为 `pass`（无方向）。差值绝对值达到 `2` 分才记 `lean`（有方向）；估计或所选平台报价缺失则记 `insufficient_data`。只用所选平台的全场让分和两侧十进制报价，不跨平台补线；两侧让分必须互为相反数，市场更新时间不晚于采集且不能早于采集 15 分钟以上。2 分门槛是预先写定的试点假设，不是盈利结论。
3. **到点锁定。** 盘口在赛前 75 至 60 分钟采集，赛前 60 至 45 分钟可用本机时间锁定。盘口和整季比分都要有截至赛前 60 分钟的采集完成时间。整季比分须按真实美东日期和主客队唯一确认目标常规赛，并提供比分方 ID。比赛日可提前用现有手动采集流程准备整季快照，确认其中有这场未开赛的比赛，再在窗口内采集盘口。整季刷新有 6 小时节流，网页更新盘口后的整季采集在后台队尾。已确认身份但缺盘口或不足以估计的比赛，锁定为 `insufficient_data`。保存平台、盘口、两侧赔率、来源文件名及 SHA-256、版本、估计和判断。同平台、版本和比赛首次锁定生效。SQLite 账本依赖本机文件权限保护。
4. **用最终比分复盘。** 赛后保存的整季文件中，按真实美东日期、主客队和锁定的比分方 ID 匹配最终比分，终场含加时。缺少对应最终比分则继续待结算。按锁定价结算，整数盘打平记走盘。已结算结果保留首次比分，延期、撤赛和比分更正暂需人工处理。

## 从项目根目录开始

用终端 `cd backend`，以下命令要求项目 Python 环境已安装。替换示例中的路径和比赛 ID；这些命令不访问供应商或模型，不启动服务。需要新快照时，另行使用项目现有的手动采集方式。

```sh
cd backend
pilot() { uv --no-cache run --offline --locked --no-sync python -m app.services.spread_pilot "$@"; }
ODDS='../data/odds/<已保存目录>/snapshot.json'
PRE='../data/season/<赛前已保存目录>/season.json'
POST='../data/season/<赛后已保存目录>/season.json'
DAY='<美东比赛日 YYYY-MM-DD>'
BOOK=fanduel
EV='<events 输出的 event_id>'

pilot plan --day "$DAY" --season "$PRE" --book "$BOOK"
pilot events --odds "$ODDS"
pilot preview --odds "$ODDS" --season "$PRE" --event "$EV" --book "$BOOK"
pilot freeze --odds "$ODDS" --season "$PRE" --event "$EV" --book "$BOOK"
pilot show --event "$EV" --book "$BOOK"
pilot settle --season "$POST" --event "$EV" --book "$BOOK"
pilot reconcile --day "$DAY" --book "$BOOK" --odds "$ODDS"
pilot report --book "$BOOK"
pilot backtest
```

`preview` 是只读预览。早于采集窗口的盘口、缺采集完成时间的旧快照、无法确认常规赛身份的候选都只供诊断。`freeze` 默认写入被 Git 忽略的 `data/app/spread-pilot.sqlite3`，显式传 `--ledger` 可使用另一份账本（参数写在子命令前）。试点按 `America/New_York`（含夏令时）确定美东比赛日期，运行环境需要提供该时区数据。

## 按日核对有没有漏记

- **赛前固定清单。** `plan` 读取整季快照里的当日常规赛赛程。选择 `through` 等于当天美东日期且有采集完成时间的快照，在当天最早一场进入锁定窗口前运行。任何一场开球时间无法确认时，先取得赛程完整的快照。首次保存的名单和来源 SHA-256 固定在账本，空赛程也可以保存。已有该日锁定记录时，禁止补建清单。
- **按两来源较早的时间锁定。** 同一天、同主客队和比分方 ID 的比赛，若盘口开球时间与清单不同，以两者较早的时间计算采集和锁定窗口。清单须在这个锁定窗口开启前保存。运行 `preview` 可查该场的 `capture_opens_at`、`cutoff_at` 和 `lock_closes_at`。`freeze` 写入前在同一事务复核清单保存时刻和窗口，并保存两个开球时间。
- **赛后逐场核对。** `reconcile` 根据美东比赛日、平台、方法版本和比分方比赛 ID 查账。逐场列出等待锁定、错过锁定、已锁定待结算和已结算。旧记录若违反按清单计算的窗口，标记 `frozen_time_conflict` 并排除在覆盖率外。清单外的记录单列。覆盖率是「清单内按时锁定场数 ÷ 清单场数」。结果以本次读到的账本为准。未锁定场次按保存的清单窗口判断是否错过，核对时钟取自本次读取开始时。
- **查看漏记证据。** `--odds` 可省略或重复。逐份列出缺少比赛或所选平台、报价过期、采集在窗口外或存在可用报价等情况。证据以传入的快照为限，并列出不同的盘口开球时间和这份快照适用的截止时间。延期和改期仍由人工核对。`reconcile` 只读。结算使用 `settle`。
- **正式汇总。** `report` 与网页按同一口径筛选清单和锁定时窗。清单外、旧账本中迟建清单或锁定时间冲突的记录仍可查看原有结算，归为诊断记录。锁定覆盖率的分母是全部清单比赛，包括错过锁定的场次。

## 在网页锁定与结算

从注单记录页头部的「全场让分试点 ↗」进入 `/records/spread-pilot`（旧地址 `/records` 已改为手动注单记录，不再承载试点页）。试点页沿用原界面，分两块：

- **今日候选（可写）。** `GET /api/v1/predictions/spread-pilot/candidates` 列最新盘口快照里美东今天及以后的比赛，按事件 ID、主客队与美东日期回读合规赛前快照。已在清单的比赛先固定比分 ID 与清单截止；可跳过缺场或不适用的赛程，但同场换 ID、同 ID 改美东日或主客队、赛前已标终场都会拒绝锁定。晚刷新盘口不会挤掉同场合规盘口。阶段为 `waiting`（窗口未到）、`ready`（可锁）、`blocked`（条件不齐）、`closed`（过期）或 `frozen`（已锁定）。页面区分美东清单日期、赛程覆盖至哪天和北京时间的采集/锁定窗口。清单未存时预检赛程覆盖、完整性和截止时间；截止后不提示补采盘口。
- **试点台账（只读为主）。** `GET /api/v1/predictions/spread-pilot` 读取锁定覆盖率、判断、结算和同样本误差。试点页带 `include_score_status=true` 查看未结算场次的终场比分是否就绪（不取外部数据、不写结算）；缺赛后快照时提示用比赛页的「更新盘口」等待后台取比分。点记录详情看锁定时的报价和快照依据。效果统计默认真实台账，在首场结算之前也显示锁定覆盖率。

写入类接口：`POST /predictions/spread-pilot/plan` 保存今日清单、`POST /predictions/spread-pilot/games/{event_id}/freeze` 锁定、`POST /predictions/spread-pilot/games/{event_id}/settle` 结算。三者都走 [web.py](../../backend/app/services/spread_pilot/web.py)：候选与锁定共用 `_prepare_candidate`，仍沿用 CLI 的 `prediction.prospective_issues`；网页锁定提交预览的盘口与赛程 SHA-256，若不同则返回 `candidate_sources_changed`，不写入；原有空请求仍可用。`plan` 走 `ledger.plan_day`/`planning.build_plan`，`settle` 走 `ledger.settle`/`settlement`。网页只对 `ready` 的场次给锁定按钮，拒绝未保存清单的写入（`plan_missing`）；CLI 仍允许清单外锁定，只作诊断。网页失败原因统一翻成中文，CLI 保留英文原文与顺序。

默认读写 `data/app/spread-pilot.sqlite3` 的 `fanduel` 和当前方法版本，后台可通过 `DOGHUNT_SPREAD_PILOT_LEDGER_PATH` 和 `DOGHUNT_SPREAD_PILOT_BOOK` 指定与 CLI 的 `--ledger`、`--book` 一致的值。账本还未创建时返回空台账，结算会提示先锁定一场。台账里缺字段（旧 payload）按读坏处理返回 503，不当成「操作被拒」。台账响应另带 `diagnostics`（`unplanned` / `time_conflict` 条数），统计页据此说明清单外样本有多少。往返失败按 OSError/SQLite 错误返回 503，422/503 都带 `no-store`。

## 怎样判断方法有没有用

网页试点在 2026-12-05 用合成快照和隔离账本跑通从清单到统计，后端离线 541 通过、12 跳过；覆盖率和赛果的真实比赛日验收仍待做。操作和证据见 [锁定与结算验收](../handoff/2026-12-05-试点锁定与结算验收.md)。

- **先跑离线回测。** `pilot backtest`（项目根目录也可 `make backtest`）只用本地比分和历史盘口快照，不访问供应商、不调用模型。它按 as-of 规则对每场已结束比赛重算估计，输出可回测场次、跳过原因、模型与朴素基线的 MAE、偏置和 RMSE；传入或自动发现盘口快照时，再输出同样本的市场 MAE、模型 MAE 和按分歧门槛的命中率。`--season` 可指定 `season.json`、快照目录或数据根目录，`--odds` 可重复指定，`--no-market` 跳过盘口对照，`--json` 输出原始报告。2026-12-01 实测：303 场已结束比赛里 225 场可回测，模型 MAE 11.77 分、偏置 -0.01，朴素基线 12.55 分，只差 0.78 分；28 场有盘口对照的比赛市场 MAE 11.96 分、模型 15.91 分，按 2 分分歧下注命中 5/21。样本少时命中率波动大，只能看方向；改方法前后跑同一命令比较，不用单场结果下结论。
- **预测误差**：只用相同一组同时有最终比分、估计和盘口的比赛，包括 `pass`。分别报告完整方法、去掉近期修正的基础方法、盘口隐含分差的平均绝对误差（MAE）。结果分别回答“近期修正有没有增加价值”和“估计有没有比盘口更准”。
- **方向和模拟**：另列锁定场数、等待结算、资料不足、通过/有方向、赢输走盘和覆盖率；方向胜率不含走盘；固定每个已结算方向 1 单位，赢为锁定十进制赔率减 1，输为 −1，走盘为 0。平均误差低不等于模拟收益为正，模拟也不代表实际成交。
- **样本规则**　开始收集前先固定同一平台和连续观察区间，每个比赛日提前建清单，并在时窗内录入全部符合规则的比赛。没有报价也保留资料不足，错过的场次用 `reconcile` 核对。改规则用新版本、另开后续样本。旧快照仅供诊断。有效性要等连续前瞻样本积累后再评估。

## 实现入口

- [命令行](../../backend/app/services/spread_pilot/__main__.py)：显式读取已存快照及账本。
- [预测方法](../../backend/app/services/spread_pilot/method.py)、[赛前规则](../../backend/app/services/spread_pilot/prediction.py)、[快照校验](../../backend/app/services/spread_pilot/snapshots.py)。
- [按日清单与逐场核对](../../backend/app/services/spread_pilot/planning.py)，[账本](../../backend/app/services/spread_pilot/ledger.py)，[结算与统计](../../backend/app/services/spread_pilot/settlement.py)。
- [接口](../../backend/app/api/routes/predictions.py)（台账读取 + 清单/锁定/结算写入）、[网页写入层](../../backend/app/services/spread_pilot/web.py)（快照选取、阶段判定、原因码中文）。
- 前端：[候选与锁定](../../frontend/src/components/records/SpreadPilotCandidates.vue)、[台账表](../../frontend/src/components/records/SpreadPilotRecords.vue)、[统计卡片](../../frontend/src/components/stats/SpreadPilotScore.vue)。
- [离线回测](../../backend/app/services/spread_pilot/backtest.py)：按 as-of 规则重算整季，输出模型与朴素基线误差，可选对盘口对照与分歧命中率；不读写账本、不联网。
- [离线回归](../../backend/tests/test_spread_pilot.py)使用固定时钟和临时账本，覆盖估计的盘口独立性、重复锁定、赛果匹配与同样本对照，也覆盖空盘口漏记、两来源开球时间不同、并发锁定和旧账本兼容；`TestBacktest` 覆盖回测的跳过原因、盘口匹配、门槛样本数和命令行 JSON 输出。另一组 [网页写入回归](../../backend/tests/test_predictions_web.py) 覆盖候选阶段、旧场次过滤、过期盘口、重复锁定、结算三态、清单条件与 422/503 状态码。UMA 检查名 `spread-pilot-tests`、`backend-offline-tests`。
