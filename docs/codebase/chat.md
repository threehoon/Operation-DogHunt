# 聊天与提示词｜模块子块

[返回父块](../../CODEBASE.md)

## 预测与正式取舍各自交付（2026-12-21，dev a7cbe93 加工作区）

[聊天提示词](../../backend/app/prompts/chat/README.md)启用 `chat_odds_v18`、`chat_method_v20`、`chat_output_v25`、`chat_agent_v14`。单场预测默认先答每项的一个综合估分及其比赛依据。接近盘口、压线或没有可核实报价时仍交付已有依据的估分。明确问下不下时，正文再答取舍。五列主判与终行正式方向仍按原协议复核。[E-052、E-053](../../backend/app/prompts/chat/eval/eval_cases.md)覆盖这两种提问。

提示词锁检查通过。后端离线测试共收录 1,227 项，跳过 57 项，零失败。真实模型简答待试用。

已部署到本机 Docker 5173。后端镜像 `99082cb3d4b3`、网页镜像 `72715ba160d9`，可用 `before-forecast-main-20261221` 标签回退。运行中的提示词为 `chat_output_v25` 和 Agent 附加块 `chat_agent_v14`，静态指纹 `a9943720e273`。原 PostgreSQL 容器继续运行，版本 `0015`，存储检查通过。

## 单场预测简答（2026-12-21，dev a7cbe93 加工作区）

[提示词](../../backend/app/prompts/chat/README.md)使用 `chat_odds_v17`、`chat_method_v19`、`chat_output_v24` 和 `chat_agent_v13`。单场每个所问玩法给最终取舍、综合估分和一个主因。报价无法使用便保留估分，正式记录为观望。玩法细节按提问展开，五列估分和文末记录协议照旧。短答流程用例见 [E-050、E-051](../../backend/app/prompts/chat/eval/eval_cases.md)。

[prediction.finalize](../../backend/app/services/chat/prediction.py)在过时报价只支持估分时简短说明当前价格无法核实，继续核对方向后再写入正式记录。[service._age_snapshot](../../backend/app/services/chat/service.py)标记资料时效供复核。提示词检查通过。后端离线共收录 1,227 项，跳过 57 项，零失败。真实模型简答待试用。

已部署到本机 Docker 5173。后端镜像 `7116d0bf1754`、网页镜像 `a1ed4696a814`。原 PostgreSQL 容器继续运行，库版本 `0015`，存储检查通过。运行中的提示词指纹为 `2ba6d1c89c18`，附加块为 `chat_agent_v13`。前后端回退镜像都已保留 `before-chat-direct-20261221` 标签。

## 球员样本覆盖与加时核对（2026-12-20，dev a7cbe93 加工作区）

已部署本机 Docker 5173。容器内只读核实美东 12 月 20 日赛程，10 场双方均有前后可比样本。真实问答待验。[试用说明](../handoff/2026-12-20-Docker部署与新版聊天试用.md)

[近况计算](../../backend/app/services/chat/prediction.py)在赛前对照已知赛程和赛季终场。最近十场的日期、对手、主客或比分冲突时不生成该组近况。赛程明确加时且双方比分一致，或截止前可用的 CBS 分节证明与双方终场一致时，逐场日志、去加时汇总和近期回合窗口共用加时标记。保留官方终场总分和原始成绩。加时不估使用率。

单场主判在本地聊天存档另存双方 `player_coverage`，记录近五场覆盖数、入选人数和前后可比人数，固定追问沿用原输入。[回放](../../backend/app/services/strategy_lab/window_review.py) 区分无法核验、无球员、部分覆盖、双方均覆盖五场、双方另有前后可比球员。旧档仅能从球队表确认出现样本时单列。按提示词版本、球员覆盖、窗口、玩法分组，同组每场取最近有效记录。结束于主档但报价采于更早的记录单列 `prior_quote`。用同场赛季估分与盘口核对，另计正式结论。[球员回归](../../backend/tests/test_chat_player_form.py)

## 赛前样本离线核对（2026-12-20，dev a7cbe93 加工作区）

[近期比较](../../backend/app/services/chat/prediction.py) 可向[节奏计算](../../backend/app/services/chat/pace.py)传入回放时已完成的历史快照，传空列表也不会回读当前目录。日常聊天保持原来的最近 32 份候选范围。[离线命令](backend.md) 将实际聊天主判按输出提示词版本、球队表是否列有球员样本和玩法分组，同组每场只保留最新可核实的一条。须有锁定提示词、赛前完整答复、匹配赛程和可还原的当前 FanDuel 报价。正式方向另从答复核对。美东 12 月 6–19 日仅核到 output v19 一场，两个玩法均观望。没有 output v23 带球员样本的有效记录，尚不能评价新版模型表现。未改聊天提示词。

## 同队球员的前后五场（2026-12-20 增量，dev a7cbe93 加工作区）

[球员汇总](../../backend/app/services/chat/player_form.py) 仍按近期选人。球队有同季十场日期不重复的倒序终场时，仅为同队、同编号且同姓名、两段各至少三场有效统计的球员附上 `previous5`。比较第 6–10 场和第 1–5 场，各自列实际日期、场数、场均出手 `fga_pg` 及原有指标。缺旧段、身份冲突或未达门槛时保留可信的近期样本。旧对话缺新增字段可继续显示。

初判、正文与[球队表](../../backend/app/services/chat/evidence.py) 共用样本，实际估分公式不变。sources v17、analyst v13、output v23 要求区分出手量与效率，不推断伤病因果或替代关系。见 [I-031](../../backend/app/prompts/chat/records/issues.md)、[E-048、E-049](../../backend/app/prompts/chat/eval/eval_cases.md) 和[离线测试](../../backend/tests/test_chat_player_form.py)。模拟结果卡在 375 和 1100 像素宽度回放，未试跑真实模型。

## 球员表现与个人样本（2026-12-20 增量，dev a7cbe93 加工作区）

[单场近期对照](../../backend/app/services/chat/prediction.py) 在开赛前用[球员汇总](../../backend/app/services/chat/player_form.py)读取各队最近至多五场终场对应的本机记录，不向前补第六场。按球队与 CBS 球员编号分组，姓名或编号冲突时放弃该球员。按有技术统计的累计分钟取前三，补入样本中累计出手和助攻最多者。逐人附美东日期、个人场数、场均分钟和得分、累计投篮出手、罚球出手、三分命中与出手、助攻与失误。真实命中率按合计得分除以两倍的（出手数 + 0.44 × 罚球出手数），零分母不报比率。只有个人样本内每场都无加时、全队记录有明细、合计 240 分钟且得分对齐才估算使用率。分母按每场全队每分钟的出手、0.44 倍罚球出手和失误之和乘以个人分钟再累加。使用率不代表持球时间。

[聊天服务](../../backend/app/services/chat/service.py) 保留上一场分钟的原口径。盲判和正文共用 `recent_comparison.home/away.player_form`，沿用钉住的快照。[球队表](../../backend/app/services/chat/evidence.py) 用相同样本显示单源统计，不改估分和正式方向。见 [I-030](../../backend/app/prompts/chat/records/issues.md)、[E-046、E-047](../../backend/app/prompts/chat/eval/eval_cases.md) 和[离线测试](../../backend/tests/test_chat_player_form.py)。当前 sources v16、analyst v12、output v22，未做真实模型试跑。

## 打法与关键球员（2026-12-20 增量，dev a7cbe93 加工作区）

