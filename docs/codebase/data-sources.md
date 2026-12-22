# 外部数据与后台取数｜模块子块

[返回父块](../../CODEBASE.md)

## 按赛程补齐球员历史（2026-12-20，dev a7cbe93 加工作区）

在 `backend/` 运行 `.venv/bin/python -B -m app.tasks.player_daily --slate 2026-12-20 --last 10`。日期用美东日，限本季当日或未来已保存的明确赛程。跳过已开赛和没有开赛时刻的比赛。赛程缺失、身份歧义、目标球队近况与已知终场冲突时拒绝扩展到全季。每队仅取指定日前最近 5 或 10 场。按对阵去重，优先近五场，沿用已有冷却。默认只读，授权后另加 `--apply --limit 10` 才联网。每批上限 50，和自动任务互斥。

`target_sides`、`missing_sides`、`teams` 只看目标球队的窗口。已经为目标缺口下载的页面可同时保存对方数据，不因无关对手缺行额外请求。球队 `last5`、`previous5` 统计该侧得分已对齐的场数。实际入选及前后可比球员另见[赛前检查](backend.md)。

复名球员未列入球星栏时，核对同场同队逐球完整姓名、统计链接及罚球、两分、三分命中明细。相同时钟、分值、累计比分的同人进球只计一次。零分且有出手时逐项核对投失含被封盖。分节表证明常规时间打平、加时后分出胜负且总分吻合才保存 `overtime_score`。原始网页不入库。[双侧解析测试](../../backend/tests/test_player_box_pair.py) · [采集测试](../../backend/tests/test_player_collection.py)

用户追加授权后复用 10 页并补查 126 页。美东 12 月 20 日 20 队全部 200 个目标队次已对齐，136 场含对手共 272 个队次、2,934 条正分钟记录。按页面独立比对球员编号、分钟、得分，均与最新记录一致。没有一个队次整分钟合计恰好 240，未放宽使用率条件。[本轮交接](../handoff/2026-12-20-球员漏行修复与临场样本验证.md)

## CBS 终场漏行修复（2026-12-20，dev a7cbe93 加工作区）

[解析器](../../backend/app/integrations/previous_box.py) 用 CBS 的球队缩写构造地址并核对球队链接，保留旧缓存路径和旧地址读取。重复渲染的整表只有在表头、单元格和球员链接都一致时才合并。同表重复或不同副本冲突仍剔除。复名缩写额外要求页面记分牌能确认同场、同队、同编号、全名和缩写。[地址对照](../api/README.md) · [回归](../../backend/tests/test_player_box_pair.py)

第一轮只读复查篮网、奇才各近五场。旧试采 8 场仅部分记录、2 场 404，87 条统计。修复后 10 页共 208 条，20 个队次得分均与终场对齐，原仅收齐 26 分的篮网一场核至 97 分。临时库重跑无待补场次，聊天两队各覆盖 5/5。实际入库结果见上节。

## 本季球员补采（2026-12-20，dev a7cbe93 加工作区）

在后端目录运行 `python -m app.tasks.player_daily`，只读盘点本季常规赛已终场的比赛。授权联网后加 `--apply --limit 10` 分批补缺（默认 10，范围 1 至 50）。[采集器](../../backend/app/tasks/player_daily.py) 优先未尝试的近期比赛，同场一次下载解析双方，跳过已对齐的一侧。请求间隔两秒，失败场次六小时后可重试，403 或 429 停止本批并整体冷却。可选[后台任务](backend.md)与手动批采共享[调度库](storage.md)。

`pending_games` 是仍有缺口的场数。`missing_sides` 按队次统计，含仅有分钟及部分记录。`score_matched` 要求记录内至少五人、人人有技术统计，合计得分与该侧终场一致，仍不能证明所有出场者均已采到。核对球队、日期、球员编号，拒绝两侧编号冲突。部分记录可进入个人样本，后续继续补齐。只按实际采集时间追加，不能回填到更早的赛前分析。

## 球员逐场记录（2026-12-20 增量，dev a7cbe93 加工作区）

[终场表](../../backend/app/integrations/previous_box.py) 保存已核实的 JSON 后同步写入[本机历史库](storage.md)。同一场按美东日期、主客队与所属侧核对两处记录，取截止时刻前（含）的最新可信整队版本，同刻内容冲突时放弃该版本，不拼接不同采集结果。索引不可用时仍可读 JSON。日常上一场查询沿用 24 小时有效期，历史分析只读，不增加下载。球员近期样本仍取球队最近五场，满足[个人对照条件](chat.md)时另取此前五场。

