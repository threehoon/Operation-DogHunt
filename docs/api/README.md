# API 地址清单

API 可以理解成程序之间的“服务窗口”：地址决定去哪里，请求方法和参数决定办什么事。本目录集中记录 Operation DogHunt 实际使用的接口，避免改了代码却漏改说明。

2026-12-20 复查原试采的 10 场 CBS 终场页。修正 NYK→NY、NOP→NO，两条旧地址的 404 已消除。经用户追加授权，按 20 队各近十场补查其余 126 页，全部返回 200，其中 GSW→GS、PHX→PHO、SAS→SA 也已由终场页实测。其他服务地址未复查。

2026-12-20 新增今日预测前期分析入口。赛程、盘口与球队资料读取本机已有快照，赛前复核在原调度窗口执行。

此前核对日期：2026-12-17（实取 NBA 报告、CBS 终场统计和两份 nba_data 研究表，其他地址未全面复查）。历史核对日期：2026-12-11（Docker 网页、容器网络、pgvector 健康与原有 HTTP 路由）；2026-12-02（P4：新增内部只读路由 `GET /api/v1/chat/usage`（聊天成本与延迟面板），不新增外部地址、未调用供应商）；2026-12-02（P3：新增内部只读路由 `GET /api/v1/predictions/calibration`，读聊天归档与赛季比分算按档位命中率；不新增外部地址，未调用供应商）、2026-12-02（受限联网：新增 Tavily 与 Brave 检索地址；Tavily 用真实 Key 检索两次均成功，Brave 只核对端点与控制台、未配置 Key）；2026-12-01（模型管理和三种协议；验证使用模拟上游）；2026-11-18（P5：新增可选 HTTP 嵌入说明及健康状态；未联网调用）。历史核对：2026-11-17（Asia/Shanghai），本轮新增 `/api/v1/memory` 两条只读接口（P3），`/health/storage` 的 Milvus 改为真实状态、Milvus 19530 改为后端已连接（P4）；2026-11-16 新增 `/api/v1/health/storage` 和“本机开发存储”一节；其余各节为 2026-11-15 在 Git HEAD `ed9c1cf` 上的核对结果。本清单只核对实现和配置位置，未调用供应商，不代表接口当前联网可用。

## 外部服务

Base URL 是服务的基础地址，Endpoint 是最终请求的具体地址。表中的 `{变量}` 表示需要从配置读取或拼接，不能原样复制访问。

| 服务 / 用途 | 方法与地址 | 地址由哪里决定 | 使用状态 |
| --- | --- | --- | --- |
| 聊天模型与后台默认模型 | `POST {API 根地址}/responses`、`POST {API 根地址}/chat/completions` 或 `POST {API 根地址}/messages` | [llm.py](../../backend/app/integrations/llm.py) 按协议拼接。聊天优先读取本机开发设置页启用的配置，否则使用环境变量或 `backend/.env` 的 `DOGHUNT_MODEL_BASE_URL` 与 `DOGHUNT_MODEL_PROTOCOL`，默认 `responses` | 聊天在用，功能块与后台记忆抽取继续使用各自接入的后台配置 |
| 记忆嵌入（HTTP 备选） | `POST {DOGHUNT_EMBEDDING_HTTP_URL}/embeddings`（去除末尾 `/`；已有 `/embeddings` 不重复追加） | [embeddings.py](../../backend/app/integrations/embeddings.py)；默认无地址、不复用聊天凭证；单独的 `DOGHUNT_EMBEDDING_HTTP_API_KEY` 为可选 Bearer Key | 仅显式选择 `DOGHUNT_EMBEDDING_PROVIDER=http` 且启用召回才请求；会发送查询文字及配置允许的前文；本轮只做模拟验证 |
| The Odds API：NBA 赛前让分、大小分 | `GET https://api.the-odds-api.com/v4/sports/basketball_nba/odds/` | [fetch_nba_odds.py](../../scripts/fetch_nba_odds.py) 的 `ENDPOINT`；后端通过 [integrations/odds.py](../../backend/app/integrations/odds.py) 复用 | 网页手动刷新和独立脚本在用 |
| BALLDONTLIE：近期赛程、比分与整季比分 | `GET https://api.balldontlie.io/v1/games` | [balldontlie.py](../../backend/app/integrations/balldontlie.py) 的 `ENDPOINT` | 更新盘口后的后台补充数据；未配置 Key 则跳过 |
| DunkAPI：伤病 | `POST https://mcp.dunkapi.com/v1/get_injuries` | [dunkapi.py](../../backend/app/integrations/dunkapi.py) 的 `BASE_URL` + 工具名；[injuries.py](../../backend/app/services/odds/injuries.py) 调用 | 备用。`refresh_sources` 在 36 小时内的对阵有未覆盖或未提交且 `DOGHUNT_INJURY_FALLBACK=true` 时才考虑取数。仍检查 Key 与 4 小时缓存，不能替代本场确认 |
| DunkAPI：球队节奏、攻防效率等 | `POST https://mcp.dunkapi.com/v1/get_team_stats` | 同一 `BASE_URL`；[team_stats.py](../../backend/app/services/odds/team_stats.py) 调用 | 更新盘口后的后台补充数据；未配置 Key 则跳过 |
| nba_data 球队代码 | `GET https://basketball-data.billmill.org/nba/stats/team_seasons/season={YYYY}/data.parquet` | [league_logs.py](../../backend/app/integrations/league_logs.py) 的 `ROOT`、`COLUMNS`、`download`。YYYY 为赛季结束年 | 研究命令显式 `--fetch`，无认证，不随盘口刷新 |
| nba_data 逐场技术统计 | `GET https://basketball-data.billmill.org/nba/stats/team_game_logs/season={YYYY}/data.parquet` | 同一固定根地址与赛季。仅使用常规赛计算效率 | 同上，不写入 DunkAPI 目录 |
| DunkAPI：排名 | `POST https://mcp.dunkapi.com/v1/get_standings` | 同一 `BASE_URL`；`CREDITS` 允许名单 | 仅适配层允许调用，当前没有业务调用入口 |
| NBA 本场官方伤病表 | `GET https://ak-static.cms.nba.com/referee/injury/Injury-Report_{YYYY-MM-DD}_{hh}_{mm}{AM或PM}.pdf` | [nba_report.py](../../backend/app/integrations/nba_report.py) 的 `ROOT`、`report_url` | 更新盘口后 `fetch_many` 批量匹配，单场联网再核对。按美东报告时刻拼接，12 小时制。仅按比赛日、客@主和双方提交状态读取，跨行合并伤情说明 |
| CBS Sports 上一场技术统计 | `GET https://www.cbssports.com/nba/gametracker/boxscore/NBA_{YYYYMMDD}_{AWAY}@{HOME}/` | [previous_box.py](../../backend/app/integrations/previous_box.py) 的 `ROOT`、`box_url` | 按美东日期和 CBS 球队代码拼接。推演或 Agent 允许联网、选中赛前单场并询问分析、更新判断或上场出场时，赛程和战绩一致才核对同场正分钟，同侧可信记录复用 24 小时。球员补采和每日任务也复用此路径，同场只下载一次解析双方。仅单源 |
| Tavily 检索（受限联网） | `POST https://api.tavily.com/search` | [websearch.py](../../backend/app/integrations/websearch.py) 的 `TAVILY_URL`；`DOGHUNT_WEB_SEARCH_PROVIDER=tavily` 与 `DOGHUNT_WEB_SEARCH_API_KEY` | 已在用，后台推演与 Agent 按权限核实赛前事实；2026-12-02 用真实 Key 实测可达（免费档每月 1000 次）；未配置 Key 时不发请求 |
| Brave 检索（受限联网） | `GET https://api.search.brave.com/res/v1/web/search` | 同一模块的 `BRAVE_URL`；`DOGHUNT_WEB_SEARCH_PROVIDER=brave` | 备选，本机未配置：不支持域名限定，只查一段全网结果；按域名分级后只把 A/B/C 级结果交给模型 |