[analyst v11](../../backend/app/prompts/chat/modules/analyst/chat_analyst_v11.md) 在首轮核实双向打法和球员职责。[output v21](../../backend/app/prompts/chat/modules/output/chat_output_v21.md) 在完整回答中结合球队特点、可核实的人员影响与近期表现，说明改判依据。[首轮输入](../../backend/app/services/chat/service.py#L518-L541) 沿用现有球队及伤病快照，未增加球员数据源或修改估分算法。两项新增离线回归通过，真实回答待验证。

## 逐场依据（2026-12-20 增量，dev a7cbe93 加工作区）

[chat_output_v20](../../backend/app/prompts/chat/modules/output/chat_output_v20.md) 要求正文引用成对球队数字、具体日期对手比分并解释跨线分歧。[evidence.panel](../../backend/app/services/chat/evidence.py) 从同一 recent_comparison 补近十场和近五场校正得分、失分偏差及实际场数。保留原始估算、正式记录与历史快照。提示锁通过，聊天 211 项通过，后端离线 1136 项、跳过 57 项、0 失败。真实模型 E-040 至 E-043 待验证。

## 聊天估分把握与数据对照（2026-12-20 增量，dev a7cbe93 加工作区）

[evidence.support](../../backend/app/services/chat/evidence.py) 用逐日历史误差比较本场估分分歧。[prediction.review 和 finalize](../../backend/app/services/chat/prediction.py) 给出参考档、复核交付估分及展示数据。[outlook.read](../../backend/app/services/chat/outlook.py) 兼容四列与新增分档依据的五列。聊天输入与工具保留原卡风险，去除固定信心和休息简写。启用 method v18、output v19、analyst v10。原程序 V2、每日预测和正式记录规则保持不变。 [本机部署和离线验证](../handoff/2026-12-20-聊天估分把握与数据对照.md)

## 单场综合预测（2026-12-20，dev a7cbe93 加工作区）

[outlook.read](../../backend/app/services/chat/outlook.py) 读取单场回答里的唯一分差主判和总分主判。主队净胜使用主减客，按原卡赛季、近期交叉、同档对手、快慢节奏与攻防效率等参照的范围核实数值。无报价时，如两队都有至少八场历史，可用近期交叉推演球队，不推出盘口。理由、把握和改判条件由 AI 给出。未按格式交付或数值越界时不会伪造模型结论。

[prediction.finalize](../../backend/app/services/chat/prediction.py) 在交付时逐玩法检查。明确的当前倾向可以与原程序不同，须与主判同侧、同平台同线、同一场，且有效双边报价通过验证。原程序观望、体能差、轮换未知或情景跨线不自动撤销主判。仅存档线时保留条件比较，缺价时只预测比赛，已开赛撤掉主判。旧格式走原有核验。[静态与附加提示词](../../backend/app/prompts/chat/README.md) 和 [DEC-02](../knowledge/decision/独立判断.md) 已同步。真实模型 E-037 至 E-039 待验。

本机已部署。[测试与交接](../handoff/2026-12-20-单场综合预测与盘口判断.md)

## 资料不全时的比赛判断（2026-12-20 增量，dev a7cbe93 加工作区）

[service._build](../../backend/app/services/chat/service.py) 将已保存的球队效率传给 [prediction.recent_comparison](../../backend/app/services/chat/prediction.py)。单场的 pace_window 由 [pace.recent_windows](../../backend/app/services/chat/pace.py) 在后台线程反推，初判与综合回答都可用，随 recent_comparison 在原快照中归档。初判仍然没有报价和程序卡。算法边界见[数据来源](data-sources.md)。

[prediction.review](../../backend/app/services/chat/prediction.py) 按玩法区分 current、saved_only、unpriced 和 archive。旧线保留门槛与基准差，只许条件对照。_pace_test 固定原卡攻防交叉效率，给出达到线的回合数。两队均有近期估算且近期均无加时才试算近期均速下的总分。finalize 交付时重新核对显式观点行与末行，合并相同撤回原因。自由正文由模型生成。提示词见 [I-025](../../backend/app/prompts/chat/records/issues.md) 与 [E-034 到 E-036](../../backend/app/prompts/chat/eval/eval_cases.md)。[本机部署与验证](../handoff/2026-12-20-聊天资料不全时的比赛判断.md)

## 独立分析与正式记录（2026-12-20 增量，dev a7cbe93 加工作区）

[聊天服务](../../backend/app/services/chat/service.py) 的普通与流式两段路径共用 `_independent_input`。初判不提供本轮程序卡、复核结果、平台报价、盘口走势、旧预测或助手消息，保留用户原话和知识条目，用户自述仍可能含价格。第二段接收原卡与备忘录，解释分歧。Agent 与推演降级走单段。未新增付费调用步骤。

[聊天复核](../../backend/app/services/chat/prediction.py) 的 `recent_comparison` 仅在单场构造，取开赛前保存的当季终场含加时，按美东比赛日之前的比分逐日调用 Fit，比较近五、近十和同主客身份表现。快照可能包含早期比分的后续更正。重算不改卡。按玩法用 `view_allowed` 区分个人判断与正式记录。跨线允许有依据的个人判断，正式记录观望。失效时复核不采纳该线观点，正文仍由模型生成。明确个人观点和最终方向冲突时撤回正式倾向。

[提示词版本](../../backend/app/prompts/chat/README.md) 变更见 I-024、E-032、E-033。知识库 ANA-01、04、06、PRE-02、DEC-02 更新到 0.3，同样供既有知识库调用者读取。已在本机部署，验证见[交接](../handoff/2026-12-20-聊天独立分析与盘口判断.md)。

## 个人版验收修复（2026-12-20 增量，dev a7cbe93 加工作区）

[conversation](../../backend/app/services/forecast/conversation.py) 的 chat-intent-v2 识别“这场谁更占优”等问题。explicit-lines-v5 支持列表符号、全角正负号等格式，只有唯一场次、未指定平台时才使用该玩法卡片平台。旧解析版本继续用于重放。[prediction.finalize](../../backend/app/services/chat/prediction.py) 同步核对列表记录行。客户端对话过长时摘录早期约束并保留禁联网要求，不额外调用模型。 [验证与限制](../handoff/2026-12-20-个人版验收修复.md)

## 本场官方表优先（2026-12-17 增量，`dc63753` 加工作区）

[聊天服务](../../backend/app/services/chat/service.py) 的 `_build` 先用赛程和战绩构造 `_pregame_checks` 输入，实时结果与已保存报告选同场且发布时间较新者，再读必要的备用资料。双方已提交不读备用名单。`injury_context` 分开 `events` 当场行、`previous_reports` 前一日其他场次、`previous_boxes` 实际出场和 `backup` 线索。未交表时 `web_fact` 由模型按问题和现有预算补查。用户要求不联网时只读本地，对话钉住后不换资料。提示词见 [I-022、I-023](../../backend/app/prompts/chat/records/issues.md) 和[回归问题 E-030、E-031](../../backend/app/prompts/chat/eval/eval_cases.md)。

专项 `unittest` 353 项通过。验证范围、命令、全量遗留问题和实测见[无 DunkAPI 测试](../handoff/2026-12-17-NBA官方伤病优先与无DunkAPI实测.md)。

## 逐场证据和战绩识别（2026-12-17 增量，`dc63753` 加工作区）

[聊天服务](../../backend/app/services/chat/service.py) 的 `_pregame_checks` 在 `_build` 创建首轮资料时检查所选单场、开赛时间、问题、联网配置和离线要求。推演或 Agent 模式下将逐场信息独立附到 `injuries.official_report` 和 `previous_boxes`，沿用同一对话已固定的资料时不再读取。`_finish` 调用 [prediction.finalize](../../backend/app/services/chat/prediction.py) 核对末行和缺失的“仅单源”说明。普通回复、逐字回复及存档应一致。

[伤病与轮换](../knowledge/analysis/伤病与轮换.md) ANA-02 v0.4、[证据与数据缺口](../knowledge/data/赛前证据与数据缺口.md) DAT-01 v0.6 规定当场提交状态与上一场正分钟的边界。[伤病因素](../../backend/app/services/match_analysis/factors.py) 将上一场前已列缺阵与实际出场分开。不改分差、总分或历史卡片。新提示词见 [I-021](../../backend/app/prompts/chat/records/issues.md) 和 [E-027 至 E-029](../../backend/app/prompts/chat/eval/eval_cases.md)。

已实现，部署本机 Docker。2026-12-17 后端专项 `unittest` 323 项通过。完整命令、全量测试的 7 项遗留失败及实测边界见[核对记录](../handoff/2026-12-17-官方伤病与出场核对实测.md)。

## 独立知识判断（2026-12-15，工作区隔离实验）

在 `backend/` 下执行 `python -m app.services.knowledge`，参数见[实验说明](../knowledge/预测系统接入约定.md)。[命令入口](../../backend/app/services/knowledge/__main__.py)默认只预览，`--replay` 仅离线，`--run-model` 才使用当前模型，可能收费。[选文](../../backend/app/services/knowledge/catalog.py)按玩法和显式专题加载 `independent_routes`，限 2 万正文字符，保留各篇版本和原字节摘要，排除解释决策卡和赛后材料。[事实投影](../../backend/app/services/knowledge/facts.py)复用策略实验室来源校验和 `build_payload`，使用单时点、单玩法有效报价；[实验](../../backend/app/services/knowledge/experiment.py)只发送事实白名单和方法，独立结论需核验同场、平台、方向和原文，再与同输入 V2 比较。独立实验不写日常聊天、战绩、实验室账本；未部署、未请求真实模型。日常聊天另行注入知识库赛前方法条目，见下节。

[目录测试](../../backend/tests/test_knowledge_catalog.py)和[实验测试](../../backend/tests/test_knowledge_experiment.py)覆盖路线、篡改、传入新版方法、对照隔离、过期和错场。模型回包用替身，不能据此判断命中率。

## 赛前方向复核（2026-12-17，本机 Docker 已部署）

[改动前的同场基线](../handoff/2026-12-17-Docker部署与独行侠76人实测.md)。`gpt-6.2-sol` 同场两轮主动放弃两个方向。第一次推演中转连接失败后直接回答，正文的加粗小标题致 `public_decisions` 将末行视为重复。第二次推演完成，归档正确识别观望。Tavily 在两次问答中共触发 8 次搜索，40 条次全部被筛掉。本场没有验证到外部摘要参与判断，未证明命中率提升。

[聊天服务](../../backend/app/services/chat/service.py) 在 `_build` 调用 [prediction.review](../../backend/app/services/chat/prediction.py)，逐场将美东比赛日、待核问题、门槛、差距、最不利走势和不能选边的原因放入 `<prediction_review>`。先按球队证据估分，再对同一平台。分差按主队净胜分计算，客队倾向的盘口不再反号。`candidate` 是待核的数值方向，未解决的关键反例仍应放弃该项。网页不改原始 V2 数字。

普通与流式单场回复在交付时调用 `prediction.finalize`。沿用 `_fresh_quote` 核对报价与快照时间，缺价、无估计、缺情景、触线或越线、过时、开赛都不能给出该项方向。按 [公开结论解析](../../backend/app/services/forecast/conversation.py) 对照平台、数值、方向和等级，冲突时解释原因并收回该项。`RecordBuffer` 暂存可能的记录行，交付后显示、聊天记录和正常完成的归档共用复核文本。自由正文、代码示例、多场及未量化的人事争议仍靠提示约束。原卡、独立实验、手工注单与正式发布不变。

[受限检索](data-sources.md) 在发送前校验日期，返回后筛摘要。日期匹配只是候选，赛前时点、对手、球员、两家独立原报及语义冲突仍需模型核实。[预测归档](backend.md) 新增知识库和后台推演版本标记。[验收及限制](../handoff/2026-12-17-知识库与联网预测复核.md) 含可复现的离线对照。

## 日常聊天知识库注入（2026-12-17，本机 Docker 已部署）

[聊天知识库加载](../../backend/app/services/chat/knowledge.py)的 `load_chat_knowledge` 从 `docs/knowledge/` 读取 `load_route` 的赛前路线：合计两种玩法、全部四个分析专题并去重，保留 PRE-01、PRE-02 与最后的 DEC-02，共 14 篇、11098 字（不含 DEC-01、REV-01、CAS-01 等解释/复盘/案例），摘要前 12 位为 `910000484f77`。每次聊天在静态提示词后、长期记忆与快照前注入 `<knowledge_base ids="…" sha256="…">` 正文；模型提示带全文，存档 `instructions` 只保留同款自闭合标记与 `summary.knowledge` 元数据，`chat.context` 日志记录篇数与指纹。知识库文件缺失或条目有误时在调用模型前按 503 失败（`聊天知识库条目有误，请检查知识库文件后重启后端。`），不退回无知识文本的旧提示词。静态提示词的 `knowledge` 模块（当前为 `chat_knowledge_v3`）仍是六模块规则摘要；[后端镜像](../../deploy/backend.Dockerfile)会复制 `docs/knowledge/`，`.dockerignore` 只放行该目录。知识库草稿由此进入日常聊天分析口径，容器使用新条目需要重建后端镜像。启用聊天预测归档时记录最终公开结论。

[聊天知识库测试](../../backend/tests/test_chat_knowledge.py)覆盖条目范围、两种模式存档、损坏 503、普通和流式复核。2026-12-16 旧版 本机容器内加载 14 篇，真实模型 `gpt-6.2-sol` 单次请求返回伤病判断、缺项和最强反证的资料不足结论，存档确认注入与脱敏一致。

## 分析卡只读报告（2026-12-15，本机 Docker 已部署）

2026-12-16 起，日常聊天回答顶部改用 [ResultCard](../../frontend/src/components/chat/ResultCard.vue) 展示结果卡（倾向、盘口、估计与盘口差值），原 [AnalysisCards](../../frontend/src/components/chat/AnalysisCards.vue) 只保留给[调用日志](logs.md)存档展示。有编号的 V2 卡按事件和轮次读取[分析师报告](analyst.md)：聊天结果卡在「查看分析依据」折叠中展开，存档分析卡同款；找不到、出现冲突或接口失败时保留原卡。不重新解析为新推荐，不追加消息，不变更提示词。无编号旧卡保持原样。存档仅在存档与当前选中的调用编号一致时传入编号。日常存档只有 V1，V2 入口使用隔离重放核对，未发送新模型请求。

## 聊天判断归档（2026-12-14，本机已启用）

[聊天服务](../../backend/app/services/chat/service.py)在流式和普通请求结束时检查 `DOGHUNT_FORECAST_ARCHIVE`，代码默认关，本机日常版已开启。[对话适配](../../backend/app/services/forecast/conversation.py)将比赛快照、公开回答、版本及获准的经验编号与批准摘要交给[预测档案](../../backend/app/services/forecast/archive.py)，不保存内部推理或记忆上下文。`explicit-lines-v4`（旧档保留 `explicit-lines-v3`）支持单场先解释、末尾按玩法明确最终判断。解释、假设、赛后与中断不计为赛前推荐。撤销、最终观望和含糊的更新不能把旧方向带回最终成绩。程序和模型单独记录。方向必须与选中平台的双边分值和有效赔率一致，报价截至锁定不超过 15 分钟。时间或场次冲突保留原回答并提示人工核对。离线替身及真实 PostgreSQL 验证通过，未测试真实模型遵循率。

## 策略研究交接（2026-12-14，`6ebf937` 加工作区）

[采样](../../backend/app/services/strategy_lab/capture.py)保留原美东 12 月 14 日协议。新批次和日常三档使用经核对的历史报价，缺历史时只将无法核实的倾向标为资料不足，并留存原依据。两种玩法的当期双边报价仍须有效。[历史对照](../../backend/app/services/strategy_lab/diagnostics.py)仅对固定 r4 批次（旧 r3/r2 文件保留）和已知旧版写入器摘要重算，核对预测及报告。使用 `summary.report()` 复验，普通批次重放仍严格检查版本。

[复验证据](../../backend/app/services/strategy_lab/review_evidence.py)按美东日、主客队及别名去重，核对假设登记后的至少 120 场、12 天和完整整日副本。复验、批准及引用时重算主时点、终场与证据摘要。轮换否决另外核对至少 40 个胜负方向、原赔率净值和反例。资料缺失、更正、摘要变化或撤回会停止新引用。自由表述的结论仍需独立人员确认。`python -m app.services.strategy_lab.review_evidence validation.json` 只生成 `result_ref`，轮换否决加 `--rotation-veto`。当前仅开手动送审。

[publication.audit](../../backend/app/services/strategy_lab/publication.py) 从独立目录只读校验四档计划、登记源、额度日志、锁定时点、赛程和盘口原件，重算预测并对照比分、有效结算版本和日报。提供各玩法六对时点的共同比赛 ID 和 MAE。`--require-final` 拒绝缺证、未完成或范围未知的批次；不修改采集器或数据库。`research.live_rows` 只从通过核验的日期抽取主档，缺失留在分母。`run` 校验时段、重复比赛、每候选训练共同样本与选型时钟；未见期明细到期且冻结匹配后才输出。[review.read_status](../../backend/app/services/strategy_lab/review.py) 可按假设编号只读回放提议、复验、批准和撤回；缺库或非法事件拒绝采信。漏采不计作轮换完整反例。重算提议摘要也必须通过样本量、对阵、可推翻条件及资料时间检查。每次追加也在写锁内重验该假设的完整历史。样本的美东比赛日不得早于赛前观察日或晚于审核当日。[summary.report](../../backend/app/services/strategy_lab/summary.py) 仅复算指定 r4 冻结批次和已核验的前瞻整日，分玩法返回逐场历史对照、预登记进度和取舍，不提供未见期逐场数据。[经验发布](../../backend/app/services/strategy_lab/experience.py)仅在记忆开启且指定审核簿、发布名单、FanDuel 选场和单一玩法时读取。每轮校验完整审核历史、批准摘要与有效期，撤回或错误停用，正文不复制进长期库。产品提议用 `Journal.propose_existing`，只打开已有审核簿，在同一写锁下重放全簿并按原始证据摘要去重。手工 `forecast_` 候选的独立复验材料必须以布尔字段 `rotation_veto` 说明是否涉及轮换否决。涉及时沿用至少 40 个已结算方向的门槛。[版本演练](../../backend/app/services/strategy_lab/releases.py)只记录隔离版本变更，审批绑定算法、玩法、把握、模型、提示词和报告摘要，不能向聊天或正式策略发布。`test_lab*.py` 离线 142 项通过，含未缩小样本门槛的合成测试；真实日仍在采样。详见[实验室进度](../plans/2026-12-13-预测策略实验室与迭代执行文档.md)。

## 长期记忆召回（2026-12-11）

Docker 默认开启记忆读取，聊天归档的顶层 memory_ids 记录实际注入的编号，memory_recall_ms 记录耗时。Docker 最多等 3 秒检索。隔离网页使用真实模型时，归档 6f57f4fca94d 的首位编号与预期相同，211 毫秒完成检索，页面复制的回复与归档一致。自动抽取默认关闭。 [本机存储与验证](storage.md)

| 项目 | 当前记录 |
| --- | --- |
| 模块标识 | chat |
| 核对日期 | 2026-12-17 增量核对知识、检索和方向复核（`dc63753` 加工作区）。2026-12-16 晚增量核对联网搜索准确性优化（`chat_analyst_v3` 1638 字；检索查询纪律与短查询上限、结果 A→B→C 排序与空摘要丢弃、非法参数不耗额度、失败检索日志与 `sources`/`rejected` 元数据、推演 transcript 预算 24000 字符）；同日早些时候核对回答准确度四项优化（`chat_odds_v14`、`chat_method_v13`、`chat_output_v14`，静态 6214 字；分析卡 `disclosures` 必披露清单、后台取数失败/赛程回退/伤病口径、知识库引用）；同日早先增量核对后台推演自主联网（`chat_analyst_v2`、`chat_agent_v6`、`chat_output_v13`、`chat_sources_v9`，静态 4847 字）、`service.py` 的联网工具循环与 `integrations/websearch.py` 七类检索及真实模型单场核对；同日早先核对两段式后台推演（`chat_analyst_v1`、`chat_method_v12`、`chat_output_v12`）与前端等待提示/模型状态，基准 `dc63753` 加工作区改动；同日早先核对回答改版（六模块提示词 + agent 附加块）、结果卡与依据折叠、知识库注入日常聊天；此前 2026-12-16（`chat_knowledge_v1` 静态模块）、2026-12-11（Docker 与长期记忆，`c5bba25`）、2026-12-02（提示词改版、P4 并发与用量面板、Agent 模式）、2026-12-01（模型选择、分析卡序列化与提示词，`a30623e`）、2026-11-18（P5 可选召回、提示注入与存档）；其余沿用 2026-11-15 |
| 核对范围 | 2026-12-17 核对 `chat/prediction.py`、`service.py`、`tools.py`、`websearch.py`、`forecast/conversation.py`、`archive.py`、六个提示词文件和知识库。2026-12-16 联网搜索准确性优化：`integrations/websearch.py` 的 `GRADE_ORDER`、`NOTE`、`_grade_rows`（domain、空摘要丢弃）、`search` 排序与 `_log_failure`；`services/chat/tools.py` 的 `MAX_WEB_QUERY_CHARS`、`normalize_web`、`SPECS` 的必填参数与描述；`services/chat/service.py` 的 `_run_web_calls`（返回 rejected、非法调用不扣额度）、`_analyst_memo`（`rejected`/`sources` 元数据）与 `chat.analyst.web` 日志；`services/chat/agent.py` 的 `TRANSCRIPT_BUDGET_CHARS`（24000）与 `_plan_stream` 参数校验；提示词 `chat_analyst_v3`、锁文件/CHANGELOG/issues（I-019）/eval_cases（E-024）/README；测试 `test_chat_web.py`。2026-12-16 回答准确度四项优化：`match_analysis/__init__.py` 的 `_disclosures` 与 `card.disclosures`（赛程/伤病/盘口过期/后台取数失败/已开赛通报）、`factors.py` 的赛程整季回退只作参照、`context/payload.py` 与 `schemas/odds.py` 的 `extras` 传递、`odds/board.py` 的 `extras-status.json`、`odds/schedule.py` 的 `_season_rest`、`integrations/balldontlie.py` 429 有限重试；提示词 `chat_odds_v14`、`chat_method_v13`、`chat_output_v14` 与锁文件/CHANGELOG/issues（I-017、I-018 状态）/eval_cases（E-022、E-023）/README；知识库 `判断等级与反证.md`、`伤病与轮换.md`、`赛前证据与数据缺口.md`；测试 `test_chat.py`、`test_match_analysis.py`、`test_odds.py`、`test_logs.py`。2026-12-16 后台推演自主联网：核对 `service.py` 的 `_analyst_memo`、`_run_web_calls`、`_apply_analyst`、`AnalystResult` 与联网预算/超时/降级，`tools.py` 的 `WEB_KINDS` 七类，`integrations/websearch.py` 的 `GRADE_B` 媒体与统计域名分级，`config.py` 的 `chat_analyst_max_web_calls`（默认 4）、`chat_analyst_max_web_rounds`（默认 2）、`chat_analyst_timeout_seconds`（默认 120，与 `model_timeout_seconds` 取小）；同步锁文件、CHANGELOG、issues（I-016）、eval_cases（E-021）、README、`.env.example`，核对 `tests/test_chat_web.py`、`test_chat.py` 新增路由隐匿用例。2026-12-16 两段式后台推演：`service.py` 的 `_analyst_memo`、`_analyst_instructions`、`_with_analyst_memo`、`_merge_usage` 与流式/非流式分支，`config.py` 的 `chat_analyst_pass`（默认开），`schemas/chat.py` 的 `ModelStatus.analyst_pass` 与对话用量合并，`prompt/__init__.py` 的 `ADDONS=("analyst","agent")`、`analyst_prompt()` 与锁文件 `chat_method_v12`、`chat_output_v12`、`chat_analyst_v1`；同步 README、CHANGELOG、issues（I-015）、eval_cases（E-019、E-020）；核对 `tests/test_chat.py`、`test_chat_session.py`、`test_logs.py`；前端核对 `api/chat.ts`、`types/api.ts`、`ChatWaiting.vue`、`ChatView.vue` 的等待上限与提示。同日回答改版：新增 role_v3、sources_v8、method_v11、knowledge_v2、output_v11、agent_v5，核对 `ChatTurn.vue`、`ResultCard.vue`、`decisions.ts`、`AnalysisCards.vue`（仅存档用）与分析依据折叠。2026-12-02 新增 `tools.py`、`agent.py`、`session.py`、`ChatRequest.session_id` 与 `service.py` 的两条入口分支；`services/chat`（service、context、prompt 包）、`prompts/chat`（modules、records、eval、锁文件）、`services/match_analysis`、`/chat` 与 `/chat/stream` 路由、相关测试；前端只核对了分析卡的读取入口 |
| 实现状态 | 已实现：日常聊天每次注入知识库 14 篇赛前方法条目（11098 字，不含复盘/案例），加载失败按 503 返回；两段式分析默认开启（`DOGHUNT_CHAT_ANALYST_PASS`，默认 true）：有分析卡且非 Agent 模式时，先用静态提示词加 `chat_analyst_v6` 附加块做一次后台推演，只产出内部备忘录；推演联网前会归一化 `web_fact` 参数（`kind` 必填、查询需单个有效日期，折叠空白且最多 160 字符），参数不合格不消耗联网额度并记入 `rejected`；只保留日期初筛通过的 A/B 摘要，优先不同发布方，`note` 要求第二条不同域名独立来源并只采信摘要正文中日期/对象/比赛对得上的内容；失败检索写 `web.search` 警告日志，存档 `summary.analyst.web` 增加 `searches[].sources`（域名、标题、链接、等级）与 `rejected`，推演工具结果预算 24000 字符；配置了检索（Tavily/Brave）时，推演阶段可自主调用 `web_fact` 做最多 4 次、2 轮工具请求的后台联网核查（超时上限 120 秒并与模型单次超时取小），检索结果只进入内部推演、不发前端也不写进最终回答，检索失败或超时保留已有信息继续；再把备忘录注入最终回答提示词；推演失败或空白时退回单段直接回答，用量合并计入最终回答并包含检索轮 token，存档 `summary.analyst` 记状态、耗时、是否降级、联网次数与检索轮数；Agent 模式（默认关闭，`DOGHUNT_CHAT_AGENT_MODE`）先让模型调 9 个只读工具取数再做答（`web_fact` 可联网，Agent 结构与预算未改），关闭时保持单次调用；聊天每次只读已保存数据（联网仅通过受限 `web_fact`），服务端先算分析卡，模型解释分析卡；并发按会话分开（同一对话一次一条、不同对话并行，匿名请求不占名额）；可选记忆读取和聊天后自动抽取均默认关闭；打开抽取后，只有正常完成的聊天才排队，独立于聊天并发锁；抽取可能另计模型费用 |
| 验证程度 | 2026-12-17 工作区离线专项 300 项通过，历史对照报告核验仍失败。新版已部署并完成两次同场实测，见上文。以下为旧版记录。离线专项：`test_chat*.py`（含 test_chat.py 62 项）174 项、`test_logs.py` 20 项、`test_match_analysis.py`、`test_odds.py` 通过（2026-12-16 联网搜索优化后复跑；`prompt check` 通过，`test_chat_web.py` 30 项；此前回答准确度优化后复跑），全量后端 974 项中 7 项既有无关 fixture 失败（analyst_api/lab_summary/forecast_evolution，见验证记录），前端 `npm run type-check`、生产构建、组件导入与焦点样式检查通过；真实模型 `gpt-6.2-sol` 后台联网单场试跑（马刺@骑士，平移时间，仅验证表达与链路）：自主检索 1 次、推演 32.2 秒、总耗时 50.5 秒、输入 50643 / 输出 2027 token、备忘录 1226 字，回答含观点、机制、条件假设与预想比分且未泄露检索过程/来源/链接，检索内容用于轮换/状态判断。2026-12-16 两场 A/B（旧单段 vs 新两段）：新版 924/912 字、旧版 661/645 字；新版未出现禁用后台术语，机制、条件假设与预想过程明显更完整，但单场数字引用约 20 处（旧版 6/9 处）；耗时约 36/40 秒（旧 15/17 秒），输入 token 约 3.1 万（旧 1.4 万）。试跑均沿用或平移本地快照，只用于表达对比，不是真实投注建议。2026-12-16 本机 Docker 真实模型 `gpt-6.2-sol` 单次验证了知识库方法影响；此前真实模型回归为 2026-12-02 带联网工具与追问的两轮试跑记录；来源标注改版后回归用例 E-016 尚未跑真实模型 |

## 负责什么

聊天将保存的快照交给赛前模型做独立预测，分析卡先于文字送达。模型解释推导并检查反证，新增事实可让它在文字中撤销倾向，但不能把观望升级；数值与历史统计依据服务端原卡。

边界：
- 预测数值仅读取[已保存快照](data-sources.md)；配置检索后，两段式后台推演（默认）或开启 Agent 时可用 `web_fact` 补查近期状态、新闻、数据统计等时效事实，网页摘要不自动改写数值，也不出现在用户可见回答或事件流中。
- 与 `services/analysis`（[功能块框架](blocks.md)）无关，两者互不调用。
- 模型请求本身在 [backend.md](backend.md) 的 `integrations/llm.py`。

## 到哪里找实现

| 源码或配置 | 入口或关键符号 | 用途 |
| --- | --- | --- |
| [routes/chat.py](../../backend/app/api/routes/chat.py) | `POST /chat`、`POST /chat/stream`、`GET /chat/usage`、`ClosingStreamingResponse` | 普通回复、流式回复、用量面板与断连清理。每次请求独立读取生效的聊天模型，切换后从下一次请求采用新模型 |
| [service.py](../../backend/app/services/chat/service.py) | `busy`、`_build`、`_pin_for`、`_keep`、`chat`、`_chat_under_lock`、`prepare_stream`、`_analyst_memo`、`_analyst_memo_plain`、`_analyst_turn`、`_run_web_calls`、`_apply_analyst`、`AnalystResult`、`_analyst_instructions`、`_with_analyst_memo`、`_with_research`、`_web_ready`、`_merge_usage`、`_finish`、`_with_meta` | 组装资料、会话钉住、两段式后台推演（无检索/离线走单次模型；有检索走最多 2 轮 `request_json` 工具循环，可自主调用 `web_fact`，失败/超时降级单段或带着已取回资料继续）、调用模型、发事件（含 `tool` 与带元信息的 `done`）、写存档；`meta` 记耗时、首字延迟、轮次与工具调用，`summary.analyst` 记推演状态、耗时与 `web`（used/rounds/stopped/searches），用量合并两段 token |
| [tools.py](../../backend/app/services/chat/tools.py) | `SPECS`、`specs`、`web_specs`、`run`、`web`、`normalize_web`、`MAX_WEB_QUERY_CHARS`、`WEB_TOOL`、`WEB_KINDS`、`transcript`、`MAX_RESULT_CHARS` | Agent 模式的 9 个只读工具；除 `web_fact` 外只读本轮快照，回测只允许 `data/` 内路径；`web_fact` 查七类时效事实（伤病/首发/交易/赛程/近期状态/新闻/数据统计）、结果带来源等级，也供后台推演阶段使用；`normalize_web` 将 kind 归一化并校验必填，query 折叠空白、最短 4 字符、最长 160 字符（建议不超过 100 字符），参数不合格直接报错且不调外部 |
| [agent.py](../../backend/app/services/chat/agent.py) | `plan`、`answer`、`answer_stream`、`Outcome`、`rules`、`version`、`_addon` | 决策轮（非流式换工具调用）与回答轮（流式），工具结果拼进提示；单轮工具额度默认 10 次（9 个工具各取一次还有余量），联网另受 `chat_agent_max_web_calls`（默认 3）限制，超出直接回「联网次数已用完」，`web_fact` 参数非法或用户要求离线时不扣联网额度，工具结果预算 `TRANSCRIPT_BUDGET_CHARS` 为 24000 字符，模型轮次默认 5 轮（含作答轮，即 4 次决策），轮次用完与额度用完在日志里分开记；工具规则从版本锁的 `agent` 附加块读取，缺失或未登记按 503 报错，不退回内置文本 |
| [gate.py](../../backend/app/services/chat/gate.py) | `Gates`、`Busy`、`gates`、`key_of`、`BUSY_MESSAGE` | 按会话编号加锁：同一会话的第二条请求直接 429、不排队，不同会话并行；匿名请求不占锁 |
| [usage.py](../../backend/app/services/chat/usage.py) | `report`、`WINDOW` | 只读 `data/traces`，统计最近 50 次完成的回答：平均/最慢耗时、首字延迟、token、工具次数，配置了价格时折算成本 |
| [session.py](../../backend/app/services/chat/session.py) | `Pin`、`Sessions`、`store`、`pin_from`、`block`、`fingerprint` | 会话表：钉住本轮快照，追问时复用同一份并要求先说明改了哪一条；只钉已选场的对话，`turns` 是已交付回答的轮数，取消选场顺手作废旧会话 |
| [knowledge.py](../../backend/app/services/chat/knowledge.py) | `load_chat_knowledge`、`DEFAULT_ROOT` | 合并两种玩法和四个分析专题的赛前条目为 14 篇，注入聊天并返回 ids、versions、sha256、chars；排除解释决策卡与复盘案例 |
| [context/payload.py](../../backend/app/services/chat/context/payload.py) | `build_payload`、`odds_context`、`_trim`、`DETAIL_EVENT_LIMIT` | 选比赛、裁剪报价、拼各来源段落、调用分析卡 |
| [context/teams.py](../../backend/app/services/chat/context/teams.py) | `find_focus`、`Focus`、`TEAM_ALIASES`、`TEAM_ABBR`、`STAR_PLAYERS` | 从问题里认球队、缩写和球员，决定看哪几场 |
| [prompt/\_\_init\_\_.py](../../backend/app/services/chat/prompt/__init__.py) | `static_prompt`、`analyst_prompt`、`agent_prompt`、`addon`、`check`、`build`、`update_lock` | 读取并核对提示词模块，维护锁文件；静态六模块之外还有可选附加块（`analyst`、`agent`），单独取版本、不并入静态哈希 |
| [prompt/\_\_main\_\_.py](../../backend/app/services/chat/prompt/__main__.py) | `python -m app.services.chat.prompt check \| lock` | 命令行自检和更新锁文件 |
| [prompts/chat/](../../backend/app/prompts/chat/README.md) | `modules/`、`records/`、`eval/`、[versions.lock.json](../../backend/app/prompts/chat/versions.lock.json) | 提示词正文、改版记录、测试用例和锁文件 |
| [match_analysis/\_\_init\_\_.py](../../backend/app/services/match_analysis/__init__.py) | `analyze`、`analyze_event` | 每场比赛算一张分析卡 |
| [card.py](../../backend/app/services/match_analysis/card.py) | `Card`、`Factor`、`Lean`、`RANK_*`、`CARD_VERSION` | 分析卡结构和依据排序 |
| [factors.py](../../backend/app/services/match_analysis/factors.py) | `strength`、`pace`、`rest`、`injury`、`movement`、`price` | 各项依据和阈值 |
| [forecast.py](../../backend/app/services/match_analysis/forecast.py)、[decision.py](../../backend/app/services/match_analysis/decision.py)、[replay.py](../../backend/app/services/match_analysis/replay.py) | `fit`、`matchup`、`decide`、`report` | V2 比分、压力测试与重放；压力测试跨线只披露、不参与否决；旧 lean.py 不再参与实时决策 |
| [rotation.py](../../backend/app/services/match_analysis/rotation.py) | `ROTATION_MINUTES`、`season_minutes`、`is_minor` | 轮换待核分级：赛季场均不足 20 分钟的角色球员不阻断，另在 disclosures 披露 |
| [strategy_lab/batch.py](../../backend/app/services/strategy_lab/batch.py) | `collect`、`freeze`、`replay` | 独立研究入口，不被聊天调用。固定归档中赛前已完成回答的来源，重算 V2 原卡；赛果在预测之后配对。旧 `match_analysis.replay` 仍按请求开始时刻跑活动归档，实验批次按回答完成时刻回放，不把推演当成当时展示过的 V2。验收见[执行文档](../plans/2026-12-13-预测策略实验室与迭代执行文档.md)。 |
| [labels.py](../../backend/app/services/strategy_lab/labels.py)、[diagnostics.py](../../backend/app/services/strategy_lab/diagnostics.py) | `freeze_labels`、`inspect` | 前者按美东比赛日和有序主客队冻结独立终场版本；后者将固定 V2 卡中的理由分组，按场和玩法统计出现、唯一与组合。均不读写注单与试点账本。 |
| [ablation.py](../../backend/app/services/strategy_lab/ablation.py)、[report.py](../../backend/app/services/strategy_lab/report.py)、[报表模板](../../backend/app/services/strategy_lab/report_view.html) | `simulate`、`views`、`export` | 校验指定的冻结批次，分玩法比较市场、V1 和 V2 的同场误差。离线 HTML 仅展示选定字段，单项解除限制的模拟结果单列，导出拒绝覆盖已有文件。 |
| [sampling.py](../../backend/app/services/strategy_lab/sampling.py)、[sandbox.py](../../backend/app/services/strategy_lab/sandbox.py)、[capture.py](../../backend/app/services/strategy_lab/capture.py) | `plan`、`Sandbox.register/tick/history`、`build_capture` | 由本地赛程列清单和预算。演练由注入的时钟和数据驱动，临时 SQLite 留存各版赛程、四档状态、双边报价、资料时点和 V2 原卡。没有历史盘口时，可能给出方向的判断暂缓锁定。改期后若新版本采到与旧版本已锁槽相同的盘口字节，记 `missing/board_reused_after_reschedule`，不再当成新预测。无常驻任务、外部取数或正式库写入。 |
| [settle.py](../../backend/app/services/strategy_lab/settle.py)、[day.py](../../backend/app/services/strategy_lab/day.py) | `evaluate`、`Settler.apply/read`、`report`、`compare` | 结算只读已锁预测与本地比分：未开赛或进行中记 `pending`，延期/取消记 `void`，非方向性判断记 `no_decision`，只有终场才用 `report.verdict` 评分。重复结算不新增样本，比分订正追加 `revision` 并保留旧结果，预测改变直接报错；只写自有 `settlements` 表，不碰注单与试点账本。全日报告按计划里的应采时点对照沙箱实际状态，列出应采、已采、漏采、过期、待结算与旧版本额外槽，并给出同场各时点的估计差。两者均为离线函数与隔离库，不做外部取数。 |
| [v3.py](../../backend/app/services/strategy_lab/v3.py)、[research.py](../../backend/app/services/strategy_lab/research.py) | `features`、`archive_rows`、`live_rows`、`run` | 总分和让分使用独立研究指标。V3-A 从回合数与攻防效率估双方得分。B/C/D 分别检验对位、轮换和体能赛制；特征缺失按场保留。固定批次只用于诊断；拟合、选型和未见测试使用按美东日期预注册的前瞻窗口。保留 V2，实验命令不修改聊天或提示词。 |
| [review.py](../../backend/app/services/strategy_lab/review.py) | `draft`、`Journal` | AI 复盘输出候选假设、比赛时点、反例和推翻条件；本地 SQLite 逐次追加提议、独立复核、人工批准及撤回。聊天没有从这份表中读经验的入口。 |
| [lab_real_sampler.py](../../scripts/lab_real_sampler.py)、[lab_real_day.py](../../scripts/lab_real_day.py) | 单日采样与只读报告 CLI | 在授权额度内复用已有盘口和赛程客户端，使用完整日期清单、固定窗口、私有临时目录和独立结算。只读本地伤病、整季快照和球队效率。12-14 美东比赛日 11 场已登记，等待终场报告。 |
| [cache.py](../../backend/app/services/match_analysis/cache.py) | `MAX_CARDS`、`clear` | 进程内分析卡缓存 |
| [test_chat.py](../../backend/tests/test_chat.py) / [test_match_analysis.py](../../backend/tests/test_match_analysis.py) / [test_chat_agent.py](../../backend/tests/test_chat_agent.py) / [test_chat_session.py](../../backend/tests/test_chat_session.py) / [test_chat_usage.py](../../backend/tests/test_chat_usage.py) / [test_chat_knowledge.py](../../backend/tests/test_chat_knowledge.py) / [test_chat_web.py](../../backend/tests/test_chat_web.py) | 62 项 / 42 项 / 44 项 / 20 项 / 10 项 / 3 项 / 30 项 | 离线测试（`test_chat.py` 含两段式推演、降级、用量合并、提示词锁附加块校验与后台联网事件隐匿；`test_chat_web.py` 含后台推演自主联网、预算/轮次/超时、非法参数与离线不扣额度、结果排序/空摘要丢弃、失败日志与 Key 脱敏、`sources`/`rejected` 元数据、推演 transcript 四结果保留、非 `web_fact` 拒绝、结果注入与域名分级） |

## 输入、输出和依赖

- 输入：`ChatRequest`（字段限制见 [backend.md](backend.md)）；可选 `selection`（`event_id`、`bookmaker_key`），由比赛页选场带入；可选 `session_id`（8–64 位 `[A-Za-z0-9._:-]`），由前端按对话生成，用于钉住快照（只在已选场时生效：未选场的快照按问题里的球队裁剪过，换队追问必须重新取数）。
- 读取的文件：最新盘口快照和历史快照、赛程、伤病、整季比分、球队效率，全部通过 `asyncio.to_thread` 读取；盘口状态不是 available 时只读盘口。
- 输出：`/chat` 返回 `ChatResponse(reply, model, usage, elapsed_ms, first_token_ms, rounds, tools)`；`/chat/stream` 返回 SSE 事件流（`analysis` / `tool` / `delta` / `done` / `error`）；`/chat/usage` 返回用量面板数据；每次请求写一份聊天存档（含 `meta`，见 [调用日志](logs.md)）。
- 记忆查询取最后一条问题和前两条各至多 200 字（可配）；选场时只召回该场及全局记忆，语义故障保留独立的固定偏好。见 [存储子块](storage.md)。
- 依赖：[backend.md](backend.md) 的 `request_model` / `stream_model`；[外部数据与后台取数](data-sources.md) 的读取函数和 `*_context`；前端读取方在 [frontend.md](frontend.md)。

## 请求流程与事件顺序

1. 路由先查忙碌：已有聊天在处理 → 429；模型未配置 → 503。
2. `_build` 读取资料、算分析卡、拼提示词。选场失效（409）或提示词无效（503）在开始流式回复前就返回 HTTP 错误。开启两段式且 `analysis` 非空时，流式在发完 `analysis` 后、发 `delta` 前先做一次后台推演（非流式在 `_chat_under_lock` 内）：未配置检索或用户要求离线时只调用一次模型；配置检索时在推演附加块后追加本轮联网额度，模型可在一轮里并发调用 `web_fact`，最多 4 次检索、2 轮工具请求、总时限 120 秒（与 `model_timeout_seconds` 取小）；调用前统一经 `normalize_web` 校验（kind 必填、查询折叠空白且不超过 160 字符），参数不合法或超预算的调用记入 `rejected` 且不消耗额度；查回结果的 `note` 要求第二条不同域名独立来源、只采信摘要正文中日期/对象/比赛对得上的内容，失败检索写 `web.search` 警告日志；查回的资料以 `<analyst_research>` 只注入推演提示，不发给前端、不进事件流也不写进最终回答；额度用完后无工具再收束一次备忘录，超时/模型错误按降级处理并保留已查回资料供最终回答参考。最终只把内部备忘录注入回答提示词。
3. 提示词正文 = 静态提示词 + “当前北京时间：…” + `<knowledge_base>`（每次从 `docs/knowledge/` 加载的 14 篇赛前方法条目）+ 可选 `<memory_notes>` + 外部数据说明 + 可选 `<session>`（第 2 轮起说明沿用同一份快照及指纹）+ `<saved_odds_snapshot>`。命中会话时不再读任何数据源。北京时间固定按 UTC+8。`off` 不查存储；`shadow` 只记录召回指标；`on` 才注入经过转义的参考笔记。存档的 `instructions` 只留记忆 ID 与摘要校验，知识库正文换成同款 `ids`/`sha256` 标记，`summary.knowledge` 留存元数据；原请求和模型回答仍按原有规则保存。知识库文件缺失或有误时在进入流式前按 503 失败。
4. 流式事件，在 `with gate.gates().hold(key)` 内依次发出：
   - `analysis`：有分析卡时最先发，内容为 `{cards: [...]}`；
   - `delta`：每段文字一个，`{text}`；
   - `done`：`ChatResponse` 全部字段。
   - 出错时发 `error`，内容为 `{detail, status}`。ModelError 用原状态码；其他异常记 `chat.crash`（只记类型），状态 500。进入事件流后再次发现忙碌也发 `error`，状态 429。
5. `finally` 调 `_finish`：记 `chat.end`（outcome 为 done、error 或 disconnected，默认 disconnected；reply_chars），并保存存档。
   - 网页中途断开时，路由的 `ClosingStreamingResponse` 在本次请求内显式关闭事件生成器（`anyio.CancelScope(shield=True)` 包住 `aclose`）。Starlette 自己不关：断开发生在发送某一段时，生成器要等垃圾回收才关，那时已不在请求上下文里，存档因拿不到调用编号被跳过，模型锁也一直占着。
   - 模型流用 `contextlib.aclosing` 包住，外层生成器关闭时模型连接一起关。
6. `chat.context` 日志字段：ms、prompt_versions、prompt_sha256 前 12 位、prompt_locked、context_chars、messages、question_chars、selection、knowledge（ids、sha256、chars）、sources（盘口状态、抓取时间、是否过期、比赛数、历史文件数，以及各来源抓取时间）和 analysis（cards、analysis_ms、cache_hits、cache_misses）。

## 选哪几场比赛

- 有选场：只看这一场。比赛不在当前快照 → 409“所选比赛已不在…”；平台不在 → 409。信号按所选平台算；共识用这场所有平台，报价只留所选平台。所选平台缺让分或总分时，对应分析卡倾向为 null，missing 标明平台和缺失玩法；不借用其他平台的线，另一玩法仍照常分析。
- 没选场：`find_focus` 从最后一条用户消息认球队（`SELECTION_MARK = "\n\n本次选场："` 之后的文字不算）。
  - 认出球队：只看相关比赛，`focus` 写 teams、matched_events、total_events，认出球员时加 players。
  - 认不出、问“全部/整张/其他/哪几场”等（reason "wide"）、或只说“今晚/明天”等时间词（reason "time"）：看整张表，取开赛最早的 15 场（`DETAIL_EVENT_LIMIT`）。超出时写 `details_limit = {covered, total}`；reason 为 none 或 time 时写 `focus_note`。
  - 没选场时，每场报价只保留分析卡让分和大小分倾向所用的平台（`_trim`）。
- 球队识别规则：
  - 30 队中英文叫法（含凯尔特、绿凯、溜马），英文按整词匹配；heat、magic、suns、kings 等常用词全小写时不算。
  - 匹配前先去掉“魔术师、热火朝天、太阳能、太阳穴、雷霆万钧、火箭筒”。
  - 大写整词缩写：30 队，加 GS、NY、SA、UTAH、WSH、PHO、BRK、NOLA，不收 NO。
  - 39 个常用球星叫法（按 2025-26 阵容手工整理）；伤病名单里有同名球员时以名单球队为准。伤病名单中唯一、4 个字母以上且不在 `COMMON_SURNAMES` 里的英文姓也能单独认出。
- `context/payload.py` 的 `serialize_context` 省略分析卡中可由比赛索引或报价取得的字段、因素排序和空数值。盘口、来源分节及倾向、把握、预计范围和缺失项保留。SSE 与结构化存档继续使用完整分析卡。
- 代码注释估算：每场明细约 4.7 千字，加 8 个平台报价约 8 千字；15 场约 12 万字。

## 分析卡怎么算（2026-12-13，6ebf937 加工作区）

- `build_payload(..., as_of=...)` 为逐场 `analyze_event` 提供原始赛季和赛程；原始比赛行不直接塞进模型。只收开赛和决策前已取得、比赛日之前的同赛季终场，按日期和主客队去重。`fit` 逐日先预测再更新；每队至少 8 场，按联盟主客得分分拆攻守，8 场均值先验、两轮对手校正。历史误差来自同一算法；是按日期重建，不是逐天原始快照的实盘成绩。
- `matchup` 给近十场、同档防守、联盟效率交叉、快慢节奏、中立场和单侧投篮压力情景。它们是敏感性检验而非独立选票；不将缺阵者场均分直接扣掉。缺球员分钟与赛制字段，不能自动确认中立场或量化轮换。`team_efficiency.projection` 仅保留为旧参照。
- V2 `estimate` 与盘口无关，`expected` 为点估计加历史误差 P10/P90（不足 80 场留空）；`distribution` 重放上、下和走盘次数。`decide` 按所选平台或最接近共识的双边同线报价判断，缺玩法返回 null。方向不稳、缺关键资料、时效、赛程体能或阵容存疑、明显变盘、剔除走盘后 Wilson 保守下界未过 1/赔率，均 `status=pass`，不提供方向概率。`lean` 仅为未校准信号，不是盈利结论。
- 进程内分析卡缓存含数据内容及各玩法报价、开赛边界。实盘和重放只看决策、当前快照和开赛前的历史，当前盘口计入最近 60 份；缺报价时间或超过 15 分钟时不能给方向。`_age_snapshot` 在追问时重查钉住的报价、伤病和效率时效。Agent `_preflight` 按 `checks` 补查第一项赛程、伤病或首发缺口，算入原有工具和联网预算；仅在配置检索、单场预测且未要求离线时触发，Agent 路径仍未做真实联网验收（两段式后台推演联网已做真实模型单场核对，见验证记录）。
- `backend/` 执行 `.venv/bin/python -m app.services.match_analysis.replay`，或加 `--event` 与比赛 id 输出新旧卡。只读旧版已完成的赛前归档对应快照，结果只用于事后评分。22 场重放，21 场有本地赛果；全部观望。总分平均绝对误差旧 17.38、新 16.70、共识 17.48；净胜分 11.64、11.27、10.95。不是前瞻胜率。验证见 `tests/test_strategy_v2.py` 和父块。

## 提示词与锁文件

- 2026-12-17 对应 I-020，按最不利走势复核每项方向，关键争议保留未知。规则见 [改版记录](../../backend/app/prompts/chat/records/CHANGELOG.md) 和 [当前版本](../../backend/app/prompts/chat/README.md)。

- 2026-12-16（联网搜索检索纪律与结果排序）：原因 I-019。`chat_analyst_v3`（1191 → 1638 字，替换 v2）新增【检索纪律】：一次只查一个具体事实，查询用简短英文关键词加对象和日期（建议 ≤100、硬上限 160 字符），不同时堆多个日期和条件；只把摘要正文明确写出且日期/对象/对手对得上的内容当作已核实，标题/链接/旧比赛摘要不算；对不上换更短查询，仍无写“未核实”，不反复换词，资料足够即停止；调用被拒后不重复。收紧【核查补充】为摘要正文明确写出、日期和对象对得上且会改变判断的补充。静态 6214 字不变。锁文件、CHANGELOG、issues、eval_cases 与 README 已同步。
- 2026-12-16（后台推演自主联网，用户不可见）：原因 I-016。新增 `chat_analyst_v2`（1191 字，替换 813 字的 v1）：后台推演默认可在额度内自主调用 `web_fact`，重点核查近期状态、新闻、轮换与数据统计等时效事实；资料只用于形成判断，最终回答不写来源/链接/抓取过程；与本地快照冲突以快照为准，未核实信息只能写成明确条件假设。`chat_sources_v9`（343 → 457 字）补充七类时效事实与联网结果只用于判断；`chat_output_v13`（1441 → 1497 字）明确回答不得提及后台核查过程；`chat_agent_v6`（682 → 771 字，替换 v5）同步 `web_fact` 七类范围与自主核查规则。静态 4677 → 4847 字。锁文件、CHANGELOG、issues、eval_cases 与 README 已同步。
- 2026-12-16（两段式后台推演）：原因 I-015。新增附加块 `chat_analyst_v1`（813 字），规定第一段只输出内部备忘录【市场】【关键机制】【我的判断】【最强反面与触发条件】【缺失资料】【一句话主线】，不写最终回答、不写记录行、不调用工具；`chat_method_v12`（626 → 1258 字）把「照卡解释」改为分析师推演（市场隐含分、区分赢球/赢盘、四要素与节奏的回合/球权机制、独立估计对门槛、最强反面与触发条件、未量化信息只写显式条件假设、混合分工下卡是正式口径但不能改卡）；`chat_output_v12`（1052 → 1441 字）调整为 900–1200 字、3–5 段，要求反直觉点与条件假设显式标注，与卡分歧要明说。静态 3656 → 4677 字。锁文件、CHANGELOG、issues、eval_cases 与 README 已同步。
- 2026-12-16（回答改版）：把「独立估计 → 平台与盘口 → 最强反证 → 决定」固定结构改成自然分析结果：先亮观点，把依据翻成比赛画面，再讲一个反面情况与预想过程；区间、样本、置信原因、缺失清单、等级来源和「证据不够/观望」只留后台，不写正文。原因是 I-014 用户反馈数据分析应在后台完成、回答想看分析结果且原分析太单薄。静态六模块分别升到 `chat_role_v3`、`chat_sources_v8`、`chat_method_v11`、`chat_knowledge_v2`、`chat_output_v11`（`chat_odds_v13` 不变），附加块升到 `chat_agent_v5`；静态 2768 → 3656 字，agent 649 → 682 字。锁文件、CHANGELOG、issues、eval_cases 与 README 已同步；离线 `prompt check` 通过、`test_chat*.py` 153 项通过；未调用真实模型。
- 2026-12-16 新增第六个静态模块 `knowledge`（`chat_knowledge_v1`，664 字），内容由 `docs/knowledge/` 17 条草稿中的回答口径提炼：玩法口径、伤病与历史窗口、赛程体能、盘口与证据去重、反证与判断边界、复盘经验不改写赛前判断。它只给聊天提供判断方法；同日晚些时候另由 `services/chat/knowledge.py` 注入 14 篇赛前草稿条目（见上文「日常聊天知识库注入」），当时静态锁文件未变。锁文件、CHANGELOG 与 README 已同步，离线检查通过，并用真实模型验证过知识库注入回答。
- 模块顺序固定为 role、sources、odds、method、knowledge、output。文件放在 `modules/{模块}/chat_{模块}_v{n}.md`。
- 静态六模块之外有可选附加块：`modules/agent/` 的当前版本（`chat_agent_v14`），只在 Agent 模式追加到提示里，由 `agent.py` 读取，不参与 `static_sha256`。锁文件的 `addons` 登记当前版本；缺登记、版本号与块名对不上、文件不是 UTF-8 或首行不符时 `addon()` 直接报错（Agent 路径按 503 失败），`check` 也报出；内容与哈希不一致只记 warning，存档 `summary.agent_prompt_locked` 记下这一轮是否已记录。
- 当前启用 `chat_role_v4`、`chat_sources_v17`、`chat_odds_v18`、`chat_method_v20`、`chat_knowledge_v3`、`chat_output_v25`，静态 7314 字，指纹 `a9943720e273`。附加块 `chat_analyst_v13` 1908 字、`chat_agent_v14` 997 字。后台推演按本轮额度调用 `web_fact`，只保留通过初筛的完整候选。备忘录带 `<analyst_notes>` 标记插入最终提示词的当前北京时间之前，不单独发给前端、不进用户可见回答；调用存档保留带该标记的提示词供核对，推演联网过程记在存档 `summary.analyst.web`（查询词、kind、耗时、结果数与等级、`searches[].sources` 的 grade/title/url/domain/evidence、`rejected` 的 kind/query/reason/error，不含网页正文）。
- 2026-12-02 起回答里不再标注资料来源：等级、提供方、采集时间与链接都不写进正文和表格，等级只用于内部取舍，平台名保留；来源仍完整留在 `data/traces` 与分析卡里，供核对与校准。
- `check` 会检查：
  - 启用顺序、文件名格式、根目录没有散放文件、所在文件夹与模块一致、首行为 `# 文件名`；
  - 没有未登记文件、旧版本没有被删除、哈希一致、CHANGELOG 有对应 `### 版本名` 条目，以及 static_sha256；
  - `addons` 里的附加块已登记、版本名与块名一致（`agent` 必须登记，缺了会报“缺少附加块”）。
- `update_lock` 不允许改已登记版本的哈希；锁文件丢失重建时，`_discover_addons` 在该块只有一个版本时自动采用，多个版本会要求显式指定。锁缺失或提示词无效时返回 503，不调用模型；未锁定只记警告。`static_prompt` 有 lru_cache，改提示词后要重启服务。
- 改版流程见 [$chat-prompt-maintenance](../../.agents/skills/chat-prompt-maintenance/SKILL.md)，记录在 [CHANGELOG](../../backend/app/prompts/chat/records/CHANGELOG.md) 和 [issues](../../backend/app/prompts/chat/records/issues.md)。
- 现有用例 E-001 至 E-031（未全套调用付费模型，本次另做同场真实问题对照），见 [eval_cases.md](../../backend/app/prompts/chat/eval/eval_cases.md)。快照 `S-001.json` 是合成盘口，`D-001.json` 是 DunkAPI 格式的合成赛程和伤病。

## 已实现与缺口

> 两段式后台推演于 2026-12-16 接入：`_analyst_memo` 失败或返回空白时降级为单段回答（`summary.analyst.status=fallback`），不阻断最终回答；Agent 模式不叠加两段式。同日晚间补充后台推演自主联网：有检索配置且未要求离线时，推演阶段可自主调用 `web_fact`（4 次/2 轮/120 秒上限），检索过程与结果对用户完全不可见；不配置检索、要求离线或没有分析卡时仍走单次推演或单段回答。

| 能力 | 当前情况 | 依据 |
| --- | --- | --- |
| 普通与流式聊天 | 已实现；同一会话一次只处理一个请求（忙碌返回 429），不同会话可以并行 | `gate.py` 的 `Gates` |
| 服务端分析卡 | 已实现；聊天页顶部以 `ResultCard` 显示结论、盘口与差值，技术依据折叠查看，正文隐藏文末机器记录行；调用日志存档仍用 `AnalysisCards` | `match_analysis`、[frontend.md](frontend.md) |
| 选场与球队识别 | 已实现；球星表需每赛季手工核对 | `teams.py` 的 `STAR_PLAYERS` |
| 提示词版本锁 | 已实现 | `prompt/__init__.py` |
| 后台推演自主联网 | 已实现；配置检索时推演阶段自主调用 `web_fact` 核查近期状态/新闻/数据统计等七类事实，答题过程与结果不出现在 SSE 或回答中；真实模型单场试跑自主检索 1 次、总耗时约 50 秒 | `service.py` 的 `_analyst_memo`/`_run_web_calls`，`test_chat_web.py` |
| 联网检索质量 | 本机已部署，实测搜索后未留下候选。`kind` 必填，查询限 160 字符并要求单个日期，非法调用不扣额度。仅日期有效的 A/B 摘要作为候选，模型需再核对两家独立原报。 |
| 主场优势单独展示 | 未做；E-012 首跑时实力行缺实力分，已补来源，但 home_edge 仍未单列 | 2026-11-15 CHANGELOG |
| 精简模型输入 | 静态提示词与固定样例的选场、整表 JSON 均已缩短。实际计费 token 待复测 | `test_chat.py`、提示词锁文件 |
| 长期记忆 | 未实现，`services/memory` 只有占位 | [backend.md](backend.md) |

## 验证记录

| 日期 | 方式或命令 | 实际结果与边界 |
| --- | --- | --- |
| 2026-12-17 | Docker 日常环境、`/chat/stream`、本机日志与 `get_run` | 知识库和推演版本核对通过，两轮回答约 101 和 85 秒。零候选、标题干扰归档和首轮推演降级见[改动前的同场基线](../handoff/2026-12-17-Docker部署与独行侠76人实测.md)。 |
| 2026-12-17 | `prompt check`、后端专项、`unittest discover`、历史快照重算 | 锁检查通过，专项最终 300 项通过。全量检查时 992 项，931 通过、54 跳过、7 项旧对照核验异常。23 场重算只评筛选效果，未跑真实模型。 |
| 2026-12-16 | 联网搜索准确性优化：`python -m app.services.chat.prompt check`、`python -m unittest discover -s tests -p 'test_chat*.py'`、`python -m unittest discover -s tests -p 'test_logs.py'` | `prompt check` 通过；`test_chat*.py` 174 项通过（`test_chat_web.py` 30 项，新增排序/空摘要、失败日志脱敏、`normalize_web` 与 160 字符上限、schema 必填、Agent/analyst 非法调用不扣额度、`_kept` 四结果保留、`sources`/`rejected` 元数据）；`test_logs.py` 20 项通过；未调用真实模型或外部接口，未做浏览器核对 |
| 2026-12-16 | 后台推演自主联网：`python -m app.services.chat.prompt check`、`python -m unittest discover -s tests -p 'test_chat*.py'`、完整后端套件、`/tmp/doghunt_web_eval.py` 真实模型单场 | `prompt check` 通过；`test_chat*.py` 167 项通过（`test_chat.py` 62、`test_chat_web.py` 23 含独立后台联网/预算/轮次/超时/非 `web_fact` 拒绝/路由隐匿）；全量 968 项中 7 项失败均为既有无关模块（`test_analyst_api` 5、`test_lab_summary` 1、`test_forecast_evolution` 1，单模块复跑同样失败）。真实模型（`.env` 配置 Tavily 与 `gpt-6.2-sol`）在隔离库/日志下读取最新快照并平移开赛时间，跑 `service.chat`：马刺@骑士，`chat.analyst.web` 1 次检索（1 次可用），`chat.analyst` 推演 32189 ms、备忘录 1226 字，最终回答总耗时 50512 ms、用量 input 50643 / output 2027；回答开篇给观点（马刺赢让分、预计赢 8–9 分、总分轻偏大 229），讲清投篮压制与失误/前场篮板机制、福克斯/哈珀缺阵的条件假设、马刺压低骑士时大分不稳的反直觉点与预想比分 119:110，未出现检索词、来源、链接、抓取过程；开头提示快照时间与另一条已开赛赛程冲突（合成平移时间导致）。结果文件 `/tmp/doghunt_web_eval_result.json`，脚本 `/tmp/doghunt_web_eval.py`。未测连续多场真实联网、检索失败/超时的真实网络异常，也未在网页做浏览器交互核对 |
| 2026-12-16 | 回答改版（提示词六模块 + 结果卡）：`python -m app.services.chat.prompt check`、`python -m unittest discover -s tests -p 'test_chat*.py'`、`npm --prefix frontend run build`、`npm --prefix frontend run check:components`、662px 临时预览页核对 | 提示词检查通过；聊天与知识库专项 153 项通过；前端类型检查、生产构建与组件导入检查通过。离线预览确认结果卡显示让分「略倾向 马刺 -4.5」/ 估算 +6.2 / 盘口 马刺 -4.5 / 高出盘口线 +1.7 更看马刺，大小分估算 226.8 / 总分线 224.5 / +2.3 更看大分，正文隐藏文末记录行，「查看分析依据」折叠可打开并在接口失败时显示中文提示。未调用真实模型验证新提示词回答，未在手机宽度核对 |
| 2026-12-16 | 知识库注入日常聊天：新增 `test_chat_knowledge.py`，运行聊天/知识库专项、提示词检查并重建本机后端 Docker 镜像 | 3 项新增测试通过；`test_chat*.py` 153 项与 `test_knowledge*.py` 20 项通过；容器内 `load_chat_knowledge()` 返回 14 篇、9809 字、sha256 `63e5f4061ba7`，`/api/v1/health` 200。真实模型 `gpt-6.2-sol` 单次调用 HTTP 200（输入 17799 / 输出 429 token，14.3 秒），回答按知识库区分伤病证据、缺少资料和最强反证；存档 `data/traces/a064640499ee.json` 的 `instructions` 只含知识库标记，`summary.knowledge` 记 14 篇与指纹。未做网页浏览器交互回归，未验证推荐命中率 |
| 2026-12-16 | 回答准确度四项优化：`python -m app.services.chat.prompt check`、完整后端 `unittest discover -s tests`、`npm --prefix frontend run build`、`check:components`、`check:focus` | 提示词检查通过；全量 974 项中 3 failures / 4 errors 均为既有无关模块（`test_analyst_api` 5、`test_lab_summary` 1、`test_forecast_evolution` 1，未改相关代码），本任务相关全部通过；前端类型检查、生产构建、组件导入 96 文件焦点检查通过。新增/更新离线用例覆盖 `disclosures`（新增缺阵、一方未列、赛程回退、后台失败、盘口过期）、429 重试与 `extras-status.json`、`season` 休息差回退仅作参照、分析卡 payload 透传 `extras`；未调用真实模型或外部接口，未重建 Docker 镜像 |
| 2026-11-15 | main 合并审查：`uv run --locked python -m unittest discover -s tests` 与提示词检查 | 177 项通过、提示词检查“通过”。新增 2 项测试，分别用子用例覆盖让分与总分缺失：选场时不跨平台补线，未选场时仍能采用其他平台报价；本轮未调用真实模型或刷新外部数据 |
| 2026-11-15 | `cd backend && uv run --locked python -m unittest discover -s tests` | 本轮运行：175 项全部通过，其中 test_chat 42 项（流式首个事件为 analysis；发送中断开仍写存档并释放锁，去掉修复时该项失败），test_match_analysis 40 项 |
| 2026-11-15 | `uv run --locked python -m app.services.chat.prompt check` | 本轮运行：通过 |
| 2026-11-15 | 真实模型核心回归（medium，经 `service.prepare_stream`） | 历史记录：E-001/002/003/006/007/008/009/010/012 通过；E-006 改问“我觉得应该选湖人”；E-011 未跑；low 下 E-010 和“分析全部”内容一致 |
| 2026-11-15 | 速度对比（执行方案 3.7，medium） | 历史记录：选场 E-010 首字 8.3s→6.2s、总用时 31.6s→28.5s、输入 6519→7949；low 为 2.6s/22.7s。整张表 11.6/28.8/7826→3.4/17.5/10559。网页真实 5 场（trace `3b96855dead9`）8.6s/24.3s，输入 20327、输出 1013。思考强度保持 medium |

相关记录：[交接](../handoff/2026-11-15-聊天分析卡与文档整理.md)、[篮球数据分析师策略与回答规则](../plans/2026-12-14-篮球数据分析师策略框架与开发文档.md#decision)。

## 限制、未决事项与下一步

- 分析卡缓存和提示词缓存都只在进程内；改提示词后要重启。知识库正文每次聊天都从文件读取并核对，修改草稿条目后需重新构建/重启后端镜像才能在 Docker 内生效；网页暂不单独展示本轮加载的知识库版本。
- 球星表按 2025-26 阵容整理，转会后需要人工更新。
- 分析卡排序把新伤病和盘口移动放在实力前，实力差很大时也可能选另一边（见 E-012）；是否调整待定。
- 后台推演自主联网只做了 1 场真实模型核对（马刺@骑士，平移时间快照）；多场连续真实耗时、检索全部失败/超时、不同检索服务商（Brave）尚未实测，E-011 和 E-014 也未补跑；联网搜索准确性优化（`chat_analyst_v3`、查询 160 字符上限、排序与 `note` 核对规则）已离线验证并于 2026-12-16 23:45 重建后端后真实复跑两次：同题泛问（存档 `27cc55d2357b`）未触发联网（`used=0`），指定马刺@猛龙（存档 `751935eb357d`）联网 2 次，查询 59/68 字符（旧版 178/134），`rejected` 为空，存档含 `sources`，回答未把 12 月 2 日旧比赛或交易流言当已核实事实；但第一轮仍返回旧比赛/流言摘要，搜索源本身无法过滤，且未在浏览器核对；联网检索和推演会明显增加回答等待（本场约 50 秒）；前端等待上限按模型单次超时的两倍计算（本机模型超时 240 秒，故等待上限 480 秒、POST 超时 490 秒），后台推演 120 秒与最终回答合计仍在等待上限内，后续如额度调大需同步评估等待上限。

## 历史

- 2026-12-16（联网搜索准确性优化）：原因 I-019。`chat_analyst_v3`（1191 → 1638 字）新增短查询与证据核对纪律；`integrations/websearch.py` 结果按 A→B→C 排序、丢弃空摘要、结果附 `domain`、失败写 `web.search` 警告日志；`tools.py` 增加 `normalize_web` 与 `MAX_WEB_QUERY_CHARS=160`、`web_fact` schema 必填 `query`/`kind`；`service.py`/`agent.py` 使非法参数不消耗联网额度，存档记 `rejected` 与 `sources`，推演 transcript 预算 12000 → 24000；锁文件、CHANGELOG、issues（I-019）、eval_cases（E-024）与 README 已同步。
- 2026-12-16（回答准确度四项优化）：原因 I-017、I-018。`chat_odds_v14`（1094 → 1314 字）补充盘口报时统一用 `events[].commence_time`、`listed_since` 是本地首次观察到名单的时间、分析卡 `disclosures` 必披露项（新增缺阵/无法确认是否新近、出场待定、一方未列伤病、赛程缺失/未覆盖/未匹配/整季回退、伤病缺失或过期、盘口过期、后台取数失败、已过开赛）；`chat_method_v13`（1258 → 1627 字）要求正文认真对待 `disclosures`，修正“不写观望”与文末“最终让分：观望”的矛盾：正文观点与文末记录行口径必须一致，程序 `pass` 时不得把正文写成正式倾向，可说明有条件的分析倾向；`chat_output_v14`（1497 → 1948 字）新增必披露事实清单与记录行前后一致规则。静态 4847 → 6214 字。锁文件、CHANGELOG、issues（I-017 已解决、I-018 已解决/口径说明）、eval_cases（E-022、E-023）与 README 已同步。
- 2026-12-16（后台推演自主联网，用户不可见）：原因 I-016。新增 `chat_analyst_v2`（1191 字，替换 813 字的 v1）：后台推演默认可在额度内自主调用 `web_fact`，重点核查近期状态、新闻、轮换与数据统计等时效事实；资料只用于形成判断，最终回答不写来源/链接/抓取过程；与本地快照冲突以快照为准，未核实信息只能写成明确条件假设。`chat_sources_v9`（343 → 457 字）补充七类时效事实与联网结果只用于判断；`chat_output_v13`（1441 → 1497 字）明确回答不得提及后台核查过程；`chat_agent_v6`（682 → 771 字，替换 v5）同步 `web_fact` 七类范围与自主核查规则。静态 4677 → 4847 字。锁文件、CHANGELOG、issues、eval_cases 与 README 已同步。

- 2026-11-11：聊天开始读取保存的盘口（19 项测试，[交接](../handoff/2026-11-11-独立比赛页与AI盘口联动.md)）。
- 2026-11-13：提示词迁到 `prompts/chat` 并加锁，4 个用例真实回归（[交接](../handoff/2026-11-13-聊天提示词核心回归试跑.md)）；method_v2 修 I-001。
- 2026-11-13：提速并要求必须给倾向（I-002）：改用 high、`/chat/stream`、focus 和盘口信号；output_v3 修 I-004，加 E-009（[交接](../handoff/2026-11-13-预测模板output_v3与回归试跑.md)）。
- 2026-11-14：I-008 修正选场范围，加 details_limit 和 odds_v7。
- 2026-11-15 阶段 1：prompt 拆成包、提示词按模块分文件夹，static_sha256 `c5b5be57…` 不变，127 项测试。
- 2026-11-15 阶段 2：球队识别认缩写、简称和球员名，去掉误匹配，时间词改为看整张表，132 项测试。
- 2026-11-15 阶段 3：服务端分析卡，odds_v8 / method_v8 / output_v6（静态提示词 7959→8491 字），172 项测试。踩过的坑：
  - 本场不在赛程表时，休息差曾被当作理由（热火@太阳）；
  - 微弱倾向的文字曾有误导；
  - E-012 用固定时钟读真实文件，触发了“时间异常”提示。
- 旧文档曾写“忙碌返回 409”“13 场约 36KB”，与当前代码不符：现在忙碌为 429，15 场约 12 万字。
- 2026-11-15：推送前审查后修正：网页在发送中断开时显式关闭事件流和模型流，存档带上调用编号、锁立即释放，175 项测试。