## 单场球员技术统计（2026-12-20 增量，dev a7cbe93 加工作区）

[CBS 终场表](../../backend/app/integrations/previous_box.py) 沿用上一场出场记录的请求。按表头识别投篮、三分、罚球的命中与出手，以及得分、助攻、失误。个人得分必须与命中数相符。双首字母姓名兼容链接中的连写和拆写，核对行内缩写与姓氏后再判重。统计缺列时可保留已核实的正分钟，同名或编号冲突不拼接。默认请求仍在 24 小时内复用缓存。旧缓存不补造技术统计。

[聊天汇总](../../backend/app/services/chat/player_form.py) 按美东比赛日、客主队和主客侧离线读取不晚于本轮时点的记录。仅从两队各自最近五场终场中取样，不为补齐五场增加下载。上一场分钟继续单列。个人技术统计只有 CBS 一个来源，可能只覆盖部分比赛或轮换。见[聊天口径](chat.md)与[解析回归](../../backend/tests/test_pregame_reports.py)。

## 聊天估分把握与数据对照（2026-12-20 增量，dev a7cbe93 加工作区）

[recent_comparison](../../backend/app/services/chat/prediction.py) 在本轮整季快照上增加逐场比分、不重叠前后五场、剔除加时比赛、背靠背、同季交手和同批逐日误差。[pace.valid_snapshot](../../backend/app/services/chat/pace.py) 核对赛季与完成时刻。[evidence.panel](../../backend/app/services/chat/evidence.py) 只列对上比赛的上一场已核实分钟。不增加外部请求。 [本机部署和离线验证](../handoff/2026-12-20-聊天估分把握与数据对照.md)

## 单场近期回合估算与上一场分钟（2026-12-20 增量，dev a7cbe93 加工作区）

[pace.recent_windows](../../backend/app/services/chat/pace.py) 只读最近至多 32 份本机球队效率文件。使用开赛前 36 小时时效内的本轮快照与较早同季同口径 DunkAPI 常规赛累计值，按队用终场核对场数、胜负、均分和失分。旧文件无采集完成时刻时使用抓取时刻。在 5–10 场的完整区间里优先较短窗口。两次累计回合之差除以新增场数，估算含加时近期回合。标出取整误差、加时场数与时间范围，按此前进攻效率拆分节奏和效率对得分的影响。样本未做对手校正，不作因果归因。校验未过则保留原有比分对照。

[service._pregame_checks](../../backend/app/services/chat/service.py) 对已选单场的分析、深入分析与更新判断也会核对上一场出场。沿用推演或 Agent、联网许可、赛前与 [previous_box.fixtures](../../backend/app/integrations/previous_box.py) 匹配限制。地址和缓存规则不变。已固定的对话沿用首轮资料。[离线验证](../handoff/2026-12-20-聊天资料不全时的比赛判断.md)

## 前期分析资料（2026-12-20 增量，dev a7cbe93 加工作区）

[前期分析](../../backend/app/services/forecast/pregame.py) 使用本机已保存的赛程、球队比分、伤病、效率与盘口。按来源完成时点、赛程身份及每项报价的配对和时效验入。缺少有效盘口时，[比赛分析](../../backend/app/services/match_analysis/__init__.py) 将球队比分估算保留在依据中，样本不足时说明缺口。正式档位继续使用原有双盘与窗口校验。[本轮验收](../handoff/2026-12-20-今日预测分段分析.md)

## 个人版验收修复（2026-12-20 增量，dev a7cbe93 加工作区）

[box_metrics](../../backend/app/services/forecast/learning/sources.py) 增加赛季、球队标识和回合分母校验，输出全场百回合得失分、失误率、前场篮板率及对手三分命中率。缺分母保留未知，未拆分加时。仅用赛后资料，未切换赛前来源。 [验证与限制](../handoff/2026-12-20-个人版验收修复.md)

## 每日学习（2026-12-19 增量，dev dc63753 加工作区）

[sources.fetch / extra](../../backend/app/services/forecast/learning/sources.py) 在学习取数开关开启后可按日拉取 BALLDONTLIE 终场，不要求有已开盘比赛。补充资料单独开关，调用 CBS Sports 正分钟和 league_logs.download，按比赛日、球队及比分核对常规赛回合与有效命中率。赛后资料只在复盘读取，日常赛前球队效率来源不变。日常 Docker 已开启这些开关，当前 4 场尚未终场，真实赛后补查与资料缺口记录待核对。 [验收与边界](../handoff/2026-12-19-每日自动复盘与持续学习.md)

