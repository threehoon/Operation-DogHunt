# 前端网站｜模块子块

[返回父块](../../CODEBASE.md) · 同级：[3D 启动页与沙盘篮球比赛](frontend-game.md) · [调用日志](logs.md)

## 单场结果卡先展示综合预测（2026-12-21，dev a7cbe93 加工作区）

[ResultCard](../../frontend/src/components/chat/ResultCard.vue) 的 V2 主行每个玩法展示一个点估计。分差写出预计哪队赢几分，总分写全场预测值。有效报价、旧报价、无报价、压线或正式观望共用同一展示逻辑。有综合估分时显示其比赛依据。早期回答缺少综合估分时，使用已有的程序估计并标为「估计」。证据确实不足时显示「暂无估分」。

正式盘口判断可在「查看完整分析」展开核对。单项预测仅显示对应玩法。奇才对篮网的回答 `80b6de39aa5e` 以「预测 篮网赢 2.5 分」和「预测总分 222.2 分」为主行。

Playwright 在 1440 和 390 像素宽度各回放 11 个场景。Docker 5173 上另复验两条真实归档、压线和无报价的结果卡。前端构建、组件导入和焦点样式检查通过。[部署版本见聊天子块](chat.md)

## 单场聊天先给取舍和原因（2026-12-21，dev a7cbe93 加工作区）

[ResultCard](../../frontend/src/components/chat/ResultCard.vue) 在完成的单场 V2 预测中，每项先显示最终取舍，再给综合估分和一句原因。有效正式方向显示球队或大小分与盘口线。报价不可用或最终记录观望时显示「不下」。有同批历史误差且估分与门槛之差小于两个估算基准的平均误差时，显示差距和理由。只问一个玩法时只显示相关行。

[ChatTurn](../../frontend/src/components/chat/ChatTurn.vue) 将单场原回答、工具记录和预测入口移入「查看完整分析」。同处可看球队详情、逐场比分及归档报告。已有单场综合预测的历史回答也使用此卡。普通解释直接展示正文。历史恢复提示只确认已恢复完整回答。

Playwright 在 1440 和 390 像素宽度各回放 16 个场景。奇才对篮网原回答的让分与大小分均显示「不下」，保留篮网赢 2.5 分和总分 222.2 分。5173 上再核对原回答、两项建议、旧报价和一项观望。前端构建、组件导入、焦点样式和 `make storage-check` 通过。[部署版本见聊天子块](chat.md)

## 聊天卡突出存档预测（2026-12-21，dev a7cbe93 加工作区）

[ResultCard](../../frontend/src/components/chat/ResultCard.vue) 先用大字展示存档预测的胜负分差或总分，再用小字展示与存档线对照的方向及分差余量或总分差值。奇才对篮网的存档因此先显示「预测篮网赢 2.5 分」，下方显示奇才 +3.5 的 1 分余量。有效报价下的正式建议仍在主行。与存档线持平时只说明持平。

前端构建、组件导入与焦点样式检查通过。Playwright 在 1440 和 390 像素宽度各回放 15 种状态，包括原存档、两队让分换算、压线与有效正式建议。只更新了 5173 的 `web`，镜像 `ee3398ba3751`，回退标签 `doghunt-web:before-forecast-priority-20261221`。存储检查通过，部署后用原预测核对字号与顺序。

## 聊天卡保留存档线预测（2026-12-20，dev a7cbe93 加工作区）

[ResultCard](../../frontend/src/components/chat/ResultCard.vue) 把服务端核实的 `saved_only` 结果显示为「按存档线」附方向和分值，下一行保留该项综合估分。估分压线或暂时没有可核实报价时也可查看综合估分。有效报价下仍按最终记录展示建议，观望时可同时看估分。正式推荐和战绩沿用原报价校验规则。

截图对应的奇才对篮网，FanDuel 报价在北京时间 23:25:05 更新，回答在 23:44:28 完成，间隔 19 分 23 秒。用该归档的结构化结果和另外 10 种边界状态在 1440、390 像素宽度回放均通过，5173 上另复验实际存档和两个模拟状态。只更新 `web` 镜像至 `2b78f587d8a2`，回退标签为 `doghunt-web:before-saved-forecast-20261220`。容器构建和 `make storage-check` 通过。

## 聊天卡的赛前建议（2026-12-20，dev a7cbe93 加工作区）

[ResultCard](../../frontend/src/components/chat/ResultCard.vue) 的 V2 卡每个玩法首屏列最终建议。已选边时显示方向和盘口线，已开赛的历史回答标为「当时建议」。观望或方向缺失时显示「暂不出手」。[决策行解析](../../frontend/src/components/chat/decisions.ts) 将有条件的倾向视为观望，同一玩法有多条结论时提示冲突。生成中的卡等待最终建议。赛季和近期对照收入「查看分析依据」，旧 V1 卡仍可查看。旧报价后来调整为上节的存档线展示。

用 Playwright 在 1440 和 390 像素宽度分别回放 8 种状态，核对结论、点击展开和收起、卡片宽度与控制台。容器内前端构建通过，5173 上复验了双项建议与单项观望两种回放。只重建 `web`，新镜像 `1c5a9cb50da9`，旧镜像保留标签 `doghunt-web:before-chat-recommendations-20261220`。`make storage-check` 通过。浏览器回放使用模拟聊天资料。

## 聊天依据与归档分开（2026-12-20 增量，dev a7cbe93 加工作区）

[ResultCard](../../frontend/src/components/chat/ResultCard.vue) 用本次回复的同场快照展示依据。[ScoreEvidence](../../frontend/src/components/chat/ScoreEvidence.vue) 按逐场比分复算近十场、前后五场以及跨线变化，注明未校正对手与主客场，短样本保留主判理由。[AnalystDisclosure](../../frontend/src/components/stats/analyst/AnalystDisclosure.vue) 另按需读归档。1100 和 375 像素组件回放确认归档 404 不影响复算，未验证真实模型端到端对话。

## 聊天估分把握与数据对照（2026-12-20 增量，dev a7cbe93 加工作区）

[ResultCard](../../frontend/src/components/chat/ResultCard.vue) 展示估分把握、分档原因、盘口距离和两种算法的平均误差。[TeamComparison](../../frontend/src/components/chat/TeamComparison.vue) 展开球队数据与逐场比分。[chatOutlook](../../frontend/src/api/chatEvents.ts) 校验可选证据，旧存档仍可显示。 [本机部署和离线验证](../handoff/2026-12-20-聊天估分把握与数据对照.md)

## 单场综合预测（2026-12-20，dev a7cbe93 加工作区）

[ChatView](../../frontend/src/views/ChatView.vue) 与 [archivedChat](../../frontend/src/components/chat/history.ts) 读取当轮 outlook。[ResultCard](../../frontend/src/components/chat/ResultCard.vue) 首屏展示一份主判、方向、把握、理由和改判条件，分开展示价格决定。旧线只作假设。原赛季数值与近期数值可展开。旧记录不补写预测。[ChatTurn](../../frontend/src/components/chat/ChatTurn.vue) 隐藏卡片已接收的格式行，复制保留分析正文。浏览器离线回放检查网页 1360×900、390×844 两种宽度。

本机已部署。[测试与交接](../handoff/2026-12-20-单场综合预测与盘口判断.md)

## 聊天估算与正式记录（2026-12-20 增量，dev a7cbe93 加工作区）

[ResultCard.view](../../frontend/src/components/chat/ResultCard.vue) 用队名说明赛季净胜分估计，按原卡的近况攻守交叉展示另一种估算。盘口标注快照，正式观望单独展示。[decisions.withoutDecisionLines](../../frontend/src/components/chat/decisions.ts) 只在剔除文末记录时同时剔除相邻的旧版专用标题，正文与复制共用。服务端原文不变。构建与两种屏宽的离线回放见[本轮验证](../handoff/2026-12-20-聊天资料不全时的比赛判断.md)。