检索服务的申请入口也留一份，方便换 Key：Tavily 控制台 <https://app.tavily.com/home>（API Key 在控制台首页或 API Keys 页，文档 <https://docs.tavily.com>）；Brave 入口 <https://brave.com/search/api/>，Key 在控制台 <https://api-dashboard.search.brave.com/app/keys>。这些是申请与管理密钥的地方，不是程序调用的地址；程序只请求上表的两个 Endpoint。

网页的公开供应商预设及协议见 [ModelSettings.vue](../../frontend/src/components/settings/ModelSettings.vue)。预设只填表单，不访问供应商；实际使用的根地址可以在保存前调整。阿里云百炼、LINK42 和自定义项需要填写供应商给出的地址。

想在一份文档里查看模型真实地址和其他 API 的完整地址，请打开本机完整清单 `docs/api/local-addresses.local.md`；该文件同时收录中转、The Odds API、BALLDONTLIE、DunkAPI 与内部接口，被 Git 忽略，其他人克隆仓库后不会自带。共享文档里的 `https://relay.example` 是脱敏占位符，不能用于连接。项目不读取 Codex 或其他应用的模型配置。

## 参数、认证和触发方式

认证信息像“通行证”，只记录放在哪里，不把真实 Key 写进文档或请求示例。

| 服务 | 关键参数 | 认证与配置位置 | 何时请求 |
| --- | --- | --- | --- |
| 聊天模型 | Responses 使用 `instructions`、`input`；Chat Completions 使用 `messages`；Anthropic Messages 使用 `system`、`messages`。三种协议均发送 `model`、`stream=true` 和生成上限 | Responses 与 Chat Completions 使用 Bearer；Anthropic Messages 使用 `x-api-key` 与 `anthropic-version`。后台默认模型可配置额外请求头；网页配置使用自己的密钥 | 发起聊天时，可能计费；模型管理只访问本机 |
| The Odds API | Query：`regions=us`、`markets=spreads,totals`、`oddsFormat=decimal`、`dateFormat=iso`、`commenceTimeFrom` | Query 中的 `apiKey`；`THE_ODDS_API_KEY`，环境变量优先，其次根目录 `.env.local`；[示例](../../.env.example) | 点击“更新盘口”或手动执行脚本；不要复制带 Key 的完整 URL |
| BALLDONTLIE | 近期：`dates[]`；整季：`seasons[]`、可选 `start_date` / `end_date`；分页：`per_page=100`、`cursor` | `Authorization: …`，没有 `Bearer` 前缀；`BALLDONTLIE_API_KEY`，环境变量优先，其次根目录 `.env.local` | 盘口成功保存后后台更新；整季比分约 6 小时内不重复；两类取数共用限速器 |
| DunkAPI | 伤病 JSON：`{"league":"nba"}`；效率 JSON：`{"season":赛季年份,"season_type":"regular"}` | `x-api-key: …`；`DUNKAPI_API_KEY`，环境变量优先，其次根目录 `.env.local` | 盘口成功保存后后台更新；伤病约 4 小时、效率约 20 小时内不重复 |
| NBA 官方表与 CBS Sports | URL 路径中为报告时刻或比赛日、球队缩写，不发送问题、历史或凭据，不接收重定向 | 无 Key，固定域名。更新盘口时后台直接取 NBA 表。聊天在线补查沿用 `DOGHUNT_WEB_SEARCH_PROVIDER` 和 `DOGHUNT_WEB_SEARCH_API_KEY` 的联网启用条件，不向两站发送检索 Key | [聊天服务](../../backend/app/services/chat/service.py) 的 `_pregame_checks` 只在选中单场、启用推演或 Agent、允许联网且符合提问条件时运行。沿用已固定会话不补取。官方表最多两版，技术统计每队最多一场 |
| Tavily 检索 | `query`、`max_results`、`search_depth=basic`。首轮 `include_domains`，日期候选不足两家时补查带 `start_date` 和 `end_date` 的发稿窗口 | 请求体 `api_key` 来自 `DOGHUNT_WEB_SEARCH_API_KEY`，环境变量优先，其次 `backend/.env` | `web_fact` 默认推演最多 4 次、Agent 最多 3 次，每次最多两次 Tavily 请求。逐场读取独立于搜索额度 |
| Brave 检索 | Query：`q`、`count` | `X-Subscription-Token` 请求头；同一个 Key 变量 | 受同一工具额度限制，每次只发一次 Brave 请求 |

