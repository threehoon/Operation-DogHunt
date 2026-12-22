# NBA 官方伤病优先与独行侠对费城无 DunkAPI 实测

2026-12-17，北京时间。基于 `dev` 的 `dc63753` 加工作区，接续[上一版同场核对](2026-12-17-官方伤病与出场核对实测.md)。目标是先让日常聊天与分析卡使用同一份逐场 NBA 报告，允许搜索补充，DunkAPI 保留备用。实测单独禁用了所有 DunkAPI 输入。未推送 Git，未调整历史策略白名单或回填战绩。

## 可以查到什么

[NBA 美东 12 月 16 日 23:30 报告第 9 页](https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-12-16_11_30PM.pdf#page=9) 对应美东 12 月 17 日 DAL@PHI。费城已交表，4 人的状态与原始原因均读出。独行侠尚未提交。仅能确认该版表内的资料。不能保证球队全员已列出，也不能断言最终首发、出场时间、复出或限时。失去第三方伤病名单不再使上一场检索归零，无法靠搜索提前获取球队还没发布的内容。

| 本场球队 | 球员 | 当期状态 | 报告中的原因 |
| --- | --- | --- | --- |
| 费城 | Jaylen Brown | Questionable | 左腿后侧肌群伤势管理 |
| 费城 | Dean Wade | Questionable | 左腿后侧肌群伤势管理 |
| 费城 | Labaron Philon Jr. | Questionable | 生病 |
| 费城 | Ariel Hukporti | Out | 右跟腱断裂或撕裂 |
| 独行侠 | 全队 | 尚未提交 | 不能推断谁健康、谁缺阵 |

同版前一天的 DAL@BKN 有 8 名独行侠球员，含 Kyrie Irving、Jett Howard 和 P.J. Washington。欧文列为 Available，不能推断该状态在开球前已知，更不能当作本场已确认。[独行侠上一场统计](https://www.cbssports.com/nba/gametracker/boxscore/NBA_20261216_DAL@BKN/) 与[费城上一场统计](https://www.cbssports.com/nba/gametracker/boxscore/NBA_20261214_PHI@ORL/) 的正分钟记录分别为 10、13 人。欧文 20 分钟，按用户要求标明仅单源。没有出现或分钟为零仍未核实。

## 数据怎么进入程序

- [更新盘口](../../backend/app/services/odds/board.py) 后 [refresh_sources](../../backend/app/services/odds/injuries.py) 用 [fetch_many](../../backend/app/integrations/nba_report.py) 批量读取官方表，按比赛日、客主队、提交状态、发稿和采集时刻校验。36 小时内的场次仍有缺口，才考虑第三方备用名单。每次取到的是联盟级名单，继续遵守 4 小时缓存。`DOGHUNT_INJURY_FALLBACK` 默认开启。`false` 只关闭更新盘口和聊天的备用伤病，不停球队效率。实验室与历史回放仍遵循其原有输入协议。
- [聊天](../../backend/app/services/chat/service.py) 首轮在生成分析卡前读取 NBA 当场信息，比较可用的实时版和本地版，取公布时间较新的匹配报告。双方都交表不读取备用。单方未交表，备用信息只在未交侧单列，不能覆盖已交表的一方。联网补查由推演按问题和剩余额度决定。明确离线与已固定的追问不另取数。分析卡、正文、存档共用这一轮资料。
- [上一场记录](../../backend/app/integrations/previous_box.py) 从赛程和球队战绩定位对阵，不从伤病名单挑球员。表头、终场、球队、姓名与分钟均须匹配。`data/injuries/previous_boxes/` 保存同场同侧的正分钟 24 小时，保留原采集时间，不保存整页或模型回答。统计站更正或改版可能导致记录滞后或漏人。官方表另存 `data/injuries/official/`，与旧统计和伤病快照分开。
- 已更新 [知识库 DAT-01](../knowledge/data/赛前证据与数据缺口.md) v0.6、[提示词和回归问题](../../backend/app/prompts/chat/records/CHANGELOG.md) I-022、I-023 与 E-030、E-031。线上六个静态模块共 5256 字，指纹 `bd330d54a985`，推演 `chat_analyst_v6`、Agent `chat_agent_v9`。知识库 14 篇、11098 字，指纹 `910000484f77`。本次只实测默认推演。旧版对照为 `912b27c54485`。

## 真实调用与独立性

在新镜像的后端容器内，使用单独进程通过 FastAPI TestClient 调用实际 `POST /api/v1/odds/refresh` 和 `POST /api/v1/chat/stream`。只替代进程到本机 HTTP 路由的传输。使用真实模型中转、NBA 报告、CBS Sports 和 Tavily。未向模型输入人工答案。

- 进程设 `DOGHUNT_INJURY_FALLBACK=false`、DunkAPI 凭证为无效占位符，验证加载结果为空。将 DunkAPI 调用和旧伤病读取改为一旦触发即记数并抛错，球队效率指向不存在的空目录。禁用长期记忆和正式战绩入库，实验留调用日志，不计入日常战绩。日常进程仍开启备用和球队效率。
- 盘口刷新 `8ed63ab10fe2` 于 14:32:42 完成，消耗 2 份盘口额度，剩 450。赛程第 2 页限速，应用等待 48 秒后成功，保存 194 场含比分 191 场。整季缓存沿用 149 分钟前的数据。3 场全部匹配 NBA 表，仅 1 场双方交表。与上版同场同题同模型 BetMGM 让分仍为费城 -7.5，总分由 223.5 改为 224.5，价格也变化。禁用球队效率后少了 5 组对照，不能把估分差异归因于伤病或据此推断命中率。
- [第一轮](http://127.0.0.1:5174/logs?trace=4e98a36637aa) 用时 30.24 秒。官方报告和两队终场统计均实时匹配，推演第二次连中转失败，保留搜索候选直接回答。模型误把晚间报告描述成欧文开球前已获准出战，补充 I-023。
- [第二轮](http://127.0.0.1:5174/logs?trace=349b7367dca3) 用时 126.77 秒。官方表正常，两场 CBS 统计均出现 ConnectError。模型说明仅凭前一天报告的 Available 不足以确认实际上场。暴露了已结束的比赛重复取数也可能丢失已知事实。回答自称没有新的联网工具结果，与后台已执行搜索不一致。
- [最终复测](http://127.0.0.1:5174/logs?trace=b9320d7cb099) 用时 44.26 秒。为验证缓存，使用 `previous_box.remember` 将第一轮 14:33:42 直接取得的两队终场统计按日期、球队和对阵校验后写入新目录，未导入文字回答、名单或推演。最后一轮两份记录均为 `cached=true`，原采集时刻未变。NBA 报告为重新下载并解析，最终指纹与第一轮一致。2 次搜索工具调用共用 4 次 Tavily 请求，得到两条较早的同源 NBA 报告候选，未能补齐独行侠名单。推演成功，逐字内容与最终回答一致。输入 72238、输出 1240 token。
- 三次回答均为两项观望。三轮 `sources.injury_fallback` 均为 `enabled=false, used=false`，`team_efficiency.status=unavailable`，禁用调用计数均为 0。DunkAPI 本地用量文件实验前后 SHA-256 相同。额外在容器离线用两种设置对照，保留效率、只开关伤病备用时，费城都是 4 人，独行侠都是本场 0 人且未提交。备用开启时另有 6 名独行侠球员作为待查线索，不进入已确认名单。两种情况下都保留 8 组估算对照；严格禁用全部 DunkAPI 的实验只剩 3 组。
- 最终回答的“盘口可能已经过期”缺乏当时数据支持。报告提交时距 BetMGM 报价约 6 分钟，`stale=false`，低于 15 分钟。模型沿用报价平台的 08:10，[NBA 赛程](https://www.nba.com/sixers/game/0022600382-mavericks-vs-sixers-philadelphia-pa-12-17-2026) 和官方报告对应北京时间 12 月 18 日 08:00。此轮只改伤病路径，不改报价时钟。这两处表述不应作为真实赛程或报价过期的判断依据。

## 离线测试和部署

`dev` 工作区保留原改动，两个旧镜像 `doghunt-web:before-primary-20261217-1431`、`doghunt-backend:before-primary-20261217-1431`。使用原数据库卷。根目录 `DOGHUNT_WEB_PORT=5174 docker-compose --env-file backend/.env -f deploy/compose.local.yml up -d --build --wait --wait-timeout 180`。本机 5174 日常版健康和存储接口均返回 200，容器内提示词检查通过。部署后只在测试进程临时禁用上述功能。

`backend/` 下执行以下命令。首轮专项 352 项里旧测试把 v9 当成未来未登记的版本，已改用临时锁副本撤去当前版本登记来检查。修复后 352 项通过，新增正分钟缓存测试后最终 353 项通过。全量检查在增加缓存测试与 I-023 之前执行，`Ran 1012 tests in 17.449s`，`FAILED (failures=3, errors=4, skipped=54)`，951 项通过。与前一版相同的 7 项历史策略验证失败，`test_analyst_api` 5 项、`test_lab_summary` 和 `test_forecast_evolution` 各 1 项。没有修改冻结批次或校验条件。

```sh
.venv/bin/python -B -m app.services.chat.prompt check
PYTHONPATH=tests .venv/bin/python -B -m unittest test_odds test_pregame_reports test_forecast_autonomous test_forecast_timeline test_chat test_chat_agent test_chat_knowledge test_chat_memory test_chat_session test_chat_usage test_chat_web test_knowledge_catalog test_knowledge_experiment test_logs test_match_analysis test_forecast_chat test_forecast_archive test_forecast_evaluation
.venv/bin/python -B -m unittest discover -s tests -v
```

## 原问题和最终公开回答

> 分析这场独行侠客场打 76 人的让分与大小分，结合知识库和当前选定平台。请先联网核对美东 12 月 17 日这场的 NBA 官方伤病报告，重点看杰伦·布朗、迪恩·韦德，再核实欧文在 12 月 16 日打篮网时是否出场。说说最会改变判断的条件。

**最会改变让分判断的是欧文本场能不能打，以及独行侠由谁承担主要持球。** 美东 12 月 17 日这场独行侠客战 76 人，北京时间 12 月 18 日 08:10 开球。76 人已交伤病表：杰伦·布朗和迪恩·韦德都因左腿腘绳肌伤势管理而出战存疑，拉巴隆·菲隆也因病出战存疑；阿里尔·胡克波尔蒂因右跟腱断裂／撕裂缺阵，无法确认是不是新近缺阵。独行侠尚未交本场伤病表，不能沿用上一场名单。欧文美东 12 月 16 日客战篮网确实打了 **20 分钟（仅单源）**，但这不能确认他今晚可用，也不能据此判断他是否限时。

**让分：** 当前选定的 BetMGM 是 **76 人 -7.5、独行侠 +7.5**。基础估计是独行侠净胜 1.1 分，而 76 人要赢至少 8 分才能过线。最值得防的反例是：独行侠打客场背靠背，76 人休了两天；如果独行侠少了主要持球点，半场进攻可能更难拿到好出手，失误还可能给 76 人送转换机会，两头一起拉开分差。休息差本身不能直接折成分数。先核实欧文本场状态和独行侠的持球安排，再看布朗、韦德最终是否出场、76 人怎么排轮换。这组盘口可能已经过期，建议先去比赛与盘口更新。

**大小分：** BetMGM 全场线是 **224.5**，基础估计 **224.3**，几乎贴线；改用防守水平相近的对手作参照，估计升到 **231.2**，已经跨线。目前缺少有效的回合数和攻防效率数据，分不清这个落差来自回合更多，还是每回合更容易得分。即使独行侠持球轮换变弱、自己少得分，76 人也可能靠转换把这部分补回来。所以，确认欧文打不打对让分更直接；要重看大小分，还得分清轮换变化是压低了双方得分，还是只把得分机会从独行侠转给了 76 人。

最终让分：观望
最终大小分：观望