## 今日预测两阶段（2026-12-20 增量，dev a7cbe93 加工作区）

[比赛卡](../../frontend/src/components/predictions/PredictionGameCard.vue) 在当前开放日且未开赛时显示「现在分析」。结果展示估分、盘口时点、依据和资料缺口。有可核实报价的比赛可带选场进入聊天。赛前自动分析展示冻结时对照的前期判断、盘口和归档聊天结论。[对照组件](../../frontend/src/components/predictions/PregameComparison.vue) 固定使用主队让分与总分线比较。历史页只读，当前页可见时每 25 秒重读。 [本轮验收](../handoff/2026-12-20-今日预测分段分析.md)

## 个人版验收修复（2026-12-20 增量，dev a7cbe93 加工作区）

[ChatView](../../frontend/src/views/ChatView.vue) 结合 [history](../../frontend/src/components/chat/history.ts) 与 [fixtureList](../../frontend/src/components/chat/fixtureList.ts) 实现刷新恢复、近期归档、停止接收、长对话摘录与本机选场。赛程按北京时间展示，和盘口同美东日、同主客且相同时间或盘口晚十分钟才关联。[真实 CSV](../../frontend/src/components/records/csv.ts) 输出当前战绩分组全量样本与完整加载的注单筛选。手机试点页宽表在表内滑动。 [验证与限制](../handoff/2026-12-20-个人版验收修复.md)

[今日预测](../../frontend/src/views/PredictionsView.vue) 提示美东零点重置，达到次数上限后继续显示规则结论。[接口校验](../../frontend/src/api/predictions.ts) 兼容旧版金额字符串与按次模式的空金额。每日学习展示美东每天一次及缺少授权或模型时的暂停原因。已核对本机 390 和 1440 像素宽页面及模拟用完次数的提示。

## 每日学习（2026-12-19 增量，dev dc63753 加工作区）

[LearningPanel](../../frontend/src/components/stats/evolution/LearningPanel.vue) 通过 [learning.ts](../../frontend/src/api/learning.ts) 加载全局学习报告、趋势、候选和审核历史，独立于实验室筛选。[GameReview](../../frontend/src/components/predictions/GameReview.vue) 在历史预测卡下展示加时比分、估分差与资料缺口。构建、组件和焦点检查通过，1440/390 像素已验收，审批使用模拟接口。 [验收与边界](../handoff/2026-12-19-每日自动复盘与持续学习.md)

## 今日预测页（2026-12-19 增量，`dc63753` 加工作区）

新增 `/predictions` 页面 [PredictionsView.vue](../../frontend/src/views/PredictionsView.vue)：默认展示后端持久化的当前开放预测日；顶部可切到「手动查看 · 只读」，按 `/api/v1/predictions/history/days` 列出的已保存美东比赛日选择日期并只读回看其赛程、规则结论与 AI 复核，不提供对过去日期回填、补跑或生成预测。当前页仍区分等待赛程核实（`phase=waiting`、`day=null`、空比赛）、规则结论未生成、已锁定、AI 复核未启用/未生成和失败原因，等待态显示进度与原因而非伪造比赛。顶部显示自动调度开关、最近刷新与美东当日已用、剩余复核次数。 [api/predictions.ts](../../frontend/src/api/predictions.ts) 调用 `/api/v1/predictions/today`、`/status` 与 `/refresh`。刷新按钮明确提示会取盘口、消耗额度，并在赛前窗口内可能调用模型而计入当日复核次数；页面不提供假装已生成或只读却写库的操作。历史查看按 `historyGameKey` 筛选比赛，请求带取消与前序响应屏蔽，换日、切回当前日或旧响应晚到时不互相覆盖；加载、空列表、失败原因与重试只在对应视图显示。[PredictionGameCard.vue](../../frontend/src/components/predictions/PredictionGameCard.vue) 与 [MarketDecision.vue](../../frontend/src/components/predictions/MarketDecision.vue) 按玩法展示让分/大小分及可折叠依据，已锁定快照在版本变更后仍优先展示。AI 复核若在接口刷新后于多条消息中返回，卡片按稳定消息/规则标识去重，避免同一结论重复渲染。

入口：侧栏「今日预测」位于「比赛盘口」与「注单记录」之间，`StatusStrip` 显示当前位置，`CommandPalette` 可搜索进入；窄于 700 像素时使用底部标签栏（含今日预测共七个工位）。验证：`npm run type-check`、`check:components`、`check:focus`、`build` 通过；浏览器从 `/welcome` 进入 `/predictions`，在默认 544px 核对开放日 2026-12-19 的 4 场比赛、等待态、旧日期 409 恢复、无溢出且无控制台错误；另切「手动查看 · 只读」选择 2026-12-19 显示 4 场已保存记录后切回当前日，网络只新增历史 GET。未验手动单场筛选、空历史/错误界面与已生成 AI 卡片。配置默认关闭，当前 Docker 已开启自动调度；4 场均未终场，尚未产生真实赛后 AI 卡片。

## 聊天结果卡（2026-12-17，本机 Docker 已部署）

[ResultCard.vue](../../frontend/src/components/chat/ResultCard.vue) 的 `decisionFor` 读取文末决定，`view` 在未选边时将估计差标为“仅作数值对照”，不填方向条。另一项有前提的判断独立显示“略倾向”。缺少对应记录行时沿用原卡显示。生产构建、组件导入与焦点检查通过。使用模拟接口在首页 1440×920 和 390×844 验证首轮单项保留、追问两项均不选边，未测真实模型。

[本机 Docker 实测](../handoff/2026-12-17-Docker部署与独行侠76人实测.md)。前端容器已重建，首页和日志页入口 HTTP 200。真实模型验证用网页同一流式接口，浏览器交互仍为部署前的模拟验收。

[部署前验收与边界](../handoff/2026-12-17-知识库与联网预测复核.md)

## 盘口后台资料状态提示（2026-12-16）

[MatchBoard](../../frontend/src/components/odds/MatchBoard.vue)从盘口返回的 `extras.steps` 读取未更新步骤，磁盘状态由 `read_extras()` 补到 `board.extras`。`demoBoard` 带 `extras: null`；`npm run type-check`、生产构建、组件导入和焦点样式检查通过；未用浏览器逐屏核对失败提示样式。

## 篮球数据分析师报告（2026-12-15，本机 Docker 已部署）

[analyst.ts](../../frontend/src/api/analyst.ts)检查 `/api/statistics/analyst` 的返回格式和身份。原六个页签保留，旧的 `?tab=analyst` 指向系统进化。研究区的 [EvolutionPanel](../../frontend/src/components/stats/evolution/EvolutionPanel.vue)、[时间线判断](../../frontend/src/components/stats/timeline/TimelineEvents.vue)和聊天结果卡（[ResultCard](../../frontend/src/components/chat/ResultCard.vue)，以及日志存档用的 [AnalysisCards](../../frontend/src/components/chat/AnalysisCards.vue)）按需展开[统一报告](analyst.md)，不切换路由。菜单筛选、旧卡与原有档案可独立使用。

[GameTimeline](../../frontend/src/components/stats/timeline/GameTimeline.vue) 加载后默认定位所选判断。若用户已进入时间线中的控件，下一帧不再移动焦点。[日志存档](logs.md)核对聊天编号后也能展开对应 V2 报告。

## 个人账本与效果统计（2026-12-14，本机已部署）