上表间隔来自项目缓存规则；DunkAPI 本地账本上限为每月 450 credits，允许名单记录伤病 2、球队效率 5、排名 2 credits。这些是当前代码的预算约束，不代表已重新核实供应商最新套餐。维护文档无需刷新真实数据或消耗模型额度。

## 网页访问本项目后端

日常 Docker 网页为 `http://127.0.0.1:5173`。下表的同源接口经 Nginx 转发到 `/run/doghunt/backend.sock`。独立开发仍可用 Vite 代理宿主机 FastAPI。

浏览器先访问本项目后端，再由后端访问外部服务；浏览器不持有供应商 Key。

开发时，浏览器在 `http://127.0.0.1:5173` 请求 `/api/...`，Vite（启动前端页面的工具）将它转发给后端。默认目标是 `http://127.0.0.1:8000`，可用 `frontend/.env.local` 的 `BACKEND_PROXY_TARGET` 覆盖，见 [vite.config.ts](../../frontend/vite.config.ts) 和 [示例配置](../../frontend/.env.example)。本地 `preview` 使用 `4173` 端口和相同转发规则；正式部署的代理地址尚未在这里配置。

下表列出 Docker 网页可访问的完整地址。独立启动宿主机后端时可用 8000 端口直连相同路径。

| 方法 | 默认完整地址 | 用途 / 是否请求外部服务 | 源码 |
| --- | --- | --- | --- |
| `GET` | `http://127.0.0.1:5173/api/v1/health` | 检查后端能否响应；不检查供应商连通 | [health.py](../../backend/app/api/routes/health.py) |
| `GET` | `http://127.0.0.1:5173/api/v1/health/storage` | 检查 database、vector 与 embedding。日常 vector.provider 为 pgvector，向量表缺失、维度不符或存储断开时标记 degraded。 | [健康检查](../../backend/app/api/routes/health.py) |
| `GET` | `http://127.0.0.1:5173/api/v1/memory` | 长期记忆只读列表（P3），返回 `{parents, children, log}`，字段对齐前端 `types/memory.ts`。Query：`include_forgotten`（默认 false）、`status`（可重复，六个状态值）、`parent_id`、`limit`（默认 200，1–500）、`offset`（≥0）、`log_limit`（默认 50，1–200）；参数非法 422，数据库不可用或未迁移 503；读取本机 PostgreSQL，由记忆页调用 | [memory.py](../../backend/app/api/routes/memory.py) |
| `GET` | `http://127.0.0.1:5173/api/v1/memory/children/{child_id}` | 一条记忆子块，已忘记的也返回（`forgottenAt` 非空）；`sourceTraceId` 是可选聊天编号；不存在 404，数据库不可用 503 | 同上 |
| `POST` | `http://127.0.0.1:5173/api/v1/memory/children/{child_id}/actions` | 本机记忆操作。仅接收 JSON：`action=edit/disable/forget/restore/confirm`；编辑还需 `title`、`body`、`version`。返回更新后的条目；状态或版本冲突 409、非 JSON 415、输入错误 422、数据库不可用 503。 | [memory.py](../../backend/app/api/routes/memory.py) · [前端调用](../../frontend/src/api/memory.ts) |
| `GET` | `http://127.0.0.1:5173/api/v1/model` | 返回实际生效的聊天模型配置状态；不调用模型 | [chat.py](../../backend/app/api/routes/chat.py) |
| `GET` / `POST` | `http://127.0.0.1:5173/api/v1/model/settings` | 仅本机开发。GET 列出配置与后台默认状态。POST 校验本机浏览器来源，JSON 支持 `save`、`activate`、`delete`；`activate` 的 `id: null` 恢复后台默认。返回值均无密钥，也不调用供应商 | [model_settings.py](../../backend/app/api/routes/model_settings.py) |
| `POST` | `http://127.0.0.1:5173/api/v1/chat` | 等完整回答后返回，单场可含 outlook；调用模型，可能计费 | 同上 |
| `POST` | `http://127.0.0.1:5173/api/v1/chat/stream` | 逐段返回回答，done 可含单场 outlook；调用模型，可能计费 | 同上 |
| `GET` | `http://127.0.0.1:5173/api/v1/odds` | 只读本地盘口快照；不刷新供应商 | [odds.py](../../backend/app/api/routes/odds.py) |
| `GET` | `http://127.0.0.1:5173/api/v1/predictions/spread-pilot` | 读取配置的 SQLite 让分台账（清单、记录、正式样本汇总和锁定覆盖率）；可选 `include_score_status=true` 从本地快照附上待结算记录的比分就绪状态。账本不存在时返回空台账，读取失败返回 503 | [后端路由](../../backend/app/api/routes/predictions.py) · [前端调用](../../frontend/src/api/spreadPilot.ts) |
| `GET` | `http://127.0.0.1:5173/api/v1/predictions/spread-pilot/candidates` | 从最新本地盘口列出美东今天及以后的比赛，按场回读赛前快照，返回阶段、原因、报价、估计、来源指纹和当日清单预检。只读，不调用供应商；响应 `Cache-Control: no-store`，读取失败 503 | [后端路由](../../backend/app/api/routes/predictions.py) · [实现](../../backend/app/services/spread_pilot/web.py) · [前端调用](../../frontend/src/api/spreadPilot.ts) |
| `POST` | `http://127.0.0.1:5173/api/v1/predictions/spread-pilot/plan` | 保存今日清单，JSON `{"day": "YYYY-MM-DD"}`；要求赛季快照已覆盖当日、且在第一场锁定窗口开启前，等同 `pilot plan`。条件不满足 422 并给出中文原因，写入失败 503 | 同上 |
| `POST` | `http://127.0.0.1:5173/api/v1/predictions/spread-pilot/games/{event_id}/freeze` | 锁定一场，网页还要求保存清单；赛前合规判据与 CLI 共用。可选 `expected_sources` 对象（`odds_sha256` / `season_sha256`），用于拒绝页面加载后来源变化的锁定；保留空请求。不满足条件或重复锁定返回 422，写入失败 503 | 同上 |
| `POST` | `http://127.0.0.1:5173/api/v1/predictions/spread-pilot/games/{event_id}/settle` | 用最新赛季快照的最终比分结算，返回 `settled` / `already_settled` / `pending`，等同 `pilot settle`。账本还不存在 422，写入失败 503 | 同上 |
| `GET` | `http://127.0.0.1:5173/api/v1/predictions/calibration` | 按把握档位（高/中/低 × 让分、总分）统计样本、胜负走、命中率与平均误差：读本机聊天归档的分析卡与赛季最终比分，只读；样本不足或高档位没跑赢低档位时带 `warnings`；响应 `Cache-Control: no-store`，读取失败 503 | [后端路由](../../backend/app/api/routes/predictions.py) · [实现](../../backend/app/services/calibration.py) · [前端调用](../../frontend/src/api/calibration.ts) |
| `GET` | `http://127.0.0.1:5173/api/v1/predictions/today` | 只读当前开放预测日：从迁移 0014 的 `forecast_daily_progress` 单例读取，返回赛程/盘口快照、各玩法规则结论、锁定状态、AI 复核、失败原因及 `progress`。可选 `day=YYYY-MM-DD` 仅允许当前开放日，非开放日返回 409、非法日期 422；尚无开放日返回 `phase=waiting`、`day:null`、`games:[]` 及等待原因/核实进度。只有全部官方终场赛果核实后才关闭并推进，过去未核实日期阻塞推进；不请求外部服务、不写现金账本 | [后端路由](../../backend/app/api/routes/predictions.py) · [实现](../../backend/app/services/forecast/daily_auto.py) · [进度核验](../../backend/app/services/forecast/daily_progress.py) · [前端调用](../../frontend/src/api/predictions.ts) |
| `GET` | `http://127.0.0.1:5173/api/v1/predictions/status` | 每日自动预测状态：自动调度是否开启、当前开放/等待进度、最近刷新（自动/手动）、美东当天赛前复核已用和剩余次数（`limit_mode=calls`，金额字段留空）、运行/冷却/失败状态；只读 | 同上 |
| `POST` | `http://127.0.0.1:5173/api/v1/predictions/refresh` | 手动刷新当前开放预测日：可能调用盘口/赛程取数并消耗额度，赛前窗口内可能触发 AI 复核并计入当日赛前复核次数；默认关闭模型，仅规则结论。等待开放日时不会创建预测日或调用模型；返回完成或冷却/运行中等明确状态，不写现金账本 | 同上 |
| `POST` | `http://127.0.0.1:5173/api/v1/predictions/preview/{source_id}?day=YYYY-MM-DD` | 本机同源 JSON 请求。为当前开放预测日的未开赛场次保存前期规则分析，返回时间、结论、依据和资料缺口。使用已保存快照。同一快照重复点击复用结果。 | [后端路由](../../backend/app/api/routes/predictions.py) · [实现](../../backend/app/services/forecast/pregame.py) · [前端调用](../../frontend/src/api/predictions.ts) |
| `GET` | `http://127.0.0.1:5173/api/v1/predictions/history/days` | 只读列出已保存规则预测的美东比赛日摘要（日期倒序与场次数）；不取数、不调用模型、不修改调度进度或现金账本；响应 `Cache-Control: no-store`，数据库不可用 503 | [后端路由](../../backend/app/api/routes/predictions.py) · [实现](../../backend/app/services/forecast/daily_history.py) · [前端调用](../../frontend/src/api/predictions.ts) |
| `GET` | `http://127.0.0.1:5173/api/v1/predictions/history?day=YYYY-MM-DD` | 按比赛日只读回看已保存的赛前规则结论与 AI 复核（当前有效修订、PRIMARY 专业协议）；缺 `day` 或格式非法返回 422，无保存记录返回 `games:[]` 与提示；不刷新、不重新生成、不改调度进度或现金账本；响应 `Cache-Control: no-store`，数据库不可用 503 | 同上 |
| `GET` | `http://127.0.0.1:5173/api/v1/chat/usage` | 最近 50 次完成回答的延迟与成本：平均/最慢耗时、首字延迟、输入输出 token、各工具调用次数；配置了每百万 token 价格时折算成本；响应 `Cache-Control: no-store`，读取失败 503 | [后端路由](../../backend/app/api/routes/chat.py) · [聚合](../../backend/app/services/chat/usage.py) · [前端调用](../../frontend/src/api/chatUsage.ts) |
| `POST` | `http://127.0.0.1:5173/api/v1/odds/refresh` | 请求新盘口并后台补充赛程、伤病、球队效率和整季比分；可能消耗额度 | 同上、[board.py](../../backend/app/services/odds/board.py) |
| `GET` | `http://127.0.0.1:5173/api/v1/logs/traces` | 调用日志列表（Query：`days` 1–14、`kind`、`problems_only`、`q`、`cursor`、`limit`）；只读本机日志文件，只接受本机请求，这里的请求不记日志 | [logs.py](../../backend/app/api/routes/logs.py) |
| `GET` | `http://127.0.0.1:5173/api/v1/logs/traces/{trace_id}` | 一次调用的全部日志、触发的后台任务和聊天存档；编号格式 12 位十六进制，后台任务带 `task-` 前缀 | 同上 |
| `GET` | `http://127.0.0.1:5173/api/wagers` | 注单列表，按美东 `game_date`、`status`、`reconciled`、`unchecked` 筛选，以 `limit`／`offset` 分页，返回 `{items, total}` | [后端路由](../../backend/app/api/routes/wagers.py) · [前端调用](../../frontend/src/api/wagers.ts) |
| `GET` | `http://127.0.0.1:5173/api/wagers/games` | 按美东 `game_date` 找已存赛程，省略时取美东今天；同时返回 `board`：最新盘口快照里的全部 NBA 比赛（跨日，不按 `game_date` 过滤），带抓取时间与 `stale`（超过 15 分钟）。只读本机快照，开赛时间带来源 | 同上 |
| `POST` | `http://127.0.0.1:5173/api/wagers` | 保存注单。比赛可用 `game_ref`（`bdl:…` 已存赛程，`odds:…` 盘口，日期与对阵由快照推导）或手填比赛日和主客队，其他业务字段可空。同一 `client_request_id` 的同内容请求重放返回原记录。`odds:` 引用在保存时再校验快照新鲜度，超过 15 分钟返回 409 `odds_stale`，找不到比赛返回 409 `game_stale`；`bdl:` 与手填不受影响 | 同上 |
| `POST` | `http://127.0.0.1:5173/api/wagers/reconciliations` | `mode=preview` 只读试算，`commit` 用 `client_request_id` 原子确认或撤销 1–100 笔（最多 64 KiB）。每笔带 ID 和 revision，差异逐笔处理。确认必须显式传 `actual_net`，可为 null；订正、差异或撤销需理由。版本冲突整批拒绝并返回 `conflicts` | [核对服务](../../backend/app/services/reconciliation.py) · [调用](../../frontend/src/api/wagers.ts) |
| `GET` | `http://127.0.0.1:5173/api/wagers/{id}` | 按 UUID 回读注单、当前核对与核对历史；旧状态时间不视为实际结算日 | [注单路由](../../backend/app/api/routes/wagers.py) |
| `PATCH` | `http://127.0.0.1:5173/api/wagers/{id}` | 订正注单，传 `revision`。冲突返回 409 与当前记录 | 同上 |
| `PATCH` | `http://127.0.0.1:5173/api/wagers/{id}/settlement` | 手动保存结算状态，传 `revision` 与 `status`（`pending`、`win`、`loss`、`push`、`void`）。不确认现金 | 同上 |
| `GET` | `http://127.0.0.1:5173/api/statistics/overview` | 全量个人战绩，区间用 `preset`（默认 `30d`）或首尾自然日 `from`、`to`，可按 `market` 筛选。今日与全部待办独立。已结算注单计战绩；按北京实际结算日、北京开赛日、美东比赛日依次归属。`confirmed_net` 为已核对人民币净额，`net` 另需实际结算时间。十进制金额字符串，未知为 null | [后端路由](../../backend/app/api/routes/statistics.py) · [查询类型](../../backend/app/api/statistics_types.py) · [前端调用](../../frontend/src/api/statistics.ts) |
| `GET` | `http://127.0.0.1:5173/api/statistics/samples` | 传汇总 `version`、`metric` 与筛选，可指定 `game`、`inclusion`、`limit`（1–100）和 `cursor`；查分子、分母与排除原因。`records` 查战绩，`confirmed_net` 查已核对净额，`net` 查实际入账；`stat_date` 与 `date_source` 标明归属日及来源。版本冲突 409 时刷新汇总与明细 | 同上 |
| `GET` / `POST` | `http://127.0.0.1:5173/api/statistics/bankroll` | GET 按北京成交日和玩法看行为、按全部记录看可选账本；POST 用 `client_request_id`、`revision` 和 `kind=settings/deposit/withdrawal` 设置阈值、开关或登记转账，不影响净额和 ROI | [路由](../../backend/app/api/routes/bankroll.py) · [前端](../../frontend/src/api/bankroll.ts) |
| `GET` | `http://127.0.0.1:5173/api/statistics/predictions` | `request_id` 与 `prediction_id` 二选一；该轮判断、首次/最终、有效性与标记时刻 | [判断路由](../../backend/app/api/routes/references.py) |
| `POST` | `http://127.0.0.1:5173/api/statistics/references` | `prediction_id` 为幂等键，保存首次标记时刻，不建单 | 同上 |
| `POST` | `http://127.0.0.1:5173/api/statistics/results/refresh` | `{}` 显式导入本机已存终场、订正和撤回，返回 `withdrawn` 与本次评分数，不联网、不改现金 | [评分路由](../../backend/app/api/routes/scoring.py) · [前端](../../frontend/src/api/scoring.ts) |
| `GET` | `http://127.0.0.1:5173/api/statistics/suggestions/{wager_id}` | 只读；本人确认标准全场含加时且无提前结算时才传 `rule=full_game_ot` 估算差额 | 同上 |
| `GET` | `http://127.0.0.1:5173/api/statistics/evaluation` | 美东比赛日，按 `source`、`phase`、`engine`、`market`、`protocol`、`version` 查战绩、覆盖率和逐项样本，选定时点后再按 `decision` 筛选。`sources` 附归档状态、累计场次与待人工核对轮次（最近五条） | [评价路由](../../backend/app/api/routes/evaluation.py) |
| `GET` | `http://127.0.0.1:5173/api/statistics/comparison` | 美东比赛日逐笔对比，按 `relation`、`decision_source`、`outcome` 筛选，续页携带 `cursor` 与 `version` | [对比路由](../../backend/app/api/routes/comparison.py) |
| `GET` | `http://127.0.0.1:5173/api/statistics/games` | 美东比赛日列表，按来源、引擎、玩法、球队、赛果、最新复盘分类 `review_category` 与状态 `review_status` 筛选，`none` 不可与分类并用，`offset` 分页 | [复盘路由](../../backend/app/api/routes/timeline.py) |
| `GET` | `http://127.0.0.1:5173/api/statistics/games/{game_id}` | 单场时间线，指定 `game_revision`，可传 `prediction_id` 与 `origin` | [复盘路由](../../backend/app/api/routes/timeline.py) |
| `GET` / `POST` | `http://127.0.0.1:5173/api/statistics/reviews` | 按 `game_id`、`game_revision`、`market` 查询事实和历史。终场后以证据摘要、预期版本和请求 UUID 追加手工草稿或确认 | [单场复盘](../../backend/app/api/routes/notes.py) |
| `GET` | `http://127.0.0.1:5173/api/statistics/candidates` | 可按 `market` 查询本人确认的复盘分组、支持案例、反例和缺失 | [候选](../../backend/app/api/routes/candidates.py) |
| `GET` | `http://127.0.0.1:5173/api/statistics/candidates/{hypothesis_id}` | 按 64 位假设编号重放审核轨迹，只读 | [审核](../../backend/app/api/routes/candidates.py) |
| `POST` | `http://127.0.0.1:5173/api/statistics/candidates/propose` | `hypothesis_id`、`actor` 和 `confirm=true`。重验材料后按编号向预建审核簿提议，不提供批准接口 | [候选](../../backend/app/api/routes/candidates.py) |
| `GET` | `http://127.0.0.1:5173/api/statistics/analyst/inventory` | 五类本机资料、固定锚点、可解析存量及原因。无参数。仅本机、禁止缓存 | [报告路由](../../backend/app/api/routes/analyst.py) |
| `GET` | `http://127.0.0.1:5173/api/statistics/analyst/control` | 固定 r3 比赛清单及来源和分玩法报价计数。无参数。仅本机、禁止缓存 | [报告路由](../../backend/app/api/routes/analyst.py) |
| `GET` | `http://127.0.0.1:5173/api/statistics/analyst/control/{event_id}` | 批次内单场报告，可选 `market`。仅本机、禁止缓存 | [报告路由](../../backend/app/api/routes/analyst.py) |
| `GET` | `http://127.0.0.1:5173/api/statistics/analyst/predictions/{prediction_id}` | 按预测 UUID 定位同轮同版报告，可选 `market`。仅本机、禁止缓存 | [报告路由](../../backend/app/api/routes/analyst.py) |
| `GET` | `http://127.0.0.1:5173/api/statistics/analyst/events/{event_id}` | 按事件唯一解析，可指定聊天 `request_id` 和 `market`，冲突返回 409。仅本机、禁止缓存 | [报告路由](../../backend/app/api/routes/analyst.py) |
| `GET` | `http://127.0.0.1:5173/api/analyst/reports/inventory` | 兼容首版路径，参数和返回格式同 `/api/statistics/analyst/inventory` | [报告路由](../../backend/app/api/routes/analyst.py) |
| `GET` | `http://127.0.0.1:5173/api/analyst/reports/control/events` | 兼容首版路径，参数和返回格式同 `/api/statistics/analyst/control` | [报告路由](../../backend/app/api/routes/analyst.py) |
| `GET` | `http://127.0.0.1:5173/api/analyst/reports/control/events/{event_id}` | 兼容首版路径，参数和返回格式同 `/api/statistics/analyst/control/{event_id}` | [报告路由](../../backend/app/api/routes/analyst.py) |
| `GET` | `http://127.0.0.1:5173/api/analyst/reports/judgments/{prediction_id}` | 兼容首版路径，参数和返回格式同 `/api/statistics/analyst/predictions/{prediction_id}` | [报告路由](../../backend/app/api/routes/analyst.py) |
| `GET` | `http://127.0.0.1:5173/api/analyst/reports/events/{event_id}` | 兼容首版路径，参数和返回格式同 `/api/statistics/analyst/events/{event_id}` | [报告路由](../../backend/app/api/routes/analyst.py) |
| `GET` | `http://127.0.0.1:5173/api/statistics/evolution` | 无参数，只读研究对照、审核轨迹和原单日授权范围，不发起取数 | [研究](../../backend/app/api/routes/evolution.py) |
| `GET` | `http://127.0.0.1:5173/api/statistics/releases` | 只读版本演练的当前组合及历史，无参数，无发布写入口 | [版本演练](../../backend/app/api/routes/evolution.py) |
| `POST` | `http://127.0.0.1:5173/api/statistics/comparison/rule` | 按 `wager_id`、`revision`、`client_request_id` 逐笔确认或撤回 `confirmed`（标准全场含加时且无提前结算），不改现金 | [规则路由](../../backend/app/api/routes/comparison_rules.py) |
| `GET` | `http://127.0.0.1:5173/api/docs` | 自动生成的接口说明页面 | [main.py](../../backend/app/main.py) |
| `GET` | `http://127.0.0.1:5173/api/openapi.json` | OpenAPI：供程序读取的接口格式说明 | 同上 |

