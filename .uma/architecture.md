---
artifact: architecture
status: draft
owner: architect
updated: 2026-12-11T16:10:40.931Z
---

# NBA 注单台账架构

版本 1 · 2026-12-12（北京时间）

## 系统边界与组件

Vue `/records` → 同源 `/api/wagers` → FastAPI 的路由、输入模式、领域服务与仓储 → 现有 PostgreSQL。快照适配器只读取现有本机赛程和盘口文件。创建、订正和结算仅人工触发，既有全场让分试点移到 `/records/spread-pilot` 并保留其原接口和 SQLite。效果统计、预测、演示、记忆和外部刷新不参与注单写入。需求见 [PRD](<.uma/prd.md#L10-L32>)。

- 前端使用独立 wager client 接收底部定义的 JSON，浏览器只见相对地址。后端在 `create_app()` 将专用 router 独立注册到 `/api/wagers`，现有 `/api/v1` router 原样。Vite 与 Nginx 已转发 `/api` 前缀。见 [应用入口](<backend/app/main.py#L132-L146>)、[客户端](<frontend/src/api/client.ts#L21-L52>)、[Vite](<frontend/vite.config.ts#L5-L21>)、[Nginx](<deploy/nginx.conf#L1-L29>)。
- 同步文件 I/O 与 SQLAlchemy 仓储走同步路由或线程池。一次写请求一个 `session_scope()`，先提交后发送成功。SQL/文件故障局限于本模块。见 [会话实现](<backend/app/db/session.py#L50-L75>)、[提交与回滚](<backend/app/db/session.py#L91-L114>)。

## 数据模型

新增 PostgreSQL 表 `wagers`，Alembic `0004` 的父 revision 为 `0003`。`id` UUID 主键，`client_request_id` UUID 唯一非空，`request_hash` 64 字符非空且创建后不变。`game_date` DATE 非空，`home_team`/`away_team` CHAR(3) 或等价类型非空且不能相同，`game_ref` VARCHAR(96) 可空，`commence_time` TIMESTAMPTZ 可空，`time_source` 可空且与开赛时间同空或同有。`market` VARCHAR(80)、`selection` VARCHAR(160)、`notes` VARCHAR(2000)、`currency` VARCHAR(3)、`line`/`odds`/`stake` NUMERIC(18,6) 可空。`status` 五值 CHECK，`revision` 正整数，`created_at`/`updated_at` TIMESTAMPTZ 非空，`settled_at` TIMESTAMPTZ 可空且当且仅当 pending 时为空。建立 `(game_date DESC, created_at DESC, id DESC)`、`(status, game_date DESC, created_at DESC, id DESC)` 复合索引。比赛索引非唯一，同场多笔。登记 ORM 模型，正常生产启动以 Alembic 迁移为准。见 [迁移环境](<backend/migrations/env.py#L9-L19>)、[现有 0003](<backend/migrations/versions/0003_memory_vectors.py#L5-L26>)。

## API 契约

基址 **`/api/wagers`**，无尾斜杠。所有日期 `YYYY-MM-DD`，所有时刻 UTC ISO 8601 并带时区。ID 为 UUID 字符串。状态 `pending|win|loss|push|void` 对应待结算、赢、输、走盘、作废。所有台账响应 `Cache-Control: no-store`。

| 方法和基址后缀 | 请求 | 成功响应 |
|---|---|---|
| GET 空 | `game_date?`、`status?`、`limit` 默认 50 范围 1–100、`offset` 默认 0 最小 0 | 200 `{items: BetRecord[], total: number}`，先筛选然后 `game_date DESC, created_at DESC, id DESC`，total 为筛选后总数 |
| GET `/games` | `game_date?` 默认服务器今日（America/New_York） | 200 `{game_date:string, games:Game[], availability:'available'\|'empty'\|'unavailable'}` |
| POST 空 | `{client_request_id:uuid, game:GameInput, ...Fields}` | 201 新建，200 同一请求重放，均直接返回 `BetRecord` |
| GET `/{id}` | UUID 路径参数，供订正、结算结果不确定时回读 | 200 `BetRecord` |
| PATCH `/{id}` | `{revision:integer, game?:GameInput, ...Fields}`，至少一个可改字段 | 200 `BetRecord` |
| PATCH `/{id}/settlement` | `{revision:integer, status:Status}` | 200 `BetRecord` |

```ts
// 所有展示球队字段均为 NBA 三字母码
// 来源为 null 时，页面展示时间未记录
// `game_ref` 的结构不是客户端接口
interface Game {
  game_ref: string
  game_date: string
  home_team: string
  away_team: string
  commence_time: string | null
  time_source: 'schedule' | 'odds' | null
}
type GameInput = {game_ref: string} |
  {game_date: string, home_team: string, away_team: string}
type Status = 'pending' | 'win' | 'loss' | 'push' | 'void'
type Fields = Partial<Record<'market' | 'selection' | 'line' | 'odds' | 'stake' | 'currency' | 'notes', string | null>>
interface BetRecord extends Required<Fields> {
  id: string
  revision: number
  status: Status
  game: Omit<Game, 'game_ref'> & {game_ref: string | null}
  created_at: string
  updated_at: string
  settled_at: string | null
}
```

创建可只提交 `client_request_id` 和 `game`。订正省略字段即保留，`null` 清空任一可选业务字段，`game` 只能整体替换。服务端拒绝未知字段和混合的 `GameInput`。文本剪去首尾空白，空白可选文本归 `null`，长度遵 DB 限制。手填双方都从 30 队中选择且主客不同，使用美东比赛日，手填时间和来源均为空。币种若填写须三个 ASCII 大写字母。十进制字符串用点号，至多 12 位整数和 6 位小数，无指数、特殊值或分隔符，也不收 JSON number。line 可带正负号，odds 保留用户录入的非零正负值，stake 须大于零。等值数字规范化为无指数、无末尾零的字符串，`-0` 归 `0`。业务可选项互不依赖，均显式回传 `null`。不推算收益或比分。

## 本机快照与比赛标识

- 从固定根读取新近的 `data/schedule/*/schedule.json` 与 `data/season/*/season.json`。以目标比赛日为单位，优先选最新合法且 `dates` 覆盖目标日的 schedule；只有目标日缺覆盖才用对应赛季当天的 season 行。按 provider 正整数 ID 去重。同一来源同一 ID 的互斥行跳过。只有候选存在才为 `available`；合法 schedule 明确覆盖但无可用候选为 `empty`；缺覆盖或文件损坏且无可用来源为 `unavailable`。至少提示手填入口。文件选择按解析后的采集时刻降序，同刻按路径固定排序。历史文件也是已保存的资料。
- 本地 schedule/season 规范行是 `{id,date,home,away,status}`，球队全名以现有 `TEAM_BY_ABBR` 反查。将带时区的 `starts_at`（若存在）或 ISO 字符串 `status` 转作 UTC，只有美国东部日期和行 `date` 相同才采用，来源 `schedule`。`Final` 等文字不是时间。候选缺时间时，仅在日期与主客队方向匹配、最新合法盘口快照恰好提供一个独立 NBA 比赛时补 `commence_time`、来源 `odds`。盘口不负责添加候选。表单和列表开球时间固定用北京时间显示，比赛日按 America/New_York 处理夏令时。见 [赛程格式与球队](<backend/app/services/odds/schedule.py#L17-L74>)、[赛季格式](<backend/app/services/odds/season.py#L75-L90>)、[现有盘口读取](<backend/app/services/odds/board.py#L44-L106>)。
- 参考字符串由服务器生成 `bdl:YYYY-MM-DD:<provider_id>:<digest16>`，digest 为规范 `[game_date,home_team,away_team,commence_time,time_source]` UTF-8 紧凑 JSON 的 SHA-256 前 16 个十六进制字符。候选稳定排序为已知开球 UTC 时间升序、未知开球在后、同值按 `game_ref`。提交只按固定根选取该比赛日快照并重新解析 reference。目标消失或映射改动返回 409，前端保留其他字段并请用户重新选场或手填。已有注单以首次提交或最新订正固化的比赛数据回读，编辑其他内容省略 `game` 时无需重查快照。无客户端文件路径，无联网。
- 本机 Boston 主场对 San Antonio 的 provider ID `25248214` 原始 `status` 是 `2026-12-12T01:00:00Z`。比赛日 `2026-12-11` 美东，页面显示北京 12 月 12 日 09:00。隔离验收可用同一映射或 fixture，日常库不自动生成该注单。见 [本机赛程示例](<data/schedule/20261211T153152Z-53fef5ee/schedule.json#L1794-L1799>)。

## 幂等、并发及失败模式

- 创建先规范化客户端业务意图（去除 UUID，省略可选值等同 null，保留 `game` 两种形态的区别），生成稳定 JSON 的 SHA-256。先按 `client_request_id` 查重，命中时比较原 hash，绕过快照变化。错过则解析必要快照字段并用 `INSERT ... ON CONFLICT (client_request_id) DO NOTHING RETURNING`。原子插入未获行时，在 PostgreSQL READ COMMITTED 的下一语句按相同 key 取赢家比 hash。相同 hash 重放返回 HTTP 200 与同一记录最新状态，异 hash 返回 409 `idempotency_conflict`。失败事务不占 key。前端第一次提交生成 UUID，禁用重复点击，网络结果不明时使用原 key 和原 body 明确重试，从成功响应或回读确认，另一条真实记录用新 UUID。
- 创建为 `pending`/`revision=1`、`settled_at=null`。订正与结算在同一 revision 空间做 `UPDATE ... WHERE id=:id AND revision=:revision RETURNING`，每个接受的写 revision +1，并且 `updated_at` 更新。缺行 404，revision 不匹配则 409 与 `current`。即使双方竞争的是不同字段也只有一方成功。结算状态可自由更正。变更为终态设置 `settled_at` 为服务器当前时间，返回 pending 清空。同状态再次确认保留既有 `settled_at`。订正不触发结算变化。PATCH 网络结果不明先重读并核对，不自动覆盖重试。
- 错误统一为顶层 `{detail:string, code:string}`，不回显原始输入。`revision_conflict` 附 `current:BetRecord`。代码为 `403 local_only`、`404 not_found`、`409 idempotency_conflict|game_stale|revision_conflict`、`413 payload_too_large`、`415 invalid_content_type`、`422 validation_error`、`503 storage_unavailable`。数据库/迁移差失以 503 报告，列表不能伪装为空。独立的比赛候选读取不依赖数据库，静态文件缺失时依上述 `availability` 规则降级。沿用 `X-Trace-Id`，日志仅保留路径、故障类别和调用编号，勿记注单明细、SQL 参数或凭证。见 [追踪中间件](<backend/app/core/trace_middleware.py#L26-L50>)。

## 安全与部署

- 单机单用户。读写均验证实际 ASGI peer 为环回 IP（含 `::1`）且规范 Host 为 localhost/环回。禁止采信任意来源直接提交的转发头。独立开发 Uvicorn 只绑定环回。现有 Docker 仅发布 127.0.0.1 网页端口，FastAPI 只有共享 Unix socket，Nginx 拒绝未知 Host 并覆盖 X-Forwarded-For/Proto，Uvicorn 的 wildcard proxy trust 依赖仅受控 Nginx 持有 socket 的部署前提。见 [Compose](<deploy/compose.local.yml#L18-L68>)、[Nginx](<deploy/nginx.conf#L1-L23>)、[Docker 启动](<deploy/backend.Dockerfile#L17>)。
- 拒绝浏览器 `Sec-Fetch-Site: cross-site` 或 `same-site`，只接收 `same-origin`、`none` 或未提供。GET 可不带 Origin，带有时须合法。POST/PATCH 需要 HTTP(S) 的环回 Origin，与 Host/scheme 匹配，或已知 Vite HTTP 来源 `localhost`/`127.0.0.1`/`[::1]` 的 5173、4173（Vite `changeOrigin` 会改 Host）。`http://127.0.0.1:4173` → Uvicorn 127.0.0.1:8016 是允许组合。Null、外站、非法 Host/Origin、缺失写 Origin 均 403。写限 `application/json` 和 16 KiB 流式实际字节数。API 不启用跨域许可。
- 发布前使用现有备份流程留可恢复备份，经 Alembic 运行增量 `0004`。正常应用回退保留新增表，避免销毁用户注单。仅在有备份且获得授权时执行会丢表的 `downgrade 0003`；隔离库允许往返测试，见 [存储运行说明](<docs/codebase/storage.md#L5-L16>)。

## 验证与交接

1. 离线单测覆盖美东 DST、北京跨日、来源无/坏、同日主客精确匹配、同值数字归一、nullable 清空、无效字段和 Host/Origin 否决，使用 fixtures 并捉取任何意外供应商调用。`backend-offline-tests` 与 `spread-pilot-tests` 保持通过。
2. `backend/tests/test_wagers_postgres.py` 对独立数据库跑真实 DDL、同 key 并发（两个事务只一条）、异 body 同 key 冲突、同场不同 key 两条、同 revision 并发修改/结算准确冲突、事务失败原样、筛选分页、重连和服务重启。严格命令要求 `DOGHUNT_TEST_WAGERS_POSTGRES_URL` 指向可丢弃库，`DOGHUNT_TEST_WAGERS_PREPARED=1` 只用于 runner 已准备迁移的库。无 pgvector 的隔离 PG16 可真实 upgrade 至 `0002`、stamp `0003`、验证 `0004` 的升级/回退/行为，报告该证据范围，不能替代真实 PG17+pgvector 的全链迁移、既有记忆集成和日常卷部署证据。完整运行需要真实扩展环境。
3. 前端构建与 `frontend-component-imports`、`frontend-focus-ring`。用普通浏览器通过受控 loopback 代理，在真实隔离 PG 上进入 `/records`，按实际会话的欢迎门禁完成导航，再验证选场与手填、仅比赛即可保存、成功后刷新回读、历史与状态筛选、订正冲突保留录入、人工结算、错误与空态、窄屏键盘、独立试点入口。阅读请求及数据库断言核对确实写入隔离库。
4. Lead 维护验收 runner、named check 与独立验证。实现方同步实际新增网址和代码地图，遵 [仓库协作规则](<AGENTS.md#L13-L31>)。这份草案的证据是本机源码与快照静态核对，测试运行和最终产品验收由实现和复核阶段记录。

## 2026-12-14｜效果统计与策略实验室架构交接

architect · 交接 v1（草案）。上文保留注单原设计。以下是基于源码的增量契约，不代表接口已注册、迁移已执行或研究已通过。[产品计划第 7 节](<../docs/plans/2026-12-14-效果统计与持续进化系统开发文档.md#联合开发顺序>)管产品依赖和验收；[实验室计划第 3、4 节](<../docs/plans/2026-12-13-预测策略实验室与迭代执行文档.md#与效果统计协同开发>)管研究进度、样本和采用门槛。两条线分别记录实测与启用，不互相抵扣。

### 分工与写入权

| 负责方 | 可并行的工作与依赖 | 唯一写入范围及交接 |
| --- | --- | --- |
| 注单与存储 | 1A-01 核对后按 1A-02 → 03 实施；一人维护迁移链及模型登记 | PostgreSQL 成交事实、核对历史、请求去重；向统计提供每笔当前有效核对，向预测提供可空参考 ID，不让评分改现金 |
| 统计与页面 | 1A-05 可与 1A-02 并行；1A-04 依赖 03，04 和 05 均通过后接 06。2-01/02 可在 1A-10 后另行推进 | 统计只读聚合，前端只消费范围、版本及样本，不按当前页重算。公共路由注册和访问边界由一人集成 |
| 正式预测与赛果 | 1A-10 后启动 1B；1B-08 后接 1C。1B-03 后评分与主动分析分类分头做 | 正式库分存比赛修订、赛前证据、赛果修订和评分。预测服务写判断，赛果服务追加修订；参考标记不建单 |
| 实验室与复盘 | 原 P0-08 独立执行；2-03 起按产品依赖提交案例，3-01 起接报告 | 研究库独占清单、实验结果与审核。产品只存个人复盘、任务号、批次、协议、假设 ID 和摘要引用；不得复制一套审批表。旧让分试点 SQLite 与历史校准另列 |

### 1A：核对事务与统计读模型

- **兼容基线。** [0004](<../backend/migrations/versions/0004_wagers.py#L15-L54>)、[模型](<../backend/app/models/wagers.py#L14-L54>)、[表单](<../frontend/src/components/records/WagerFields.vue#L27>)保留原始玩法、方向、线、赔率、金额、币种和备注。只选比赛即可保存。旧 `stake` 不推断为风险额；[旧结算](<../backend/app/repositories/wagers.py#L41-L55>)的 `settled_at` 是状态更新时刻，不代替实际结算。旧五态接口不确认现金。增量迁移仅加可空字段和新表，不改历史 ID、原值及空值；新单默认 CNY、美式，`amount_basis` 为 `risk`、`to_win` 或 `null`，未指定不换算，允许手填实际净额。
- **拟议 `POST /api/wagers/reconciliations`。** 预览只读，列范围、笔数、合计和差异；差异逐笔处理。提交携带请求 UUID、逐笔 ID 与 `revision`、状态、实际净额、风险额、真实结算时刻和理由。先查请求摘要，同键同内容重放原结果、异内容 409；同一事务按稳定 ID 顺序校验版本并递增，任一冲突整批回滚，返回冲突项。核对、订正、撤销均追加版本、操作者和操作时间，保留核算值与差额。影响结算的原字段修改或撤销使旧核对退出当前集，备注编辑不使其失效；比分修订只提示差异，不改已确认现金。
- **拟议 `GET /api/statistics/overview`、`/samples`、`/games/{id}`。** 周期预设与含首尾自然日的 `from/to` 互斥，按区时区转 UTC 左闭右开。固定今日与所选趋势分开。概览返回 `as_of`、各区 `scope`、统计版本、来源状态；明细传回同范围、版本、指标、筛选及游标，返回分子、分母、样本 ID、排除原因、总数和下一游标。版本过期拒绝拼页并提示刷新。汇总查全部有效行，不能受[列表上限 100](<../backend/app/api/routes/wagers.py#L42-L46>)限制。金额为十进制字符串，未知为 `null`，中间不舍入，逐笔理论净额四舍五入到分。
- **个人统计。** 北京实际结算日只合计已核对的 CNY 实际净额，缺日期单列。ROI 分子、分母同取已确认风险额和净额的赢、输、走盘，排除作废与待结算；缺风险额的已核对净额仍入总盈亏。命中率只计赢 /（赢＋输），走盘另列，零分母为空。曲线按真实结算时刻、稳定 ID 逐笔累计，日末取值；行为分析用成交时刻，不用美东比赛日替代。

### 1B–1C：证据、时点与评分

1. 内部比赛 ID 关联 `odds:`、`bdl:` 与手填来源，核对美东日期、主客、开赛时间和来源 ID；歧义不合并，改期新建修订并停旧任务。轮次以请求 ID 幂等，持久化公开回答、完成状态、采集与锁定时间、双边报价、缺失、版本、快照内容或不可变引用及摘要。[聊天轨迹只保留 200 次](<../backend/app/core/applog.py#L25>)，不能用轮换路径充当档案。程序卡和模型实际结论分存，未识别、解释、假设、赛后及中断不补为推荐。最终观望不回退；严格人机对比要求显式关联、判断早于成交、同场同玩法同盘口同规则。
2. 日常按 `(比赛修订, 协议, 档位, 引擎, 版本组合)` 唯一登记 240/60/15 分钟，默认正式档 60。算法和模型各按实际完成时间锁定，关闭、迟到、失败、漏采、观望分开。不得重标[实验室 FanDuel 四档](<../backend/app/services/strategy_lab/sampling.py#L10-L13>)或重启、补采、并发启动原任务。只有双方另获授权且请求、修订、时效和窗口均一致，才可共用同一不可变快照；请求号和摘要双方留存，发起方仅核销一次，不能借用原预算。
3. 终场按比赛与比分修订唯一，评分按判断 ID 与比分修订唯一；未终场不评分，修订不覆盖原预测，只读当前有效分。正式组按比赛修订、玩法、来源、引擎、阶段、协议和版本组合去重；首次、最终、实际参考和多笔注单不叠加。采样覆盖率＝合规锁定时点 / 预登记应采时点；有效判断覆盖率＝明确方向场次 / 可判断场次（含观望）；正式推荐覆盖率＝明确推荐 / 已分类分析（推荐、有倾向观望、无倾向、资料不足）。估值侧向、模拟解除限制与明确推荐分列。

### 审核、发布与故障隔离

- **经验审核唯一来源**为 [P2-03 Journal](<../backend/app/services/strategy_lab/review.py#L86-L171>)。按假设 ID 查重，提议后由独立人员用不重复前瞻样本复验（至少 120 场、12 个比赛日；`rotation_veto` 另需 40 个已结算方向），第三人核对 `verification_hash` 并填写批准理由。单人不代签。产品只读最新有效事件，撤回或无法核实立即停用，历史仍可追溯。读取端不得因文件缺失调用会建库建表的 `Journal.__init__`。个人复盘不直接进入长期记忆。
- **正式切换另行授权。** 保留 V2；[协议 `2026-12-13-v3-1`](<../backend/app/services/strategy_lab/research.py#L17-L23>)的日期与阈值不可随筛选改动。训练、验证、未见测试最低共同场次/日数依次为 120/12、80/10、120/12；验证和测试覆盖均至少 80%。总分、让分分别对 V2 及市场的 MAE 改善至少 1.0、0.5 分，按比赛日重采样的两项改善区间下界均须大于零。证据不足不切换。正式批准绑定算法、玩法、把握、模型、提示词的具体版本组合，保留上一组合、审批和回滚记录。
- **运行边界。** 新前缀须显式纳入[本机同源和载荷校验](<../backend/app/api/wager_boundary.py>)，响应 `no-store`，错误附调用编号，依赖故障报 503，不伪装为空或零。只接受白名单报告标识，不接收客户端路径，不存凭据或内部思维。页面读取不得启动取数、推理或结算；研究或 AI 不可用不阻断个人统计。恢复时先停新任务与写入，按请求 ID 核实未知结果，回退应用或版本而不删历史。

**交付验收另行执行。** 隔离库核对升级、回退、并发整批回滚与重启；101 笔跨页、北京跨日、美东夏令时逐笔对账。已核对投入 260、净额 0，追加仅有净额 +30 的记录后总净额 30、ROI 仍为 0%。11 场无改期应有研究 44、日常 33 个时点；共享输入仍独立锁定，双方写入互不改变对方摘要。切换共用逻辑前须回归 P0-01 并核对 P0-08 原报告。无授权新增外部请求为零；离线演练不能替代真实整日、三档或发布验收。

**冻结批次指纹保护。** [batch.engine()](<../backend/app/services/strategy_lab/batch.py#L32-L38>)逐文件哈希，连新增 `backend/app/schemas/*.py` 也会改变指纹。本轮禁止在该目录增删改文件；扩展请求与响应模式在 `backend/app/api/` 下继承原类，既有模式及其余指纹覆盖文件保持原样。