[综合概览](../../frontend/src/components/stats/OverviewActivity.vue)可查看待核对、个人已结算和 AI 自主或聊天判断。另有 AI 战绩、[个人战绩](../../frontend/src/components/stats/PersonalStatistics.vue)、人机对比、比赛复盘、系统进化。窄屏七个页签按三列网格换行。刷新统计只查当前数据，[读取本机终场](../../frontend/src/components/stats/ScoreRefresh.vue)显式导入本机快照，列出新增、修订、撤回、未变、跳过和评分数量。

[判断走势](../../frontend/src/components/stats/evaluation/DecisionTrend.vue)展示最近 14 个有推荐的比赛日，区分待结算和走盘。筛选可限定判断。归档状态、人工核对请求号和样本保留独立入口。[系统进化](../../frontend/src/components/stats/evolution/EvolutionPanel.vue)显示试点只读副本及时间，可将合格候选手动送审。验证使用 Chrome 1440×960 和 390×844，日常空状态与隔离非空样本均无整页横向溢出，明细关闭后焦点返回原按钮。详见[修复验收](../handoff/2026-12-14-效果统计修复与验收.md)。

[记录页](../../frontend/src/views/RecordsView.vue)与[核对抽屉](../../frontend/src/components/records/ReconcileDrawer.vue)复用原[注单接口](../../frontend/src/api/wagers.ts)。实际净额、确认风险额与实际结算时刻分别输入；预览显示比赛日、笔数与金额，差异项须逐笔处理。保留原始成交和状态标记，不用状态更新时间填补现金日期。提交结果不明时保留同一请求键与请求体。

2026-12-16 注单与个人战绩自动联动。[记录页](../../frontend/src/views/RecordsView.vue) 按已加载注单汇总，[详情抽屉](../../frontend/src/components/records/WagerDrawer.vue) 与 [WagerSnapshot](../../frontend/src/components/records/WagerSnapshot.vue) 分开显示战绩和现金入账状态。已标输赢无需核对即可计战绩；核对、补时间和订正仍由用户操作。[核对抽屉](../../frontend/src/components/records/ReconcileDrawer.vue) 支持批量补齐、统一或逐笔理由，预览不写库。金额格式见 [wagerDisplay.ts](../../frontend/src/components/records/wagerDisplay.ts)，[注单读取](../../frontend/src/api/wagers.ts) 校验 `statistics` 字段。此前核对预览与响应式验证见[首次入账交接](../handoff/2026-12-15-注单盈亏与效果统计入账.md)。

2026-12-14 增量核对（`dc63753` 加工作区改动）。[注单对阵格式](../../frontend/src/components/records/wagerDisplay.ts)复用[盘口球队字典](../../frontend/src/components/odds/format.ts)，按客队、主队的顺序展示中文队名和 NBA 缩写，缺字典项时显示原队码。记录列表、详情、盘口与赛程选场、核对抽屉及[参考判断](../../frontend/src/components/records/PredictionLink.vue)使用同一格式。日常网页已重建，类型、组件导入和焦点检查通过。Chrome 在 1440、390 像素宽度核对五笔真实注单的列表、详情及选场，无横向溢出和注单页控制台错误。见[交接](../handoff/2026-12-14-注单队名与净额核对.md)。

[统计页](../../frontend/src/views/StatisticsView.vue)的综合概览和[个人战绩](../../frontend/src/components/stats/PersonalStatistics.vue)使用[统计读取](../../frontend/src/api/statistics.ts)，不取注单列表当前页求和。[指标区](../../frontend/src/components/stats/PersonalMetrics.vue)分开显示战绩、已核对人民币净额与按实际时间入账的现金。战绩缺结算时间时，优先归入北京开赛日，再用美东比赛日；明细标明来源。进入页面、由注单返回或窗口重新获得焦点时重读，后台重读版本不变则保留明细位置。[区间](../../frontend/src/components/stats/StatisticsFilters.vue)由地址参数恢复；[明细](../../frontend/src/components/stats/SampleDrawer.vue)携带汇总版本及筛选，版本失效时重新读取。日历、累计值和等价表见[累计盈亏](../../frontend/src/components/stats/CashTrend.vue)。试点、历史校准和演示仍分开，不充当正式 AI 战绩。日常后端已迁移到 `0013`。

[聊天入口](../../frontend/src/api/chat.ts)保留流式调用编号。[判断档案](../../frontend/src/components/records/PredictionLink.vue)按需查询、标记参考或带编号打开[注单抽屉](../../frontend/src/components/records/WagerDrawer.vue)。关联草稿只带对阵、比赛日、玩法和判断编号，成交信息由用户确认。详情可回查原判断。核对抽屉可读本机终场建议，不能自动入账。个人战绩挂载[风险与资金](../../frontend/src/components/stats/BankrollPanel.vue)，成交行为随日期和玩法，资金账本独立按全部记录，默认关闭。对应 `0006`、`0007`。

[AI 战绩](../../frontend/src/components/stats/evaluation/EvaluationPanel.vue)按美东比赛日分组，综合概览的今日和区间自主判断使用 60 分钟正式档。评价接口独立加载和重试，样本抽屉按组内标记区分覆盖率分子、分母、排除项，展示锁定时刻、终场及变更依据。历史校准、让分试点和演示数据单列。

[人机对比](../../frontend/src/components/stats/comparison/ComparisonPanel.vue)按美东比赛日、玩法、方向关系、决策来源、结果筛选。逐笔明细分别显示原判断、成交、终场和排除原因。明确确认加时规则仅作用于该笔当前版本，成交金额和现金不随之改变。

[比赛复盘](../../frontend/src/components/stats/timeline/GameTimeline.vue)使用[列表和详情接口](../../frontend/src/api/timeline.ts)。从 AI 抽屉、人机对比或比赛列表进入，按判断定位并可回原筛选和行。可按问题分类、草稿和确认状态查找，选择无复盘时清空并禁用分类。只有唯一匹配的复盘才显示分类摘要。过期判断可退回只看本场。[人工复盘](../../frontend/src/components/stats/review/ReviewNotes.vue)按赛程和玩法分别读取事实，保留引用、分类、假设及人工结论，按版本查历史。回执不明时先查请求编号，版本冲突保留输入供核对。

[系统进化的候选面板](../../frontend/src/components/stats/candidates/CandidatePanel.vue)分开展示支持异常、反例和缺失。可打开对应比赛复盘，实名确认提议后按假设编号查重，回执不确定先刷新核对。

[研究报告面板](../../frontend/src/components/stats/evolution/EvolutionPanel.vue)按实验室任务展示总分与让分对照、预登记门槛、原单日授权、时点配对和审核轨迹。[客户端](../../frontend/src/api/evolution.ts)拒绝可启动采集的响应。版本演练和研究分别请求，失败时单独重试。428 模块生产构建通过，隔离浏览器验证三种宽度及键盘展开历史。

## 本机网页入口（2026-12-11）

Nginx 提供构建后的 Vue 文件，同源转发 /api/，关闭代理缓冲以支持流式聊天。容器生产构建完成 323 个模块，隔离浏览器从启动页进入聊天并收到响应。 [本机存储与验证](storage.md)