所有经过后端的响应都带 `X-Trace-Id` 响应头（调用编号，由 [trace_middleware.py](../../backend/app/core/trace_middleware.py) 生成，`/api/v1/logs` 除外），前端报错提示据此链接到 `/logs?trace=编号` 页面。常规业务路由由 `main.create_app` 以 `/api/v1` 为前缀注册，见 [api/router.py](../../backend/app/api/router.py)。注单与个人统计独立使用 `/api/wagers`、`/api/statistics`，响应 `Cache-Control: no-store`。接口仅限本机同源访问，写入要求本机 Origin 和 JSON。数据库不可用返回 503；候选快照缺失可从表单手填。注单读写 PostgreSQL，全场让分试点继续使用自己的 SQLite。前端调用位置：[client.ts](../../frontend/src/api/client.ts)、[chat.ts](../../frontend/src/api/chat.ts)、[health.ts](../../frontend/src/api/health.ts)、[odds.ts](../../frontend/src/api/odds.ts)。试点台账的网页写入（清单、锁定、结算）与 CLI 写同一份 SQLite，判据共用 `prospective_issues`；效果统计页默认显示真实台账指标，「演示数据」要显式带 `?demo=1` 才进入，页顶「按把握档位的命中率」读真实聊天归档（`calibration.ts`）。长期记忆从页面调用 [memory.ts](../../frontend/src/api/memory.ts) 读取或管理本机库。