单日实验采样器在已有无待结算场次的日报或超过结算期限时停止外部取数。BALLDONTLIE 的赛程请求可传截止检查，在限速等待前后以及每次重试和翻页发请求前执行。macOS 归档可读取经过系统 `/var`、`/tmp` 别名的目录，并继续拒绝其他符号链接。美东 12 月 14 日旧任务已停用，原试点快照仍有缺口。[验证与运行记录](../handoff/2026-12-19-今日预测与赛后学习缺陷修复.md)

## 球队攻防效率的独立研究（2026-12-17，`dc63753` 加工作区）

[league_logs.py](../../backend/app/integrations/league_logs.py) 的 `main` 仅在指定 `--fetch` 后调用 `download`。地址见 [API 清单](../api/README.md)。可选依赖 `research` 的 pyarrow 读取 Parquet 表。限制下载体积、行数和字段，逐场文件超过 36 小时没有更新会中止。`snapshot` 保存来源、时间和文件摘要，排除指定美东日期及以后的比赛。取数时间与统计覆盖日期分开记录。

`aggregate` 只算 002 常规赛，每场两队相互校对，缺行、重复、球队或比分不符即停止。按两队平均估算回合计算 18 项指标，包含加时。传入 `expected` 可核验已知常规赛终场，命令行默认不提供这一项，`checked=0` 表示没有额外核分，不能靠 30 队齐全证明全赛程无漏场。`compare` 只读 [load_team_stats](../../backend/app/services/odds/team_stats.py) 返回的原快照，场次或胜负不同单列，同战绩但场均得分或失分差超过 0.1 另作提示。只输出 JSON。不接后台、聊天、预测或定时任务。

[离线测试](../../backend/tests/test_league_logs.py) 10 项，连同相关模块 375 项通过。两份公开表在本机下载，Docker 隔离进程验证同场分析卡和两轮真实问答。[命令、对照数字与限制](../handoff/2026-12-17-球队效率公开数据对照.md)。日常来源保留 DunkAPI，未验证长期更新与可用性。

## 本场官方表优先（2026-12-17 增量，`dc63753` 加工作区）

[盘口后台](../../backend/app/services/odds/board.py) 的 `start_extras` 调用 [refresh_sources](../../backend/app/services/odds/injuries.py)，在开赛前 36 小时内按批次调用 [fetch_many](../../backend/app/integrations/nba_report.py)，同一份报告只下载一次。`matchup` 按坐标还原跨行伤情，`_prior` 对前一天名单保留日期和对手。官方快照按比赛编号独立写 `data/injuries/official/*.json`。`load_reports` 限 12 小时内最多 48 份，核对发稿、采集时间和场次。缺口才按 `DOGHUNT_INJURY_FALLBACK`（默认 true）考虑联盟备用快照。前期分析和每日预测也遵守此开关，历史研究仍按原协议。

[出场记录](../../backend/app/integrations/previous_box.py) 由 `fixtures` 对齐赛程与球队战绩，不查第三方伤病名单。`minutes` 读取正分钟球员的姓名链接并核对表格中首字母、姓和球员编号。拒绝同名歧义，姓名写法不一致会漏人。不能由此生成球队完整名册。`remember` 只保存已核实的正分钟和来源，按日期、客主队和主客侧写入 `data/injuries/previous_boxes/`，`fetch` 复核后 24 小时内复用。

专项 `unittest` 353 项通过。验证范围、命令、全量遗留问题和实测见[无 DunkAPI 测试](../handoff/2026-12-17-NBA官方伤病优先与无DunkAPI实测.md)。

## 逐场证据和战绩识别（2026-12-17 增量，`dc63753` 加工作区）

[NBA 官方表](../../backend/app/integrations/nba_report.py) 的 `editions`、`fetch` 和 `matchup` 在开赛前 36 小时内读美东相邻报告时段，夜间取前晚末档，最多两版、12 小时内。校验 PDF 页眉、球队、客@主与日期，提取球员、状态与伤病原因。`differences` 只比较已交表的同队同名球员。未交表不推断健康。使用 pypdf，文件上限 2 MB 和 40 页，网址固定，格式变化时按未核实处理。

[上一场统计](../../backend/app/integrations/previous_box.py) 的 `fixtures` 交叉核对本地赛程上一场与战绩最后日期。按问题最多查双方各一场 CBS Sports 终场统计，`minutes` 核对标题、客主、球队、球员全名、唯一编号与正分钟。只证实该场出战，保留 `single_source`。访问上限 4 MB，无重定向。两站不收聊天原文和检索凭据，参见 [API 清单](../api/README.md)。