| 项目 | 当前记录 |
| --- | --- |
| 模块标识 | frontend |
| 核对日期 | 2026-12-17 增量核对聊天结果卡（`dc63753` 加工作区）。2026-12-16 增量核对两段式后台推演的等待提示、等待上限与模型状态校验；同日早先增量核对聊天结果卡、依据折叠与正文隐藏文末记录；2026-12-16 增量核对个人战绩、核对净额和注单展示（`dc63753` 加工作区改动）；2026-12-15 增量核对注单盈亏与效果统计入账展示（工作区改动），并增量核对聊天卡、研究区与时间线的分析师报告（基准 `dc63753` 加工作区改动）；2026-12-14 核对注单对阵与效果统计（基准 `dc63753` 加工作区改动）；2026-12-12 增量核对注单记录页、手动注单写入与试点页拆分（基准 `6ebf937` 加当时改动）。此前 2026-12-11 核对 Docker 与长期记忆（基准 `c5bba25`）、2026-12-05 核对预测记录与效果统计（基准 `bebf959`）。其他范围沿用历史核对。 |
| 核对范围 | 2026-12-17 的聊天结果卡见本页首节。2026-12-16 两段式后台推演：`api/chat.ts` 的 `getModelStatus` 校验 `analyst_pass`，`types/api.ts` 的 `ModelStatus.analyst_pass`，`ChatView.vue` 的 `waitSeconds`（开启两段式时等待上限按单次超时两倍）与 `ChatWaiting.vue` 的 `analystPass` 提示。2026-11-15 对照源码读过：`App.vue`、`router/`、`AppShell.vue` 与侧栏 / 命令面板、`stores/`、`api/`、`types/api.ts`、`ChatView.vue` 与 `components/chat/` 全部（含新增 `AnalysisCards.vue`）、`MatchBoard.vue` / `useMatch.ts`、`useRecordScope.ts`、`SettingsView.vue`、各组件文件头，以及旧文件的引用情况。未逐行重读：`components/stats/`、记录详情、记忆页交互和 `styles/`，沿用 2026-11-13 / 11-14 记录 |
| 实现状态 | 两段式后台推演默认开启时，聊天等待卡片显示「正在后台推演比赛并生成回答」，前端等待上限按模型单次超时的两倍计算；`/api/v1/model` 返回 `analyst_pass`，格式不符时按配置状态异常处理。`/records` 是注单记录：手动记录已经下注的比赛，读写 `/api/wagers`，数据存 PostgreSQL；不再生成预测。原全场让分试点移到 `/records/spread-pilot`，仍写本机试点 SQLite，页面结构与行为沿用旧版。效果统计默认展示试点台账指标，演示数据要显式开启；分析师只读报告从聊天卡、时间线和策略研究区展开。聊天、盘口、长期记忆、本机偏好与模型管理沿用既有入口。 |
| 验证程度 | 2026-12-17 工作区与本机部署检查见本页首节。历史记录如下。2026-12-16 两段式改动后 `npm run type-check` 通过；2026-12-15 前端生产构建通过；分析师报告的接口测试另见[分析师子块](analyst.md)，已做独立代码复核。部署后用 Chrome 390/1440 像素核对本机旧卡、终场和固定研究批次，另在同版隔离容器核对 V2 聊天重放、存档和预测事件。2026-12-12 生产构建、组件导入与焦点样式检查通过。隔离 Docker 和 PostgreSQL `0004` 上，从静态欢迎页点击「进入系统」，完成记一笔、刷新、订正、结算、筛选和试点页往返。320 至 1440px 的 15 个宽度验证了无横向溢出、时钟和「详情」可见。无头 Chromium 使用 `--disable-webgl` 验证静态欢迎页，3D 场景和真机触屏未在本轮验收。 |
| Git 基准 | 注单记录与试点拆分为 `6ebf937` 加本轮未提交改动；其他范围见各历史记录。 |

## 负责什么

Vue 3、TypeScript 与 Vue Router 分别负责页面、类型检查和导航。聊天在 `/`，比赛在 `/matches`，今日预测在 `/predictions`；卡片选场只传比赛和平台标识，报价由后端加载。`/records` 手动记录已经下注的比赛与成交信息，经 `/api/wagers` 读写 PostgreSQL；全场让分试点在 `/records/spread-pilot`，仍写本机试点台账。`/statistics` 默认展示试点台账指标（`?demo=1` 才是演示）。长期记忆可读取并管理本机库，演示由用户显式开启。

不在本块：启动页 `/welcome` 与篮球比赛见 [frontend-game](frontend-game.md)；调用日志页 `/logs` 见 [调用日志](logs.md)。

## 到哪里找实现