## Docker 容器网络

网页入口为 `http://127.0.0.1:5173`，可经 `DOGHUNT_WEB_PORT` 调整。后端使用 `postgresql://doghunt@postgres:5432/doghunt`，密码由运行配置传入。数据库端口仅在 Docker 网络内可达。pgvector 在同一数据库内执行 SQL。详见 [本机编排](../../deploy/compose.local.yml)。

## 地址变更时怎样同步

调用项目 Skill：`$api-address-maintenance`，入口为 [SKILL.md](../../.agents/skills/api-address-maintenance/SKILL.md)。[AGENTS.md](../../AGENTS.md) 已要求 AI 改动 API 地址时使用它。

| 变更内容 | 应同步核对的位置 |
| --- | --- |
| 模型 API 根地址、预设或协议端点拼接 | `backend/.env` / 环境变量、`config.py`、`llm.py`、本清单、本机地址文件；按需要核对配置示例与 README |
| 体育供应商域名、版本、路径或工具名 | `scripts/fetch_nba_odds.py`、对应 `integrations/` 及 `services/odds/` 调用方、本清单；有行为变化再更新相关代码地图 |
| 后端路由、总前缀、接口说明地址 | `main.py`、`api/router.py`、`api/routes/`、`frontend/src/api/`、本清单与 README 中的使用示例 |
| 后端主机、端口或前端代理目标 | 实际启动配置、`frontend/vite.config.ts`、`frontend/.env.local`、示例配置、本清单与 README；区分默认值和本机覆盖值 |
| 数据库地址或网页端口 | 核对 Compose、Nginx、配置示例、两份地址清单和部署说明 |
| 新增、停用或替换供应商 | 更新“外部服务”状态及配置入口；同步检查在用调用方，历史交接保留原貌 |