[检索](../../backend/app/integrations/websearch.py) 的 `_match_day` 支持有查询年份的美式两位年。`screen_results` 先检查完整摘要再围绕目标日截取 600 字。Tavily 首轮有日期的发布方不足两家时，`_tavily` 补查发稿窗口，补查失败保留首轮。每次工具调用最多两次提供方请求，普通网页仍要核实对象和独立出处。日期审核、来源审核与结果预算分别计数。

已实现，部署本机 Docker。2026-12-17 后端专项 `unittest` 323 项通过。完整命令、全量测试的 7 项遗留失败及实测边界见[核对记录](../handoff/2026-12-17-官方伤病与出场核对实测.md)。

## 联网摘要初筛（2026-12-17，本机 Docker 已部署）

[websearch.py](../../backend/app/integrations/websearch.py) 由 `target_date` 识别唯一有效的 YYYY-MM-DD 查询日期。`screen_results` 检查摘要正文日期、域名等级和可识别的未来发布时间，归并已知发布方子域。标题、网址与发布时间不能单独证明对阵。候选优先、不同发布方优先，同档按原顺序。[聊天工具](../../backend/app/services/chat/tools.py) 的 `normalize_web` 在调用前拒绝非法日期，`web` 在单次结果预算内只给模型完整的 A/B 候选，记录 `omitted`。没有完整日期的真实消息也可能漏掉。独立原报、对象和语义核实仍依赖模型。沿用接口与预算。部署前离线重筛 20 条旧结果只留下 1 条候选。

[改动前的同场基线](../handoff/2026-12-17-Docker部署与独行侠76人实测.md)。Tavily 共检索 8 次，初步返回 40 条次，`omitted` 合计 40，未有候选送达。存档无法判定每条被筛掉的原因。

[部署前验收与边界](../handoff/2026-12-17-知识库与联网预测复核.md)

2026-12-16 增量核对：`extras-status.json` 持久化后台四步状态并由 `/odds` 暴露，BALLDONTLIE 429 有限重试，赛程缺失时用整季比分补休息天数（标条件数据）。

2026-12-13 增量核对（6ebf937 加工作区）：赛程终场用于补齐整季记录，效率快照提供球队与联盟基准，旧 `projected_total` 是参考值、不是 V2 最终总分。[聊天分析卡](chat.md) 只用本地资料生成数字；已启用 Agent 与检索配置时另按缺口查时效事实。未新增取数地址，未刷新外部数据。

| 项目 | 当前记录 |
| --- | --- |
| 模块标识 | data-sources |
| 核对日期 | 2026-12-17 增量核对联网摘要初筛（`dc63753` 加工作区）。2026-12-16 增量核对后台取数失败状态、429 重试与赛程休息差回退；2026-12-14 核对资料采集时间与赛程；其他内容沿用 2026-11-15（Asia/Shanghai） |
| 核对范围 | 2026-12-17 的联网摘要初筛见本页首节。`services/odds`（board、schedule、team_form、injuries、season、team_stats、signals）、`integrations`（balldontlie、dunkapi、local_keys、odds）、`routes/odds.py`、`schemas/odds.py` 的 `OddsExtras`、`services/match_analysis/__init__.py` 的失败披露、前端 `MatchBoard.vue` 的失败提示、相关测试；The Odds API 取数脚本见 [odds.md](odds.md)，本次未核对 |
| 实现状态 | 已实现：网页更新盘口后在后台依次更新赛程、伤病、球队效率和整季比分；只用免费额度，按 NBA 常规赛整理 |
| 验证程度 | 2026-12-17 工作区与本机部署检查见本页首节。历史记录如下。本轮运行验证：离线测试通过（test_odds、test_data_sources、test_match_analysis、test_logs；全量 974 项中 7 项既有无关模块失败）；2026-12-16 未调用外部 API、未重新获取真实数据；真实取数历史为 2026-11-13 至 11-14 |

## 2026-12-16 增量核对