| 源码或配置 | 入口或关键符号 | 用途 |
| --- | --- | --- |
| [main.ts](../../frontend/src/main.ts) / [App.vue](../../frontend/src/App.vue) | `AppShell` / `Transition` / `KeepAlive include="ChatView"` | 装入外壳和当前页面，页面间短淡入；只缓存聊天页；`meta.fullscreen` 的页面不套外壳 |
| [router/index.ts](../../frontend/src/router/index.ts) | `routes` / `beforeEach` / `afterEach` | `/` 聊天、`/welcome`、`/matches`、`/predictions`、`/records`、`/records/spread-pilot`、`/statistics`、`/memory`、`/logs`、`/settings` 与 404；首次打开先到启动页；标签页标题为“`meta.title` · DogHunt” |
| [AppShell.vue](../../frontend/src/components/layout/AppShell.vue) / [layout/](../../frontend/src/components/layout/StationRail.vue) | `StationRail` / `StatusStrip` / `CommandPalette` / `ShellBackdrop` | 外壳挂载时只读检查后端、模型配置、盘口快照；窗口重新获得焦点且距上次超过 60 秒时再查后端；Ctrl/⌘+K 命令面板（搜索框自身无 outline，焦点靠 `.palette-search:focus-within` 的底边与内阴影）；侧栏七个工位（含今日预测）加底部“调用日志”“返回指挥室”，窄于 1000 像素只留图标，窄于 700 像素变成底部标签栏 |
| [shell/backdrop.ts](../../frontend/src/shell/backdrop.ts) | `createBackdrop` | 原生 WebGL 落雨夜景背景（不引入 three.js），关闭或不可用时为静态渐变 |
| [stores/system.ts](../../frontend/src/stores/system.ts) | `health` / `model` / `board` / `now` / `refreshBoard` | 共用运行状态与每秒时钟；快照超过 15 分钟标“待更新”；手动更新间隔 60 秒；只有 `refreshBoard` 消耗盘口额度 |
| [preferences.ts](../../frontend/src/stores/preferences.ts) / [demo.ts](../../frontend/src/stores/demo.ts) / [records.ts](../../frontend/src/stores/records.ts) | `preferences` / `demoEnabled` / `boardIsDemo` / `predictionRecords` | 本机偏好、演示开关，以及预测记录和统计共用的演示数据入口 |
| [oddsSelection.ts](../../frontend/src/stores/oddsSelection.ts) | `oddsSelection` / `sampleChatRequested` | 内存里的选场（比赛 id、平台 key、标签），不存报价、不持久化 |
| [client.ts](../../frontend/src/api/client.ts) / [health.ts](../../frontend/src/api/health.ts) / [odds.ts](../../frontend/src/api/odds.ts) | `getJson` / `postStream` / `TraceError` / `traceOf` / `getOdds` | GET 5 秒超时；`postStream` 读 SSE 并返回调用编号；失败时抛带编号的 `TraceError`；盘口读取 5 秒、更新 25 秒超时 |
| [chat.ts](../../frontend/src/api/chat.ts) / [chatEvents.ts](../../frontend/src/api/chatEvents.ts) / [types/api.ts](../../frontend/src/types/api.ts) | `getModelStatus` / `streamChat` / `ChatHandlers`；`isChatResponse` / `analysisCards` / `toolRun` / `AnalysisCard` / `AnalysisLean` / `ModelStatus.analyst_pass` | 聊天流式请求与模型状态核对（`getModelStatus` 校验 `analyst_pass` 布尔值）；SSE 各事件的解析校验单独放在 `chatEvents.ts`（格式不对就丢弃，半截数据不进界面），日志页存档也复用它 |
| [ChatView.vue](../../frontend/src/views/ChatView.vue) | `send` / `newChat` / `partial` / `liveCards` / `liveTools` / `mergeTool` / `errorTrace` / `waitSeconds` | 聊天状态与发送逻辑；两段式开启时等待超时按模型单次上限的两倍传给 `streamChat` 和等待卡片；`partial` 由 `useTypewriter` 提供，`liveTools` 边收边显示工具调用（按事件里的 `index` 配对开始与结束，老事件没有 `index` 时退回按名字顺序配对），完成后把工具、轮次、服务端耗时与首字延迟写进这一轮的 `meta` |
| [ToolTrace.vue](../../frontend/src/components/chat/ToolTrace.vue) | `ToolTrace` | 回答上方的工具条：正在查 / 耗时（不到 1 毫秒显示「<1 ms」）/ 没取到（失败带原因），工具名配成中文 |
| [useTypewriter.ts](../../frontend/src/composables/useTypewriter.ts) | `useTypewriter` | 把收到的文字按帧摊开显示：`push` 进缓冲、`flush` 一次补齐、`reset` 清空；系统开启“减少动态效果”时直接整段显示 |
| [components/chat/](../../frontend/src/components/chat/ChatTurn.vue) | `ChatTurn` / `ResultCard` / `AnalysisCards` / `decisions.ts` / `ChatComposer` / `ChatWaiting` / `ChatWelcome` / `ChatContext` / `ChatHologram` / `markdown.ts` / `types.ts` | 一条发言、结果卡（V2 单场默认展示综合预测及比赛依据。盘口判断可随完整分析展开。`decisions.ts` 隐藏和解析文末记录行。`AnalysisCards` 用于日志存档）、输入区、等待卡片（两段式开启时标题改为「正在后台推演比赛并生成回答」）、起始画面、右侧资料栏、装饰战术板、安全的 Markdown 排版、`Turn` 类型与 `MAX_QUESTIONS = 20`；输入框自己关掉了 outline，靠 `textarea:focus-visible` 画 2px 青色内描边 |
| [MatchesView.vue](../../frontend/src/views/MatchesView.vue) / [components/odds/](../../frontend/src/components/odds/MatchBoard.vue) | `MatchBoard` / `NextTip` / `MatchCard` / `MatchDrawer` / `LineStrip` / `useMatch.analyze` / `lineSpread` | 比赛页：筛选分组、下一场开赛、卡片、全部报价抽屉、各平台盘口分布 |
| [PredictionsView.vue](../../frontend/src/views/PredictionsView.vue) / [components/predictions/](../../frontend/src/components/predictions/PredictionGameCard.vue) / [api/predictions.ts](../../frontend/src/api/predictions.ts) | `PredictionsView` / `PredictionGameCard` / `MarketDecision` | 今日预测页：默认只读展示当前美东日赛程、规则结论、锁定状态与 AI 复核；显示自动调度开关、最近刷新和当天复核次数，刷新按钮提示取盘口与模型额度消耗；顶部可切「手动查看 · 只读」，选择已保存美东比赛日、按比赛筛选并回看规则结论与 AI 复核，空/错误态可重试，切回当前日不串值；入口接入侧栏、状态条与命令面板 |
| [RecordsView.vue](../../frontend/src/views/RecordsView.vue) / [records/WagerDrawer.vue](../../frontend/src/components/records/WagerDrawer.vue) / [SpreadPilotView.vue](../../frontend/src/views/SpreadPilotView.vue) | `WagerDrawer` / `WagerFields` / `WagerSnapshot` / `wagerDisplay.ts` / `detailLabel` / `focusRow` / `api/wagers.ts` | 注单记录：按美东比赛日分组的正式列表、日期与状态筛选、记一笔、详情、订正、标记结算；`WagerFields` 默认从「比赛与盘口」的 `board` 选场（选中后显示推导的比赛日与北京时间，快照过期提示），已存赛程与手动录入作备选，`WagerDrawer` 在来源切换时按需重读，`WagerSnapshot` 显示服务器已保存值；成功写入后按返回 id 定位该行并把焦点放到「详情」。`SpreadPilotView` 只承载原试点组件和返回链接 |
| [RecordsView.vue](../../frontend/src/views/RecordsView.vue) / [records/](../../frontend/src/components/records/RecordDrawer.vue) / [StatisticsView.vue](../../frontend/src/views/StatisticsView.vue) / [stats/](../../frontend/src/components/stats/EquityChart.vue) | `RecordDrawer` / `recordsToCsv` / `HitRing` / `OutcomeBars` / `WeeklyBars` / `EquityChart` / `equity.ts` / `ConfidenceCalibration` / [ChatUsage.vue](../../frontend/src/components/stats/ChatUsage.vue) | 记录演示分支（`?demo=1`）的列表、详情与 CSV；统计指标、结算分布、周表现、累计盈亏图；页顶「按把握档位的命中率」与「聊天的成本与延迟」读真实聊天归档（`calibration.ts`、`chatUsage.ts`）；校准表首列不换行、命中率格里的胜负走单独占一行，768 宽也不会把「合计」拆成两行 |
| [scripts/check-component-imports.mjs](../../frontend/scripts/check-component-imports.mjs) | `check:components` | 扫 `src/**/*.vue`，模板里用到的 PascalCase 组件必须有导入（`vue-tsc` 与 `vite build` 都不报未解析组件）；内置容器与 `RouterLink`/`RouterView` 走白名单 |
| [scripts/check-focus-ring.mjs](../../frontend/scripts/check-focus-ring.mjs) | `check:focus` | 扫 `src/**/*.{vue,css}`，把输入控件原生 outline 关掉的规则必须在同一文件给出 `:focus-visible` 或外层 `:focus-within`（构建不检查样式语义，键盘焦点容易悄悄丢） |
| [useRecordScope.ts](../../frontend/src/composables/useRecordScope.ts) / [RecordFilters.vue](../../frontend/src/components/records/RecordFilters.vue) | `filters` / `records` / `query` / `reset` | 记录与统计共用筛选，经地址参数跨页携带 |
| [domain/](../../frontend/src/domain/settlement.ts) | `settle` / `summarize` / `equityCurve` | 按需求文档第 13、14 节结算赢输走盘、固定 1 单位模拟盈亏、命中率与 95% 区间、ROI、覆盖率；不依赖界面 |
| [MemoryView.vue](../../frontend/src/views/MemoryView.vue) / [components/memory/](../../frontend/src/components/memory/MemoryRack.vue) | `MemoryRack` / `MemoryInspector` | 长期记忆机柜、子块详情与操作、维护记录 |
| [SettingsView.vue](../../frontend/src/views/SettingsView.vue) / [ModelSettings.vue](../../frontend/src/components/settings/ModelSettings.vue) | `recheck`、`restore`、`ModelSettings` | 运行状态、本机显示偏好和聊天模型配置 |
| [demo/](../../frontend/src/demo/league.ts) | `demoBoard` / `demoRecords` / `demoMemory` / `demoTranscript` | 虚构“沙盘联赛”：十支球队、“演示平台 A–F”、盘口快照、约四个月记录、记忆块、示例对话，固定种子生成 |
| [components/common/](../../frontend/src/components/common/SideDrawer.vue) / [styles/](../../frontend/src/styles/tokens.css) | `SideDrawer` / `DemoRibbon` / `EmptyState` / `TeamMark` / `tokens.css` / `ui.css` | 焦点不外漏的抽屉、演示提示带、空状态、球队铭牌；设计变量与共用面板、按钮、表格 |
| [vite.config.ts](../../frontend/vite.config.ts) / [package.json](../../frontend/package.json) | `proxy` / `scripts` | 开发与预览时 `/api` 转到后端（默认 `http://127.0.0.1:8000`）；`build` = `vue-tsc --noEmit` + `vite build` |