Skill 是 AI 执行任务时遵循的维护流程，不是后台监听器。手动改地址后，可说“用 `$api-address-maintenance` 核对并同步 API 文档”；供应商自行改地址也不会被自动发现，需在收到通知或排查时核对。

## 已停用与未接入

- ESPN：伤病来源已被 DunkAPI 替换，`integrations/espn.py` 已从当前工作区删除，当前没有在用地址；历史文档中的 ESPN 记录不是现行配置。
- SportsDataverse、NBA CDN、API-Sports 等只在数据源探索中出现，当前没有业务接入，不纳入在用清单。
- Codex 内置搜索和其他应用的 API 不属于本项目运行依赖。

## 维护记录

| 日期 | 变化 | 依据与验证边界 |
| --- | --- | --- |
| 2026-12-20 | 新增本机前期分析 `POST /api/v1/predictions/preview/{source_id}` 并在今日和历史响应附上前期分析与赛前对照 | 确认路由、同源边界和前端请求，使用已保存快照。见[验收](../handoff/2026-12-20-今日预测分段分析.md) |
| 2026-12-19 | 内部路由 `GET /api/v1/predictions/today`、`GET /api/v1/predictions/status`、`POST /api/v1/predictions/refresh`（今日自动预测，默认关闭），以及只读手动历史 `GET /api/v1/predictions/history/days`、`GET /api/v1/predictions/history?day=YYYY-MM-DD`（按有效修订与 PRIMARY 专业协议回看已保存记录，缺/非法 `day` 422，数据库不可用 503） | 对照 `routes/predictions.py`、`services/forecast/{daily_auto,daily_progress,daily_history}.py`、`daily_invoke.py`、`tasks/forecast_daily.py`、`migrations/versions/0014_daily_prediction_progress.py` 与 `frontend/src/api/predictions.ts`；未新增外部地址。历史专项 10 项通过，前端类型检查、组件导入、焦点样式检查与生产构建通过；544px 浏览器只读回看 2026-12-19 的 4 场已保存记录并切回当前日，手动选择只发历史 GET；未验单场筛选、空历史/503 界面，未调用真实模型、未新增供应商 |
| 2026-12-17 | 球队效率研究新增两个固定公开文件 | 本机实取 2027 赛季，两表覆盖 30 队。既有 DunkAPI 路径、日常刷新与配置不变 |
| 2026-12-17 | NBA 官方表成为伤病首选，DunkAPI 调为备用 | 复核 `refresh_sources`、`_build`、批量读取与单场联网。未改路径。球队效率仍独立使用 DunkAPI |
| 2026-12-17 | 逐场官方伤病表、上一场技术统计和 Tavily 发稿窗口 | 核对两个 URL 构造函数、聊天调用条件与本机读取。只验证指定样本，版式变化或访问限制会使本轮无法核实 |
| 2026-12-14 | 效果统计筛选、归档状态及终场撤回计数 | 地址不变。核对前后端调用、本机只读响应及隔离刷新，详见[本机验收](../handoff/2026-12-14-效果统计修复与验收.md) |
| 2026-12-11 | 本地 Docker 同源网页和容器内 PostgreSQL + pgvector | 核对 Compose、Nginx 和存储健康接口 |
| 2026-12-02 | P4：新增内部只读路由 `GET /api/v1/chat/usage`（聊天的成本与延迟） | 对照 `routes/chat.py`、`services/chat/usage.py`、`config.py` 的价格项；离线测试 511 项通过，未新增外部地址、未调用供应商 |
| 2026-12-02 | P3：新增内部只读路由 `GET /api/v1/predictions/calibration`（按把握档位命中率） | 对照 `routes/predictions.py`、`services/calibration.py`、`services/odds/season.py`；离线测试 492 项通过（含新增 21 项校准测试），未新增外部地址、未调用供应商 |
| 2026-12-01 | 新增全场让分台账只读路由 | 使用隔离 SQLite 样例经真实后端与 Vite 代理读回台账。外部地址不变 |
| 2026-11-17 | P3：新增 `GET /api/v1/memory`、`GET /api/v1/memory/children/{child_id}`；P4：`/health/storage` 的 `milvus` 改为真实状态（`MilvusHealth`），后端开始连接 Milvus 19530（`DOGHUNT_MILVUS_URI` 等变量） | 对照 `router.py`、`routes/memory.py`、`schemas/memory.py`、`routes/health.py`、`schemas/health.py`、`config.py`、`vectorstore.py`、`.env.example`；离线 302 项与两组集成测试通过（`coding_check`，P4 复核修复后）；8010 端口实测（实现方报告）：`/memory` 200、`/children/nope` 404、`/health/storage` ok 且不含密码，停 Milvus 时 200 + `degraded`、约 0.005 秒；前端未调用；没有新增外部服务 |
| 2026-11-16 | P2：新增 `GET /api/v1/health/storage`；后端开始连接 PostgreSQL，连接变量 `DOGHUNT_DB_*` / `DOGHUNT_DATABASE_URL` | 对照 `router.py`、`routes/health.py`、`config.py`、`db/session.py`；本机 8010 端口实测：库在时 `status=ok`、`revision=0001`，停 Postgres 后 HTTP 200 + `degraded`，两次响应和日志都不含密码；前端未调用 |
| 2026-11-16 | 新增本机开发存储：PostgreSQL 5432、Milvus 19530 与 9091 健康检查 | P1 实际起容器核对：`make storage-check` 通过，三个端口只绑 127.0.0.1；后端尚未接入；没有改动外部服务和后端路由 |
| 2026-11-15 | 新增调用日志两个只读接口与 `X-Trace-Id` 响应头 | 本机后端实测返回响应头，两个接口浏览器读取正常；没有新增或改动外部服务地址 |
| 2026-11-15 | 本机文件补齐全部外部与内部 API 地址，Skill 要求两份清单同步 | 按用户补充要求合并查看入口，模型原有配置记录保留；未调用接口 |
| 2026-11-15 | 建立统一清单、项目维护 Skill 和本机地址记录 | 核对 4 类外部服务、6 个业务接口和 2 个接口说明地址；静态核对，不调用供应商 |