- 后台四步（赛程、伤病、球队效率、整季比分）每步结果写入 `data/odds/extras-status.json`（原子替换），`/api/v1/odds` 通过 `board.extras` 返回；前端比赛页在盘口保存后显示失败项提醒，聊天分析卡 `disclosures` 必披露失败步骤，提示相关数据可能仍是旧快照。
- [balldontlie.py](../../backend/app/integrations/balldontlie.py) 遇到 429 最多重试 2 次（总尝试 3 次）：优先按 `Retry-After` 秒数等待，缺失或异常时等一个 61 秒限速窗口，等待限制在 1–61 秒；重试后仍失败返回 `HTTP 429：超过免费档 5 次/分钟限制，已重试 2 次仍未成功。`，不保存不完整数据。
- [schedule.py](../../backend/app/services/odds/schedule.py) 的 `rest_context(schedule, events, season=None)`：赛程快照缺失或未覆盖本场日期时，若整季快照赛季匹配且 `through` 不早于比赛前一天，用整季已完赛日期补齐 `rest_days`/`back_to_back`/`games_in_4_days/previous_game`，输出 `source=season`、`listed_in_schedule=None` 与条件数据说明；[factors.py](../../backend/app/services/match_analysis/factors.py) 对 `source=season` 只作参照、不列为程序理由，分析卡同时披露缺口。
- 伤病 `listed_since` 仍表示本地首次观察到该球员在名单的采集时间，不是受伤时间；是否新增看 `new_since_last_game`。

## 2026-12-14 增量核对

[球队效率](../../backend/app/services/odds/team_stats.py)、[伤病](../../backend/app/services/odds/injuries.py)、[赛程](../../backend/app/services/odds/schedule.py)的新快照保存实际完成时刻 `capture_completed_at`。赛程保留延期信息，终场支持加时标记。旧资料缺少完成时间时不能作为新采样已有证据，不用请求开始时间补写。后续新比赛日的[实验采集](../../scripts/lab_real_sampler.py)按窗口读取当时可用的本地资料及较早盘口，保留原 12 月 14 日登记协议。验证使用离线样本和本机快照，未联网更新。

## 负责什么

本模块负责后端读取和更新外部数据，并把它们整理成聊天和分析卡能直接用的字段：
- 盘口：网页触发 The Odds API 取数并保存快照（脚本本身见 [odds.md](odds.md)），再从历史快照算盘口信号。
- 赛程与比分：BALLDONTLIE 免费版，用于休息天数和近期战绩。
- 整季实力：BALLDONTLIE 整季比分，按比分算实力分。
- 伤病首选 NBA 官方报告，DunkAPI 提供伤病备用和球队效率。

数据都存在 `data/` 下的带时间目录里，不覆盖旧文件，并且已被 Git 忽略（`data/odds`、`schedule`、`injuries`、`season`、`team_stats`、`dunkapi`）。聊天每次只读取最新一份，见 [聊天与提示词](chat.md)。

## 到哪里找实现

| 源码或配置 | 入口或关键符号 | 用途 |
| --- | --- | --- |
| [routes/odds.py](../../backend/app/api/routes/odds.py) | `GET /odds`、`POST /odds/refresh` | 读取盘口表；手动更新（必须是 `application/json`，否则 415） |
| [board.py](../../backend/app/services/odds/board.py) | `build_board`、`read_board`、`refresh_board`、`start_extras` | 盘口表、更新盘口、启动后台取数 |
| [integrations/odds.py](../../backend/app/integrations/odds.py) | `odds_tool`、`PROJECT_ROOT` | 把 `scripts/fetch_nba_odds.py` 当模块加载 |
| [local_keys.py](../../backend/app/integrations/local_keys.py) | `read_key` | 读 Key：环境变量优先，其次根目录 `.env.local` |
| [balldontlie.py](../../backend/app/integrations/balldontlie.py) | `fetch_games`、`fetch_season_games`、`_wait_turn`、`ScheduleError` | 赛程和比分接口，含限速 |
| [dunkapi.py](../../backend/app/integrations/dunkapi.py) | `CREDITS`、`MONTHLY_BUDGET`、`DunkError` | DunkAPI 调用和本地额度账本 |
| [websearch.py](../../backend/app/integrations/websearch.py) | `search`、`target_date`、`screen_results`、`grade`、`GRADE_A`、`GRADE_B`、`GRADE_ORDER`、`NOTE`、`BLOCKED`、`WebSearchError` | 受限联网：调 Tavily 或 Brave，支持伤病/首发/交易/赛程/近期状态/新闻/数据统计七类时效事实，按域名给 A/B/C 级并丢弃赔率、社交、论坛、视频来源（署名媒体与统计站列入 B 级），空摘要丢弃，结果优先日期符合的独立发布方候选，附 `domain`、`publisher` 和 `evidence`；`note` 要求第二条不同域名独立来源、只采信摘要正文中日期/对象/比赛对得上的内容；失败检索写 `web.search` 警告日志（不含 Key）；未配置提供方或 Key 时抛错不发请求 |
| [schedule.py](../../backend/app/services/odds/schedule.py) | `refresh_schedule`、`load_schedule`、`rest_context` | 赛程、比分和休息天数 |
| [team_form.py](../../backend/app/services/odds/team_form.py) | `team_summary`、`form_context` | 近 30 天战绩 |
| [injuries.py](../../backend/app/services/odds/injuries.py) | `refresh_injuries`、`injury_context`、`new_since` | 伤病名单和“赛后新增” |
| [season.py](../../backend/app/services/odds/season.py) | `refresh_season`、`ratings`、`strength_context` | 整季比分和实力分 |
| [team_stats.py](../../backend/app/services/odds/team_stats.py) | `refresh_team_stats`、`projected_total`、`efficiency_context` | 球队效率和预计总分 |
| [signals.py](../../backend/app/services/odds/signals.py) | `market_signals`、`load_history` | 共识、最优报价和盘口移动 |
| [test_odds.py](../../backend/tests/test_odds.py) / [test_data_sources.py](../../backend/tests/test_data_sources.py) | 20 项 / 12 项 | 离线测试 |