## 输入、输出和依赖

- 输入：页面地址、聊天输入与按钮、选场、筛选与偏好操作。
- 输出：运行状态、聊天回答与分析卡、盘口显示、演示数据页面、CSV 导出、本机偏好。
- 依赖：[后端](backend.md) 的 `GET /api/v1/health`、`GET /api/v1/model`、`POST /api/v1/chat/stream`、`GET /api/v1/odds`、`POST /api/v1/odds/refresh` 和日志接口；后端每个响应带 `X-Trace-Id` 调用编号。配置见 [前端配置示例](../../frontend/.env.example)；真实 Key 不进前端，也不放进会公开给浏览器的 `VITE_` 变量。

## 已实现与缺口

| 能力 | 当前情况 | 依据 |
| --- | --- | --- |
| 外壳与导航 | 七个工位加 `/logs`；状态条显示快照采集时间、模型配置、后端连接（点击重查，未连接时变红、原因在悬停提示）、北京时间，用演示数据时多一个标记；命令面板可跳页、切换偏好、重查连接 | `AppShell.vue`、`StatusStrip.vue`、`CommandPalette.vue` |
| 今日预测（2026-12-19，工作区改动） | `/predictions` 默认显示当前美东日赛程、规则/AI 状态与失败原因；自动调度关闭时只显示规则结论。顶部可切「手动查看 · 只读」选择已保存比赛日回看 4 场记录并切回；单场筛选、空/错误态与已生成 AI 卡片未做浏览器验证。刷新按钮明确提示会取盘口、消耗额度并在赛前窗口可能触发模型；不伪造成已锁定结论。544px 浏览器核对当前等待态与手动回看，未做 1280+ 桌面与真实模型调用 | `PredictionsView.vue`、`PredictionGameCard.vue`、`MarketDecision.vue`、`api/predictions.ts` |
| 聊天：发送 | 每次由后端读最新保存快照；选场时只用该比赛该平台，用户发言下显示选场标签（发给后端的内容附 `SELECTION_MARK` 原文）。Enter 发送、Shift+Enter 换行，输入法组字（`isComposing` 或 `keyCode 229`）不发送；发出即清空，失败时问题放回输入框；等待中不能重复提交，不自动重试；超过历史窗口后自动摘取早期要求 | `ChatView.send`、`ChatComposer.vue`、`types.ts` |
| 聊天：逐段显示 | `streamChat` 读 SSE：`delta` 交给 `onText`，`tool` 交给 `onTool`（实时工具条），`analysis` 交给 `onAnalysis`，`done` 为最终结果（含 `elapsed_ms`/`first_token_ms`/`rounds`/`tools`），`error` 抛错。文字先进 `useTypewriter` 的缓冲再按帧摊开（整批约 1.2 秒显示完、每帧至少 2 字），回答完整到达时一次补齐——上游常把整段回答放进一个 `delta`，直接拼接会一次性蹦出全文。生成中的回答标“生成中…”、不能复制；完整完成才进入聊天记录，中途失败丢弃半截内容；用户停在底部附近（160 像素内）才跟随滚动 | `api/chat.ts`、`ChatView.followEnd` |
| 聊天：结果卡（2026-12-16，工作区改动） | 回答顶部用 `ResultCard` 展示服务端分析结果：每个玩法一行，显示倾向与盘口线、主队视角估计、盘口线与高出/低于盘口线差值；数值依据盘口差着色，程序观望时说明「想等更好的线」。后台推导（区间、样本、情景、置信原因、缺失资料清单）不直接展示。V2 卡在带 `requestId` 且非流式时提供「查看分析依据」折叠，按事件与轮次读取分析师报告，失败显示中文提示；正文隐藏文末机器记录行，复制也不带出。无卡或旧版卡按原字段展示，卡片无效不影响正文。662px 预览核对，未在手机宽度核对 | `ResultCard.vue`、`decisions.ts`、`ChatTurn.vue`、`AnalystDisclosure.vue`、`api/chatEvents.ts`、`types/api.ts` |
| 聊天：分析卡（存档，2026-12-13，6ebf937 加工作区） | 日常聊天已改用上一行结果卡；`AnalysisCards` 现只用于调用日志中的聊天存档（选中存档编号时展开分析师报告）。`analysisCards` 分版本解析 SSE 与日志：原卡保留原档位；V2 让分、总分分别展示实际报价、独立估计、观望原因、压力情景和历史误差区间。无区间留空，观望不映射成小分，卡片无效不影响文字。离线回放已用赛前快照渲染。 | `api/chatEvents.ts`、`components/chat/AnalysisCards.vue`、`types/api.ts` |
| 聊天：其他 | 回答按 Markdown 排版，只生成文字节点和固定标签，不执行 HTML，链接只收 http/https；回答显示模型、等待秒数、token 用量；问题和回答都有复制按钮（用户发言只复制问题原文）；起始画面有三条点一下填入的问题和最近四场选场；右侧资料栏显示快照状态、当前选场报价、本轮次数与 token，窄于 1180 像素收进“本次资料”抽屉；发送失败提示后附调用编号链接 | `markdown.ts`、`ChatTurn.vue`、`ChatWelcome.vue`、`ChatContext.vue`、`TraceLink.vue` |
| 示例对话 | 演示盘口上点“交给 AI 分析”时显示一段虚构两轮问答，标“没有调用模型”，不能接着问；转到真实选场时清掉，虚构内容不进真实请求 | `useMatch.analyze`、`ChatView.vue`、`demo/transcript.ts` |
| 盘口与后台资料状态（2026-12-16） | `OddsBoard.extras` 返回后台四步最近一次状态；更新盘口成功但后台资料（赛程/伤病/球队效率/整季比分）有失败项时，比赛页显示 `alert--warn`：「盘口已保存，但后台资料有 N 项未更新：…，相关分析会按旧快照或缺失处理，请稍后重新更新或先手动核实」；`demoBoard` 补 `extras: null` 适配类型 | `MatchBoard.vue`、`types/odds.ts`、`demo/board.ts` |
| 比赛与盘口 | 进入页面读一次本机快照；按北京时间筛选今天、明天、近 7 天（默认）、全部；“下一场开赛”带倒计时；盘口分布条只归类计数，不求平均；全部报价抽屉；卡片默认平台先看偏好，没有时用数据源第一家；“更新盘口”手动触发，60 秒冷却，成功时显示消耗的 credits；失败保留原快照并附调用编号；没有真实比赛且演示打开时用演示盘口 | `MatchBoard.vue`、`NextTip.vue`、`LineStrip.vue`、`MatchDrawer.vue`、`useMatch.ts` |
| 注单记录 | 只列 PostgreSQL 里的手动注单，不生成预测。按美东比赛日分组并倒序；比赛日与结算状态筛选走接口，切换筛选时旧结果标出所属范围，读取失败保留原列表并可重试；分页「加载更多」合并同一天。每一笔显示对阵、北京时间、玩法、下注内容、盘口、成交赔率、金额与币种、结算状态；缺失值写「—」。记一笔默认从「比赛与盘口」的最新快照选场（下拉带比赛数量与已选比赛推导的比赛日；盘口空/失败给出去更新盘口、改用已存赛程或手动录入的出口；快照过期时同样拦在保存前，提交按钮置为不可用并提示更新盘口或换来源），已存赛程与手动录入仍保留，成交字段与备注都可留空；保存成功按返回 id 定位并聚焦该行「详情」，筛选挡住时明确调整。详情里分「订正」「标记结算」两步，订正预填已保存值，并发冲突要求先「读取最新记录」；`?demo=1` 仍是旧演示记录分支 | `RecordsView.vue`、`WagerDrawer.vue`、`WagerFields.vue`、`WagerSnapshot.vue`、`wagerDisplay.ts`、`api/wagers.ts`、`types/wagers.ts` |
| 全场让分试点 | 从注单记录页的「全场让分试点 ↗」进入 `/records/spread-pilot`，页面沿用原试点界面：「今日候选」区分美东清单日期、赛程覆盖日期、北京时间的采集与锁定时窗，清单未可用时显示原因；`ready` 才能锁定，锁定请求带当前展示来源指纹。台账区显示正式与诊断记录，并区分未开赛、缺赛后快照、等待终场、比分就绪或需核对；比分就绪才显示「结算」。详情保留锁定时的报价、结算和来源依据；侧栏「注单记录」保持高亮，页头有「返回注单记录」 | `SpreadPilotView.vue`、`SpreadPilotCandidates.vue`、`SpreadPilotRecords.vue`、`RecordDrawer.vue`、`api/spreadPilot.ts` |
| 效果统计 | 首屏先读正式台账：方向胜率、模拟净盈亏、同样本平均误差（试点 vs 盘口）、锁定覆盖率。没有已结算比赛也可看覆盖率，结算 1 至 39 场显示小样本提醒。聊天分析卡校准和用量在独立区域。页头可跳记录页；只有显式 `?demo=1` 才显示演示命中率、模拟盈亏、走势和明细 | `StatisticsView.vue`、`SpreadPilotScore.vue`、`components/stats/` |
| 长期记忆 | 默认使用本机 API：列表、详情、加载/空/错误、编辑/确认/停用/忘记/恢复、维护记录及来源聊天编号；显式演示只保存在本页内存 | [MemoryView.vue](../../frontend/src/views/MemoryView.vue) · [memory.ts](../../frontend/src/api/memory.ts) |
| 设置 | 运行状态（含后端往返毫秒）可一键重查，只读本机后端；赔率格式、默认平台、动态背景、演示数据即时生效并存 localStorage，可恢复默认；本机开发可在模型管理中保存、编辑、切换、删除聊天模型配置，或使用后台默认 | `SettingsView.recheck` / `restore`、`preferences.ts`、`ModelSettings.vue` |
| 演示数据 | `DEFAULTS.demo = 'auto'`，但记录页和统计页都要 `?demo=1` 才进演示分支，所以默认是真实数据。注单记录的正式列表不受演示开关影响，始终读 PostgreSQL；演示分支只显示旧版虚构记录。关闭演示会隐藏演示入口；本机台账及记忆仍可使用。比赛页有真实数据时优先真实 | `stores/demo.ts`、`stores/records.ts` |
| 界面样式 | 暗室取向：近墨色底，冷光强调（变量仍叫 `--cyan`）、黄铜提醒（仍叫 `--amber`），圆角 2–3 像素，读数用 `--font-num`；不用外发光、渐变字、斜切色块，眉题为“序号 + 工位名”；只留承载信息的动效；全息感留在起始画面战术板、下一场开赛投影、面板四角标记和选中亮线 | `styles/tokens.css`、`ui.css`、各组件样式块 |
| 调用日志 | 见 [调用日志](logs.md) | `LogsView.vue`、`components/logs/` |
| 未接入的旧文件 | `features/reviews/`、`features/statistics/`、`data/recordPreview.ts` 不被任何路由或页面引用；`shell/countUp.ts` 的 `useCountUp` 与 `client.ts` 的 `postJson` 已导出但没有调用方 | 2026-11-15 全文搜索引用 |

