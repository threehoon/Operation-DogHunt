# 盘口取数工具｜模块子块

[返回父块](../../CODEBASE.md)

| 项目 | 当前记录 |
| --- | --- |
| 模块标识 | odds |
| 核对日期 | 2026-12-01（Asia/Shanghai） |
| 核对范围 | 快照保存的采集完成时间与让分试点的截止校验 |
| 实现状态 | 独立比赛页读取和手动更新，聊天每次只读保存数据；仍支持独立脚本，非完整赛程 |
| 验证程度 | 历史真实取数保留；本次 19 项离线检查、构建及两次真实模型读取成功，未新增盘口取数 |

## 负责什么

API 是程序访问外部服务的通道；此工具通过 The Odds API 获取已有报价的 NBA 赛前全场让分和大小分，保存当时的数据。快照像一张带时间的照片，只代表采集那一刻。

## 到哪里找实现

| 源码或配置 | 入口或关键符号 | 用途 |
| --- | --- | --- |
| [fetch_nba_odds.py](../../scripts/fetch_nba_odds.py) | `main` | 单次手动执行的完整流程 |
| 同一脚本 | `load_key` | 环境变量优先，其次读取根目录 `.env.local` |
| 同一脚本 | `fetch` / `NoRedirect` | 一次请求，15 秒超时，不自动重试，不跟随重定向 |
| 同一脚本 | `normalize` | 过滤已到开赛时间的比赛；按平台、玩法和方向分开整理 |
| 同一脚本 | `save_snapshot` | 每次新建目录保存 JSON 和 CSV，不覆盖旧快照 |
| [.env.example](../../.env.example) / [.gitignore](../../.gitignore) | 配置示例与忽略规则 | 声明变量并排除真实配置和采集数据 |

## 输入、输出和依赖

- 输入：`THE_ODDS_API_KEY`；请求 NBA、美国地区 `us`、`spreads,totals`，十进制赔率。
- 输出：`data/odds/<UTC时间>-<随机编号>/snapshot.json` 和 `odds.csv`。新 JSON 快照新增微秒精度的 `capture_completed_at`，用于判定赛前截止。JSON 和 CSV 的 `fetched_at` 继续保留秒级格式。
- 依赖：原脚本使用 Python 3 标准库和外部 The Odds API；网站通过 [后端适配层](../../backend/app/integrations/odds.py) 复用脚本，经 [盘口服务](../../backend/app/services/odds/board.py) 和 [路由](../../backend/app/api/routes/odds.py) 提供给 [前端卡片](../../frontend/src/components/odds/MatchBoard.vue)。
- 使用入口与限制详见 [API 取数说明](../guides/API取数使用说明.md)。

## 已实现与缺口

| 能力 | 当前情况 | 依据 |
| --- | --- | --- |
| 单次取数与本地保存 | 已实现 | `fetch`、`normalize`、`save_snapshot` |
| 不同平台报价隔离 | 每个平台、玩法和方向单独一条记录 | `normalize` |
| 保存数据时间和调用额度 | 已实现 | `fetch`、`save_snapshot` |
| 自动定时、自动重试 | 未实现 | `main` 为单次流程，异常后停止 |
| 完整赛程、伤病和赛果 | 脚本未接入；后端更新盘口后在后台取近 30 天赛程与比分（BALLDONTLIE）、伤病列表（DunkAPI）、本季整季比分（BALLDONTLIE，推算实力分）和球队效率（DunkAPI），见[后端子块](backend.md) | 脚本只访问盘口端点，无其他数据 |
| 聊天读取保存盘口 | 已接入；每次读最新快照，支持选定比赛和平台，无外部刷新 | [odds_context.py](../../backend/app/services/chat/context/payload.py)、[service.py](../../backend/app/services/chat/service.py) |
| 网站调用 | 已接入只读快照及手动刷新；打开网页和切日期不消耗额度 | `GET /api/v1/odds`、`POST /api/v1/odds/refresh` |

## 验证记录

| 日期 | 方式 | 实际结果与边界 |
| --- | --- | --- |
| 2026-11-11 18:24:52（北京时间） | [历史真实取数交接](../handoff/2026-11-11-NBA盘口API首次取数成功.md) | 当次记录 14 场、368 条方向报价、消耗 2 credits；不是当前行情或全天完整赛程 |
| 2026-11-11 | 本轮离线读取 [本机历史快照](../../data/odds/20261111T102452Z-f6416608/snapshot.json) 的时间、数量和额度字段 | `fetched_at=2026-11-11T10:24:52Z`，`raw_events=14`，`rows=368`，`quota.last=2`；未请求外部服务 |

快照目录由忽略规则排除，复制项目时可能不带走；历史证据可先看交接。`python3 scripts/fetch_nba_odds.py` 仍可独立取数；本轮未直接执行命令，而是在网站点击更新，复用同一取数与保存函数。

2026-11-11 19:01:34（北京时间）浏览器真实点击“更新盘口”：`fetched_at=2026-11-11T11:01:34Z`，14 场、368 条报价，`quota.last=2`、`remaining=496`、`used=4`。新快照为 [20261111T110134Z-a1cb95cf](../../data/odds/20261111T110134Z-a1cb95cf/snapshot.json)，旧快照保留。这是当次行情，不代表以后始终新鲜。

## 限制、未决事项与下一步

- 只返回已有报价的比赛；空列表不能证明全天无比赛，报价时间也不保证足够新。
- 用户已选择手动更新；无定时请求或自动重试。网页端 60 秒间隔防连点，进程内锁防并发，不限制独立脚本。
- 多家平台数据分别保留，卡片默认显示数据源首家，可切换；未选定唯一主参考平台。
- 比赛页已独立到 `/matches`；选场后通过比赛与平台标识进入聊天，后端读取同一快照并隔离平台。未选场聊天也会读取全部保存比赛；来源、采集时间和报价时间一并提供，不宣称实时数据。选场失效须重选或取消。
- 本次真实模型回答中，凯尔特人对猛龙 DraftKings 总分为 216.5，未误用 FanDuel 的 215.5；没有请求外部盘口或生成新快照。详见 [交接](../handoff/2026-11-11-独立比赛页与AI盘口联动.md)。