## 输入、输出和依赖

- 输入：根目录 `.env.local` 或环境变量里的 `THE_ODDS_API_KEY`、`BALLDONTLIE_API_KEY`、`DUNKAPI_API_KEY`（示例见 [.env.example](../../.env.example)）。`read_key` 会去掉引号；`YOUR_API_KEY`、`YOUR_KEY` 等占位值视为未配置；值里有空白时报错。读到的 Key 会登记为需要脱敏的内容。
- 输出：`data/odds`、`data/schedule`、`data/injuries`、`data/season`、`data/team_stats` 下的快照，`data/dunkapi/usage.json` 额度账本；供聊天使用的 `*_context` 字段。
- 依赖：httpx；日志和后台任务编号见 [调用日志](logs.md)；接口地址统一记录在 [API 清单](../api/README.md)；使用说明见 [API 取数使用说明](../guides/API取数使用说明.md)。

## 盘口表与更新流程

- `build_board` 只保留 basketball_nba 的让分和大小分，并且只要结果完整的报价。
- `read_board` 只读最新一份快照，坏了也不退回旧快照。状态分为 unavailable、empty、available；超过 900 秒（`STALE_SECONDS`）标为过期。
- `refresh_board` 的返回：
  - 正在更新（锁被占用）→ 409；距上次不到 60 秒 → 429；Key 读取出错 → 503。
  - 取数失败 → 502；格式或保存出错 → 502，记 `odds.error`，旧快照保留。
  - 记 `ext.call` 时不写 URL，因为 The Odds API 的 Key 在查询参数里。成功记 `odds.saved`，然后调 `start_extras`。
- `start_extras`：用 `_extras_lock` 防止重复，上一轮没跑完就跳过。它开一个守护线程 `odds-extras`，带新的后台任务编号（父编号是本次请求）。步骤依次为：
  - `task.start`；
  - 赛程、伤病、球队效率、整季比分（各用 `run_step`）；每步 `status`（pending/running/done/skipped/failed）、`message`、`at` 与整体 `status` 写入 `data/odds/extras-status.json`；
  - `task.end`。

  这些步骤不阻塞接口返回；前端的更新请求 25 秒超时。某一步结果含“未更新”算失败，含“跳过”算跳过；任何意外都不会让已保存的盘口变成失败。

## 各来源

**BALLDONTLIE**（`https://api.balldontlie.io/v1/games`）
- 免费版每分钟 5 次。`_wait_turn` 按 61 秒最多 5 次排队等待，各来源共用，不报错。
- 每页 100 条，按 next_cursor 翻页；赛程最多 4 页，整季最多 15 页，超出就报错且不保存。不跟随重定向，超时 10 秒。
- `Authorization` 头直接放 Key。401 有专门提示；429 最多重试 2 次（优先 `Retry-After`，否则等 61 秒限速窗口，限制在 1–61 秒），总尝试 3 次仍失败时报 `已重试 2 次仍未成功`。每页记一条 `ext.call`，重试记 `ext.call` warning。
- `fetch_games(key, dates)` 用 `dates[]`；`fetch_season_games` 用 `seasons[]`（赛季开始年份）加起止日期。

**DunkAPI**（`https://mcp.dunkapi.com/v1/{工具名}`，POST，`x-api-key` 头，超时 20 秒）
- 只允许三个工具：get_team_stats 5 点、get_injuries 2 点、get_standings 2 点。
- 本地账本 `data/dunkapi/usage.json`，每月（UTC）上限 450 点，在每次请求前先记账。账本损坏时拒绝请求；用 `os.replace` 原子写入。
- 失败不退点、不重试。400、401、402、429 有专门提示。`ext.call` 记点数。使用条款摘要在模块文档字符串里。