## 验证记录

2026-12-12 注单布局复核。`RecordsView.vue` 按列表容器宽度切换六列、紧凑六列和两列，长玩法与数字可换行。`StatusStrip.vue` 让快照和模型文字在空间不足时缩短显示，时钟和当前位置保持可见。隔离 Docker 的生产镜像与 PostgreSQL `0004` 上，浏览器用合法长文本和数字试录，15 个测试宽度的页面与列表横向溢出均为 0。在 768px 打开「详情」并完成订正和结算，接口写入返回 201、200、200，数据库读回版本 3。

2026-12-01：`make build` 完成，隔离本机浏览器走真实配置 API 验证预设、自定义保存、刷新读回、启用、恢复后台默认、删除及键盘退出。检查了 1280 像素宽桌面、390 像素宽窄屏和短屏键盘滚动。供应商使用测试数据。

| 日期 | 方式或命令 | 实际结果与边界 |
| --- | --- | --- |
| 2026-12-19 | 今日预测页：`npm run type-check`、`check:components`、`check:focus`、`npm run build`；浏览器从 `/welcome` 进入 | 类型检查、组件导入检查、焦点检查、生产构建通过。浏览器连接隔离 API：开放日 2026-12-19 实际返回并展示 4 场比赛；接口明确等待时展示等待态且不展示旧比赛；旧日期 409 不会把页面打成旧日数据；从 `/welcome` 进入返回正常，默认窄屏无横向溢出且无控制台错误。刷新按钮未触发真实付费调用，未做真实模型自动采样；真实自动调度待试点窗口验收。 |
| 2026-12-16 | 聊天结果卡：`npm --prefix frontend run build`（含 `vue-tsc --noEmit`）、`npm --prefix frontend run check:components`、662px 临时预览页 | 类型检查与生产构建通过，组件导入检查通过。预览确认结果卡显示让分「略倾向 马刺 -4.5」/ 估算 +6.2 / 盘口 马刺 -4.5 / 高出盘口线 +1.7 更看马刺，大小分估算 226.8 / 总分线 224.5 / +2.3 更看大分；正文不再出现末尾记录行，「查看分析依据」折叠可打开并在接口失败时显示「读取分析报告失败（HTTP 502）」。未在手机宽度核对，未接真实后端跑完整流式会话 |
| 2026-12-12 | 记一笔接盘口：`coding_check` 的 `frontend-build`、`frontend-component-imports`、`frontend-focus-ring`；`coding_check action=browser` 在隔离 `vite preview` + 真实 PostgreSQL 上跑三步 | 生产构建通过（`RecordsView` 39.62 kB / `stage` 705.53 kB）；组件导入与焦点检查（63 文件）通过。浏览器 7 步全过：抽屉默认来源「比赛与盘口」，下拉只有 `SAS vs BOS · 12/12 09:10（北京时间） · 美东 2026-12-11`，命中后派生行显示比赛日与北京时间，快照过期提示可见，保存后列表出现新行且计数变 2。未在 Safari 或手机上复查 |
| 2026-12-12 | 盘口快照过期硬拦（前端部分）：`coding_check` 的 `frontend-build` | 生产构建通过。`WagerDrawer` 在来源为「比赛与盘口」且 `board.stale` 时把提交按钮置为 `aria-disabled` 并在 `proceed` 提前返回，`WagerFields` 的过期提示改为不能按这场保存、先更新盘口或换来源，`api/wagers.ts` 增补 `game_stale`／`odds_stale` 文案。该分支未在浏览器里跑过（当前真实快照已过期，需重跑隔离环境才能复现），只做了构建与代码核对 |
| 2026-12-12 | 注单记录：`npm run type-check`、`npm run build`、`frontend-component-imports`、`frontend-focus-ring`；隔离 Vite 开发服务器 + 一次性 PostgreSQL 0004，无头 Chromium 驱动真实表单 | 类型检查与生产构建通过（注单记录 35.56 kB、试点页 17.92 kB 两个 chunk）；组件导入（组件导入检查通过）与焦点检查（63 文件）通过。浏览器走通：从已存赛程选中 `SAS vs BOS`（北京时间 12/12 09:00）保存 `让分 / 凯尔特人 -3.5 / -3.5 / 1.91 / 100 CNY`，收到「已保存注单」，焦点落在该行「详情」，分组标题 `2026-12-11（美东） 1 笔`，抽屉关闭；刷新后记录仍在（来自 PostgreSQL）；详情显示全部字段与「订正」「标记结算」，改判「赢」后行内状态更新；按「输」筛选出现「没有符合筛选条件的注单」，清除筛选恢复；375 像素两列布局、无横向溢出；`/records/spread-pilot` 标题、返回链接与侧栏高亮正确，`?demo=1` 仍显示「预测记录（演示）」。控制台只有无头环境创建 WebGL 失败的提示（启动页 3D 用 `--disable-gpu` 不可渲染），页面按设计降级，没有其它脚本错误。未点「进入系统」（用 `sessionStorage` 放行），未在真机或读屏软件复核 |
| 2026-11-15 | `npm --prefix frontend run build`（`vue-tsc --noEmit` + `vite build`） | 本轮重跑通过，`295 modules transformed`，HEAD `03881cc`，无未提交前端改动 |
| 2026-11-15 | 聊天分析卡：浏览器连运行中的后端与真实盘口，发送“分析全部比赛” | 发送后约 0.11 秒出现 5 张分析卡，早于模型文字；控制台无报错；`/logs` 的聊天存档页签显示同样的卡。调用了一次真实模型；格式错误的 `analysis` 数据被丢弃这一支没有在浏览器里触发过，只看了代码 |
| 2026-11-15 | 调用日志页（292 modules，浏览器连 8000 后端） | 通过，详情见调用日志子块 |
| 2026-11-14 | 累计盈亏图重做：`npm --prefix frontend run build`；无头 Edge 打开 `/statistics`（后端一律不通，用演示数据） | 构建通过（272 modules）；默认期末 +6.34，与“模拟净盈亏”一致，且等于让分 +2.93 加大小分 +3.41；悬停合计等于两部分之和；只看让分时一张图；键盘 ← 逐日移动；1440 / 1280（2 倍）/ 390 宽无横向溢出、无 pageerror。未用读屏软件，未在触屏实机试拖动 |
| 2026-11-14 | 界面样式统一：构建；无头 Edge 加模拟接口截图 | 构建通过（268 modules）；六个内页、404、启动页 1440 宽逐页看过，部分页另看 900 / 390 宽，无溢出、无 pageerror；未重测交互，未连真实后端 |
| 2026-11-13 | 聊天逐段显示：构建；浏览器连临时模拟后端（只推固定文字） | 构建通过；先等待卡片，约 1.5 秒后出现“生成中…”，文字 20 → 52 → 86 → 120 递增，完成后进入记录；模拟中途 error 时半截回答消失、问题回填；未测 Safari 与手机 |
| 2026-11-13 | Enter 发送与用户发言复制：`type-check`；浏览器拦截聊天请求 | 通过；Shift+Enter、`isComposing`、`keyCode 229`、纯空格不发请求；复制不含选场；未在真实中文输入法与 Safari 实机测 |
| 2026-11-13 | 深色三页切换：构建（268 modules）；Chromium 模拟接口 | 默认 95 条 / +6.34 单位，让分 48 条 / +2.93，CSV 48 行带虚构标记，跨页一致；结算状态、抽屉 Tab/Esc、图表方向键、偏好保留、关闭演示通过；1440 / 390 宽无溢出 |
| 2026-11-13 | PR #2 审查：构建（255 modules）；Chromium | 聊天切页保留、HTML 不执行、所选平台请求正确、示例历史不混入真实请求；未验证真实接口与手机 |
| 2026-11-11 | 骨架与首页盘口、独立比赛页：`npm run build`；浏览器 | 构建通过（52 → 66 modules）；健康检查经转发 HTTP 200；真实点击更新盘口得到 14 场、消耗 2 credits；选凯尔特人对猛龙 DraftKings 后模型回答 `-7.5 / +7.5`、总分 `216.5` 与页面一致；见 [独立比赛页交接](../handoff/2026-11-11-独立比赛页与AI盘口联动.md) |