## 2026-12-19 每日学习接口增量

下表按本机开发网页入口列出，Vite 转发到 BACKEND_PROXY_TARGET，默认 http://127.0.0.1:8000 。前两项走本机统计边界，历史查询走 v1。按源码和隔离测试核对，未检查日常部署或外部供应商。

| 方法 | 完整地址 | 用途 |
| --- | --- | --- |
| GET | `http://127.0.0.1:5173/api/statistics/learning` | 每日报告、案例数量、7/30 天与全部趋势、两类试算与版本历史，statistics.learning_summary |
| POST | `http://127.0.0.1:5173/api/statistics/learning/decision` | 本机同源 JSON 提交 id、version、action（approve/reject/withdraw）、actor、reason，statistics.learning_decision。证据或版本变化返回 409 |
| GET | `http://127.0.0.1:5173/api/v1/predictions/history/days` | 已留档美东比赛日，predictions_history_days |
| GET | `http://127.0.0.1:5173/api/v1/predictions/history?day=YYYY-MM-DD` | 已保存赛前判断和可选 review 赛后复盘，predictions_history |

调用方为 frontend/src/api/learning.ts 与 predictions.ts。新增后台任务复用已有 BALLDONTLIE、CBS Sports、nba_data 与模型请求地址，均受独立配置限制，未新增外部域名。

2026-12-20 核对聊天完整回答和流式完成事件。单场综合预测增加 outlook 字段，地址、请求、代理和端口不变。依据为 chat.py 路由、service.py 和前端 chat.ts。已离线回放，未请求付费模型。