**赛程**（`schedule.py`）
- 日期按美东固定 UTC-5。需要的日期：每场比赛当天和前 5 天，加今天和前 30 天。
- `normalize_games`：双方都要能对上 30 队，跳过延期比赛；已结束的比赛（status_state 为 final，或旧格式 Final）带比分。
- 保存到 `data/schedule/<%Y%m%dT%H%M%SZ>-<8位十六进制>/schedule.json`，精确到秒，用真实当前时间。记录含 provider、fetched_at、dates、form_from、games。
- `load_schedule` 只读最新一份，损坏返回 None。
- `rest_context` 字段：
  - rest_days（0 为背靠背）、back_to_back、rest_days_at_least（前 5 天都没比赛时为 5）；
  - games_in_4_days（含本场）、previous_game、listed_in_schedule、not_covered；赛程缺失/未覆盖时可用整季比分回退：`source=season`、`listed_in_schedule=None`、`note` 标明条件数据，整季赛季不符或 `through` 早于比赛前一天则仍为 `not_covered`。

**近期战绩**（`team_form.py`）
- `team_summary`：场数、胜负、场均分差、场均得失分、场均总分、主客场、近 10 场、上一场。
- `form_context`：附窗口说明和 `home_minus_away_avg_margin`。旧格式赛程没有比分时为 unavailable。

**备用伤病名单**（`injuries.py`）
- 调 get_injuries `{"league":"nba"}`；同一份数据至少隔 4 小时才更新，超过 12 小时算过期。
- 缩写换算：GS→GSW、NO→NOP、NY→NYK、SA→SAS、UTAH→UTA、WSH→WAS。
- 每名球员保留 player_id、player、position、status、injury、detail、return_date，缺阵球员排前面。一名球员都对不上球队时报错。
- `carry_listing` 沿用上一份的 listed_since 和 listed_after。
- 目录名精确到微秒（`%Y%m%dT%H%M%S%fZ`），记录带 report_date。
- `new_since`：
  - listed_after 晚于上一场比赛的美东日期 → True；
  - listed_since 早于上一场 → False；
  - 其他情况 → None。
- `injury_context` 输出 stale、note、listed（本场不在名单时为 False）、last_game、new_since_last_game。

**整季实力**（`season.py`）
- 赛季从 8 月算起；只用常规赛。同一份数据至少隔 6 小时才更新。
- 第一次取整季；之后从最后一个有比分日期的前 3 天取到今天，增量更新。目录名精确到微秒。记录含 season、season_type、through、games。2026-12-01 仅核对整季快照：新增 `capture_completed_at`（全部比分请求返回后的时间），原 `fetched_at` 继续表示请求开始时间并用于刷新限频；[让分试点](spread-pilot.md)用完成时间核对赛前资料。
- `ratings`：已结束比赛少于 30 场时返回 None。
  - 用 SRS 式迭代（最多 500 轮，每轮走半步）；home_edge 为主队平均净胜分。
  - 每队输出 games、wins、losses、avg_margin、rating、schedule_strength、rank、last_5。
- `strength_context`：比赛太少时写 too_few_games；双方都满 5 场时给 `model_home_margin`。

**球队效率**（`team_stats.py`）
- 调 get_team_stats `{season, season_type: regular}`，赛季用结束年份。同一份数据至少隔 20 小时更新，超过 36 小时算过期。目录名精确到微秒。名称映射里单独处理了 LA Clippers。
- 数值：场数、胜负、得失分、pace、进攻、防守和净效率、助攻、篮板、失误；比率 efg_pct、tov_pct、oreb_pct、ft_rate、three_rate、opp_efg_pct 换成百分数。
- `projected_total`：回合数取双方 pace 平均；每队得分 = 回合数 × (本队进攻效率 + 对手防守效率) / 200。双方都满 5 场时给预计值。

**盘口信号**（`signals.py`）
- 最多读 60 份历史快照，按路径缓存。让分统一用主队让分。
- 每场输出：
  - 共识中位数和范围；
  - 主队、客队、大分、小分的最优报价及平台；
  - 选了平台时的 `diff_vs_consensus` 和 `better_for`；
  - 盘口移动：快照数、首末抓取时间、共识和所选平台的首末值。

## 已实现与缺口