启动与构建入口为根目录 `make frontend`、`make build`，前置依赖见 [README](../../README.md)。

## 限制、未决事项与下一步

- “后端已连接”只代表健康检查成功；“模型已配置”不是在线探测，打开页面不会调用付费模型。
- 盘口仍须手动更新；分析卡来自后端，前端不改算。可选 Agent 只补查限定的时效事实，见 [聊天](chat.md)。
- 今日预测页的自动调度默认关闭。本机 Docker 已开启赛前和赛后 AI，真实窗口取数与模型结果待核对。
- 当前标签页缓存已完成问答和草稿，支持停止接收、查完整归档。关闭标签页后未归档内容可能丢失。
- 试点台账网页与 CLI 都能锁定、结算、建清单，两边共用同一判据；网页仍限全场让分。聊天预测归档代码默认关闭，日常版已开启。赛后可手工刷新本机终场、保存复盘。赛果定期同步与多人隔离待实现。浏览器覆盖范围见[复验记录](../../.design/doghunt/REVIEW.md)。模型管理限本机开发模式。显示偏好保存在浏览器中。
- 开发预览转发不等于生产部署方案。界面未经负责人或美术评审；未在手机实机、Safari、Firefox 上全面验证；没有 Bahnschrift 时读数字体退回正文字体。
- 手机宽度下侧栏收为底部标签栏（今日预测在列），`/logs` 仍只能输入地址进入。
- `TeamMark.vue` 文件头注释仍写“斜切牌子”，样式已是左侧队色的平铭牌；属注释过时，未改代码。
- 建议（未执行）：旧文件 `features/`、`data/recordPreview.ts`、`useCountUp`、`postJson` 的去留由负责人决定。

## 历史

- 2026-11-11：项目骨架、真实模型聊天接入、首页盘口（后改为独立 `/matches` 页，卡片选场带进聊天，报价由后端从磁盘读取）。项目独立模型 Key 已验证（见 [专用 Key 交接](../handoff/2026-11-11-项目专用模型Key验证.md)）。
- 2026-11-12：记录、统计、设置先后做过浅色版（个人选场复盘、复盘档案、浅色统计、设置按钮框架，交接见 `docs/handoff/2026-11-12-*`）；同日内页整体重做为延续启动页的深色控制台，PR #2 合并时三页先采用远端浅色版。删除了 `FeaturePlaceholder.vue`、`BackendStatus.vue`、`useBackendHealth.ts`，连接检查并入 `stores/system.ts`；`index.html` 加深色底防闪白。当时发送方式是 Ctrl/⌘+Enter（考虑发送要花钱）。
- 2026-11-13：用户要求三页切到深色另一版；现有历史里没有完整的另一版，用保留的组件、数据和领域计算重建入口，不宣称逐字恢复。外壳移除 `lightPage`。聊天改为逐段显示、Enter 发送、用户发言加复制按钮。
- 2026-11-14：界面样式统一（使用者要求“保留全息感，去掉过重的 AI 味和浮躁感，有运筹帷幄的感觉”，取向本地决定）。背景速度降到四成、灯火压暗，等待卡片去掉传球动画。累计盈亏图重做：原来三条线叠在一起不悬停读不到数，配色校验两条线色差只有 14.3（下限 15）；逐条画会因同日几场先后顺序画出假尖刺，所以改按结算日累计；小图不沿用整体纵轴，否则会被压成平线。
- 2026-11-15：调用日志页上线（`TraceError`、错误提示附编号链接）；聊天加服务端分析卡；本块拆出启动页与比赛、调用日志两个子块。
