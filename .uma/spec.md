---
artifact: spec
status: approved
owner: lead
updated: 2026-12-11T16:00:31.994Z
---

# NBA 注单记录技术规格

## 范围

现有 `/records` 承载手动注单，原全场让分试点使用 `/records/spread-pilot`。复用 DogHunt 深色工作台和本机 PostgreSQL。赛程查询读取本机快照，首批是美东 2026-12-11。实际候选时间来自赛程数据，可能与旧试点盘口时间有差异。

## 数据与接口

`GET /api/wagers` 接收 `game_date`、`status`（可省略）、`limit` 和 `offset`，返回 `items` 和 `total`。排序为比赛日、创建时间、ID 倒序。`GET /api/wagers/games?game_date=YYYY-MM-DD` 默认当天美东日期，返回 `game_date`、`games`、`availability`（`available`、`empty` 或 `unavailable`）。候选项含 `game_ref`、`home_team`、`away_team`、`game_date`、`commence_time` 和赛程来源信息。球队使用 NBA 三字母码，开赛时间为可空 ISO 时间。

`POST /api/wagers` 接收 UUID `client_request_id` 与 `game`（候选 `game_ref` 或手动 `game_date`、`home_team`、`away_team`）。可选 `market`、`selection`、`line`、`odds`、`stake`、`currency`、`notes`。成交值用十进制字符串，币种为三个大写英文字母。成功返回记录，首写 201、同请求重放 200。`PATCH /api/wagers/{id}` 用 `revision` 保护更新，允许订正交易详情与比赛，省略保留，可选业务字段传 null 清除。`PATCH /api/wagers/{id}/settlement` 接收 `revision` 和 `status: pending|win|loss|push|void`。成功返回 BetRecord（ID、版本、状态、比赛快照、七个交易字段及创建、更新时间和可空结算时间），比赛 `game_ref` 可空。使用 `idempotency_conflict`、`game_stale`、`revision_conflict` 识别冲突，后者提供服务器当前记录供用户重载确认。数据库不可用返回 503。

## 实现任务

1. FastAPI 路由独立注册到批准的 `/api/wagers`，应用层访问本机快照和 SQLAlchemy 仓库。沿用 Docker/Nginx 与 Vite 回环，同源读写。API 响应禁止缓存，持久化成功后发回执。
2. PostgreSQL 添加独立表和 0004 迁移，保留已存赛程与原台账。建单通过唯一请求号与规范化原始请求摘要提供幂等，维护记录版本。手动结算无自动比分决策。
3. Vue 支持最小录入、可选成交信息、失败恢复、按美东比赛日分组、筛选、订正、结算，重载数据库正式记录。北京开球时间使用独立标识。
4. 受影响的原试点统计、路由、菜单联动更新。API 地址和代码地图同步实际实现。

## 测试与验收

离线测试覆盖必要字段、输入约束、时间和球队映射、缺赛程、访问边界及失败状态。真实隔离 PostgreSQL 测迁移、并发与持久化。以现有应用通过浏览器录入临时注单、刷新、筛选、订正、结算，核对桌面和窄屏。保持试点回归、生产构建、组件和键盘焦点检查。