| 能力 | 当前情况 | 依据 |
| --- | --- | --- |
| 网页更新盘口 | 已实现，有 60 秒冷却和并发锁 | `board.py` 的 `refresh_board` |
| 后台补充数据 | 已实现，不阻塞接口；四步各自记录结果并持久化到 `extras-status.json`，接口、前端与分析卡可读到失败项 | `start_extras`、`read_extras`、`MatchBoard.vue`、`_disclosures` |
| 赛程、休息、近期战绩 | 已实现，只收 30 队之间、未延期的比赛 | `schedule.py`、`team_form.py` |
| 伤病和赛后新增 | 已实现；第一份快照的“新增”全为 null | `injuries.py` 的 `new_since` |
| 整季实力分 | 已实现，只用比分，不含阵容变化 | `season.py` 的 `ratings` |
| 球队效率 | 已实现，是整季累计值，不反映近期变化 | `team_stats.py` |
| DunkAPI 额度 | 本地账本，不知道别处的用量 | `dunkapi.py` |
| 球员数据、首发、阵容 | 未接入 | — |

## 验证记录

| 日期 | 方式或命令 | 实际结果与边界 |
| --- | --- | --- |
| 2026-12-16 | 联网搜索准确性优化：离线测试 `test_chat_web.py`、`test_chat*.py` | `test_chat*.py` 174 项通过（`test_chat_web.py` 30 项）：结果 A→B→C 排序、空摘要丢弃、失败日志不含 Key、`normalize_web` 与 160 字符上限、非法调用不扣额度、推演 transcript 24000 字符；未联网调用 Tavily/Brave |
| 2026-12-16 | 离线测试 `test_odds`、`test_match_analysis`、`test_logs`、全量 `unittest discover -s tests`；前端 `npm run build`、组件导入与焦点检查 | 新增 429 限速重试（成功与重试耗尽）、extras 状态持久化及失败披露、season 休息差回退（赛程缺失/未覆盖/赛季不符/过早）用例通过；全量 974 项 3 failures/4 errors 均为既有无关模块，前端构建与两项检查通过；未联网调用外部 API |
| 2026-11-15 | `cd backend && uv run --locked python -m unittest discover -s tests` | 本轮运行：172 项通过，其中 test_odds 20 项（盘口、战绩、伤病、信号、赛程），test_data_sources 12 项（整季实力、球队效率、DunkAPI、聊天资料）；全部离线，不调外部 API |
| 2026-11-13 | BALLDONTLIE 真实取数 | 历史记录：12 个日期 87 场，对上 13 场盘口比赛；确认按美东日期 |
| 2026-11-14 | PR #6 审核时真实取数 | 历史记录：226 场，其中 174 场有比分；修正 D-001 的固定时钟 |
| 2026-11-14 | 整季比分与 DunkAPI 球队效率 | 历史记录：183 场有比分，30 队全部对上，用 12 点额度 |
| 2026-11-14 | 伤病改用 DunkAPI | 历史记录：28 队 100 名球员，与 ESPN 结果一致；账本 14 点 |

## 限制、未决事项与下一步

- 实力分只用比分；球队效率是整季累计值；两者都不反映伤病和阵容变化。
- DunkAPI 账本只记本项目的调用；其使用条款未全部核对。
- 伤病至少隔 4 小时更新，临场变化可能晚到。
- 后台步骤的结果只写进日志，可在 [调用日志](logs.md) 页面按后台任务查看。
- `routes/README.md` 和 `tests/README.md` 仍提到 ESPN 等旧内容，与代码不符（本次未改）。

## 历史

- 2026-11-13：接入 BALLDONTLIE 免费赛程。改用 `dates[]` 而不用日期范围，是因为日期范围会把远期比赛一起拉回来（288 场、3 页）。
- 2026-11-14：加近期战绩和 ESPN 伤病（[交接](../handoff/2026-11-14-近期战绩与ESPN伤病接入.md)）；PR #6 审核（[交接](../handoff/2026-11-14-PR6审核与合并准备.md)）。
- 2026-11-14：加整季实力分和 DunkAPI 球队效率。没用 ESPN 批量统计（Disney 条款问题，暂停），也没用 SportsDataverse。
- 2026-11-14：伤病来源换成 DunkAPI（[交接](../handoff/2026-11-14-伤病来源换成DunkAPI.md)），原因是 I-007 和 ESPN 条款未核实；`espn.py` 随后删除。
- 旧文档的目录时间格式与当前代码不符：伤病、整季、球队效率目录精确到微秒；只有赛程精确到秒且用真实当前时间。
