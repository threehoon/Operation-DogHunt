# Operation DogHunt

以聊天为入口的 NBA 分析项目。前端采用 **Vue 3 + TypeScript + Vite + Vue Router**，后端采用 **FastAPI**。

[NBA 预测知识库](docs/knowledge/README.md) · 共同编写篮球分析方法、数据要求和反例。当前为草稿，不改变日常预测。

Vue 负责页面；TypeScript 帮忙提前检查代码中的常见错误；Vite 负责启动开发页面和打包；Vue Router 负责页面之间的切换；FastAPI 负责后台接口。

项目用到的外部 API、后端接口、配置位置和地址变更维护方式，统一见 [API 地址清单](docs/api/README.md)。修改接口地址后使用 `$api-address-maintenance` 同步。

## 本机 Docker

在 Docker Desktop 启动 **doghunt** 组后打开 [DogHunt](http://127.0.0.1:5173)。首次创建和更新代码用 `make storage-up`。启停、运行配置、备份和持久化位置见 [Docker 使用说明](deploy/README.md)。

## 当前可以做什么

当前配置：使用用户填写的项目独立 Key、`https://relay.example` 与 `gpt-6.2-sol`，真实网站后端已返回“项目模型连接成功。”。修改 `backend/.env` 后需重新加载后端；不读取或导入其他应用凭证。

- 打开网站先看到可旋转、缩放的 3D 指挥室启动页：点击“进入系统”进入下面的功能，也可以从左侧菜单或场景里的设备直接进入某个模块。同一标签页进入一次后不再出现，访问 `/welcome` 可以再看。声音默认关闭。
- 在启动页点“开始比赛 PLAY”，战术桌会变成球馆，可以用键盘或手柄打一场 3v3 街机篮球（WASD 移动、Shift 加速、J 投篮、K 传球、L 变向或抢断、Esc 暂停；防守时不按加速键会面向持球人滑步）。电脑对手的能力比玩家一方略高。只需启动前端。
- 进入系统后是延续启动页风格的深色控制台：左侧六个工位，顶部状态条显示盘口快照、模型配置、后端连接和北京时间，按 `Ctrl+K` 可以快速跳转。聊天首页和比赛与盘口用后端的真实数据，需要启动前后端。
- 「注单记录」保存你在别处已经下过的 NBA 注单，选一场比赛即可保存到本机 PostgreSQL。赛程缺失时可手填主客队，成交信息可补录，结算状态由你标记。支持预览、确认、订正和撤销核对。全场含加时规则需逐笔确认，有比分冲突时单独处理。只标记输赢不会产生现金记录；实际净额不含本金。旧金额含义不明确时可不选风险额或目标盈利，未确认风险额不计入 ROI。全场让分试点有独立入口。长期记忆页默认读取本机记忆库，也可单独开启演示。
- 效果统计中的比赛复盘支持从 AI 样本、人机对比和比赛列表定位，按赛程版本核对赛前资料、实际参考、成交与终场订正。读取页面不会触发采集或结算。
- 在效果统计的「系统进化」中，按玩法、分类和相同假设查看已确认的跨场复盘。至少两场有效且含方向失误时可提议。须先将 `DOGHUNT_RESEARCH_JOURNAL` 指向已建的实验室审核簿绝对路径。仅确认提议会写入该簿，审核仍由实验室独立完成。手工候选复验材料需用布尔字段 `rotation_veto` 标明是否涉及轮换否决，若涉及则需提供至少 40 个已结算方向。
- 「系统进化」的研究对照默认只复算本机固定 r3 批次（旧 r2 文件保留，不覆盖）。可选 `DOGHUNT_RESEARCH_INPUTS` 指向独立 JSON 清单，格式为 `{"days":[],"selections":{}}`。`days` 只列实验室单日目录的独立平铺副本，清单和目录使用不经过符号链接的绝对路径。只有整日核验完成的批次能进入前瞻研究。`selections` 以 `total` 或 `spread` 为键，值为原协议冻结的选型对象。缺少资料时可继续查看个人账本。页面不启动任务或请求行情。
- `DOGHUNT_RESEARCH_RELEASES` 可指向[版本演练](backend/app/services/strategy_lab/releases.py)生成的独立 SQLite 文件。每份文件限一种玩法，须使用不经过符号链接的绝对路径。`GET /api/statistics/releases` 只读，未配置时显示空状态。按[隔离测试](backend/tests/test_lab_releases.py)可复验 V2 登记、限定组合和报告摘要的批准、切换与回滚。演练记录仅用于核对历史，无法改变正式版本或代替人工授权。
- 研究经验默认不参与聊天。批准后另行发布时，本机配置 `DOGHUNT_RESEARCH_JOURNAL` 和 `DOGHUNT_RESEARCH_PUBLICATIONS` 两个绝对路径。后者为 JSON 数组，每条含 `hypothesis_id`、`approval_hash`（审核簿整条批准事件的 `batch.digest`）、`market`、`book`、`protocol` 和带时区的 `expires_at`。记忆为 `on` 且问题明确涉及一个玩法时才可能引用，限 FanDuel 选场。撤回、过期或证据无法复核会停止新引用。
- 设置页显示真实的运行状态，并可调整只保存在本机浏览器里的显示偏好（赔率格式、默认报价平台、动态背景、演示数据）。
- 页面自动请求后端连通检查，在顶部状态条显示实际连接状态；失败时点一下可以重新检查。
- 填写本项目独立的模型配置后，在聊天页调用指定模型，直接询问已保存的比赛与盘口，或补充资料继续追问。
- 查看 FastAPI 自动生成的接口文档。
- 继续独立使用已有的手动盘口取数脚本。
- 本机日常 Docker 已升级至 `0013`，已开启聊天归档和手动提议，资金账本仍可选。`DOGHUNT_FORECAST_ARCHIVE` 默认关闭，开启后会长期保留本机快照、公开回答和分轨判断。单场分析可先解释，再在末尾按玩法给出明确结论。最终观望或撤销会取消上一轮推荐的统计资格。缺价、过期或场次冲突均不计入有效推荐。标记参考不会创建注单。终场刷新只读取本机保存的比分，实际现金需本人核对。账本默认关闭，转入转出不计入净盈亏和 ROI。
- 在 [效果统计](http://127.0.0.1:5173/statistics) 点「查看聊天战绩」可核对真正归档的判断。已有新赛程快照时点「读取本机终场」更新 AI 评分，终场被撤回后暂停计分。刷新统计只重新查询。旧聊天和试点不会补成正式战绩。
- 本机「系统进化」显示带时间的试点只读副本，缺失或未结算的场次不能用于批准。独立复验需在同一批已配置整日副本上运行 `python -m app.services.strategy_lab.review_evidence validation.json`（从 `backend/` 运行，轮换否决加 `--rotation-veto`），将结果填入 `result_ref`。命令只算材料摘要，仍需独立复核、人工批准及单独发布。
- 日常自主分析未启用。另行启动时可在后端环境用 `python -m app.services.forecast.local_day --day YYYY-MM-DD` 对美东当天执行一次本机程序分析，写入数据库。可选 `--watch` 每 30 秒读一次已有资料，到该比赛日结束停止。不会自行联网或请求模型。原四档实验独立运行。
- 按 [NBA 全场让分试点](docs/codebase/spread-pilot.md) 用已保存快照离线拆解单场、锁定赛前预测并结算，对照基础方法和盘口。它独立于聊天与网站演示统计，目前不代表方法已经验证有效。
- 在独立的“比赛与盘口”页面查看 NBA 已开盘比赛、北京时间、让分与大小分、两侧赔率，切换日期和报价平台；点击“更新盘口”手动获取新数据。选好平台后可点“交给 AI 分析”进入聊天。
- 在 [今日预测](http://127.0.0.1:5173/predictions) 选择赛前比赛并点「现在分析」，用本机当前快照查看前期判断。开赛前约一小时的自动复核会对照同场前期分析和已归档聊天结论。

更新盘口后，后台批量读取 NBA 官方伤病表。36 小时内的比赛若缺表或仅一方提交，才考虑 DunkAPI 备用名单。设置 `DOGHUNT_INJURY_FALLBACK=false` 可关闭盘口后台、聊天、前期分析和每日预测的伤病备用，保留独立的球队效率。开启联网和后台推演或 Agent 后，选中赛前单场分析时可核对 [NBA 官方伤病表和上一场技术统计](docs/api/README.md)。当场未提交不等于没有伤病。上一场正出场分钟会注明“仅单源”，不能当成本场已确认出战。普通网页摘要按比赛日初筛，Tavily 在有效发布方不足时最多再查一次，可能增加搜索用量。明确说“不联网”时跳过外部核对。固定对话沿用原资料，获取更新需开新对话。

**球队效率对照研究** 在 `backend/` 运行 `uv run --locked --extra research python -m app.integrations.league_logs --fetch --season-end 2027 --before 2026-12-17`。联网取两份公开表，统计到美东 12 月 16 日为止，终端输出与本机最新同赛季 DunkAPI 快照的差值。先核对覆盖日期和场次。不会更新日常资料或调用模型。详见[同场对照](docs/handoff/2026-12-17-球队效率公开数据对照.md)。

**已接通模型聊天与保存盘口联动。** 每次提问由后端读取最新保存的快照，不会自动请求外部盘口；有选场时只提供所选比赛及平台，未选场但提到球队时只提供这些球队的比赛，否则提供已保存的全部比赛与平台；聚焦到少数比赛时附带后端算好的多平台共识、盘口变动和两队休息天数（赛程来自 BALLDONTLIE 免费档，更新盘口时顺带获取，需配置 Key）。回答逐段显示，中途失败的半截内容会被丢弃。过期数据仍是旧快照，需要在比赛页手动更新。聊天在本标签页切页和刷新时保留，可在“历史对话”恢复近期完整归档。关闭标签页后，未归档内容可能丢失。后端连接成功只表示 FastAPI 能响应；“模型已配置”只检查配置齐全，不会自动调用模型。正式预测保存需单独开启。`0008` 至 `0009` 提供三档计划和双层预算，网页不会开启采集或推理。`0010` 为人机对比保存逐笔规则确认，注单修改后需要重新确认。`0011` 保存单场人工复盘，草稿与确认各自留档，确认不会自动发布经验。`0012` 分别记录赛程与终场最近采集时间，拒绝乱序改写。

## 第一次启动

需要 Node.js `^22.18.0 || >=24.12.0`、npm、Python 3.12 或以上，以及 uv。uv 是管理 Python 依赖和项目独立运行环境的工具；依赖会安装到 `backend/.venv/`，不会装进系统 Python。

在项目根目录打开终端：

```sh
cd "/Users/x_hoon/Operation DogHunt"
make setup
```

`make setup` 根据 `frontend/package-lock.json` 与 `backend/uv.lock` 安装已锁定的依赖。锁文件像一张准确的配料表，让下次安装尽量保持一致。此命令需要联网，但不会调用体育或 AI 接口。

随后开两个终端，都进入项目根目录。

终端 1 启动后端：

```sh
make backend
```

终端 2 启动前端：

```sh
make frontend
```

打开 [本地页面](http://127.0.0.1:5173)，先出现启动页；点击“进入系统”后，右上角应显示“后端已连接”。要停止服务，在对应终端按 `Ctrl+C`。

| 地址 | 用途 |
| --- | --- |
| `http://127.0.0.1:5173` | Vue 开发页面 |
| `http://127.0.0.1:5173/welcome` | 3D 启动页，只需启动前端即可查看 |
| `http://127.0.0.1:5173/matches` | 独立比赛与盘口页面 |
| `http://127.0.0.1:5173/records` | NBA 注单记录 |
| `http://127.0.0.1:5173/records/spread-pilot` | 全场让分试点 |
| `http://127.0.0.1:8000/api/v1/health` | 后端连通检查 |
| `http://127.0.0.1:8000/api/v1/model` | 模型配置状态，不消耗额度、不返回密钥 |
| `http://127.0.0.1:8000/api/docs` | 自动生成的接口说明与试用页面 |
| `http://127.0.0.1:8000/api/openapi.json` | 接口格式的机器可读说明 |

`/api/docs` 的交互界面会从公共 CDN 加载 Swagger UI 资源；断网时可直接查看 `/api/openapi.json`。CDN 就是向浏览器提供公共页面资源的服务器。

## 目录在哪里

```text
Operation DogHunt/
├── frontend/             Vue 页面、组件、页面切换和接口请求
├── backend/              FastAPI 接口、业务模块和存储预留位置
├── scripts/              已有手动工具：NBA 盘口取数
├── data/                 本地数据与盘口快照
├── docs/                 需求、目录说明、使用说明和交接
├── .env.example          已有盘口脚本的配置示例
├── .env.local            本机盘口与赛程 Key，不提交、不在前端使用
├── .gitignore            排除密钥、依赖和运行产物
└── Makefile              常用启动命令
```

每个子目录负责什么、下一步往哪里写，见 [项目目录说明](docs/guides/项目目录说明.md)。

## 本机存储与长期记忆

PostgreSQL 和 Milvus 的启动、迁移与健康检查见 [本机开发存储](deploy/README.md)。聊天记忆默认 `DOGHUNT_MEMORY_MODE=off`；`shadow` 只记录召回结果的 ID 等诊断信息，`on` 才把参考笔记加入给聊天模型的提示。`/memory` 默认访问本机记忆库，演示需在页面显式打开；支持编辑、确认、停用、忘记与恢复。自动抽取 `DOGHUNT_MEMORY_WRITE` 默认关闭，启用后每次完整聊天可能额外调用一次模型并计费；请先完成数据库迁移、父块初始化，并验证撤销流程。自关系库重建当前向量索引：在后端运行 `uv run --locked python -m app.services.memory rebuild`，不删除集合或关系数据。已有本机 BGE-M3 缓存和 `embed` 依赖时，可用 `uv run --locked python -m app.services.memory.evaluate` 跑隔离召回评测。HTTP 嵌入默认不配置；显式选择外部嵌入时，召回会发送查询文字和截断前文，索引会发送记忆标题和正文或父块摘要，详见 [API 清单](docs/api/README.md)。

P5.5 复跑需要已安装 `embed` 依赖和本地 BGE-M3 权重。已有本轮隔离缓存时，从仓库根目录执行（只读缓存，不会下载）：

```sh
(
  bench="$PWD/data/app/memory-benchmark"
  cd backend && UV_PROJECT_ENVIRONMENT="$bench/venv" HF_HOME="$bench/hf" HF_HUB_CACHE="$bench/hf/hub" \
    OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 uv run --offline --locked --no-sync \
    python -m app.services.memory.evaluate
)
```

使用自行准备的 `embed` 环境和缓存也可以在 `backend` 运行 `uv run --offline --locked --no-sync python -m app.services.memory.evaluate`。报告包含固定样例哈希、相关/无关原始分数和三种父块模式的召回结果。退出 1 表示没有模式达到 8/10，退出 2 表示模型或评测索引不可用。建议模式不会自动写回配置；此命令不测 Milvus 性能。

## 配置与密钥

默认配置不需要任何 Key，就能启动页面；发送聊天需要配置模型。需要修改配置时：

- 后端：参考 `backend/.env.example` 新建 `backend/.env`；程序会按后端目录定位，操作系统环境变量优先。
- 前端：参考 `frontend/.env.example` 新建 `frontend/.env.local`，可修改开发时的后台转发地址；修改后重启前端。
- 已有盘口脚本：继续读取根目录 `.env.local` 中的 `THE_ODDS_API_KEY`，与模型配置独立。
- 赛程（可选）：在同一个 `.env.local` 加 `BALLDONTLIE_API_KEY=`（[app.balldontlie.io](https://app.balldontlie.io) 免费注册），更新盘口时后端顺带取近几天赛程存到 `data/schedule/`；不填则跳过，聊天里的休息天数显示为缺失。

### 聊天模型

在本机开发网页打开 **设置 → 聊天模型服务商 → 新增模型配置**，选择供应商或自定义 API，填写 API 根地址、协议、模型 ID 和密钥，再保存并启用。下一次聊天会使用选中的模型，也可以切回后台默认。保存、切换和查看状态只访问本机后端。发送聊天会把对话和用于分析的资料交给选中的供应商，可能产生费用。

页面配置默认保存在 `data/app/model-settings.json`（Git 忽略，文件仅当前用户可读写）。远程部署请用 `backend/.env` 设置默认模型。本项目使用独立凭证，配置变量参见 `backend/.env.example`。

- `DOGHUNT_MODEL_BASE_URL` 为供应商 API 根地址，版本前缀按供应商要求填写。`DOGHUNT_MODEL_PROTOCOL` 可选 `responses`（默认）、`chat_completions`、`anthropic_messages`。
- `DOGHUNT_MODEL_API_KEY`：中转站 Key，仅保存在后端。
- `DOGHUNT_MODEL_NAME`：用户在中转站选择的模型标识，必须与供应商支持的名称一致。
- `DOGHUNT_MODEL_REASONING_EFFORT`：控制模型在回答前投入多少思考，默认 `high`（高）；可设为 `none`、`minimal`、`low`、`medium`、`high`、`xhigh`，具体档位须由所选模型和中转站支持。后台默认配置使用 Responses 协议时发送 `reasoning.effort`。网页保存的配置采用供应商默认思考强度。
- `DOGHUNT_MODEL_EXTRA_HEADERS`：仅供应商明确要求时填写的额外认证头，JSON 格式，默认 `{}`；不从其他应用导入。
- `DOGHUNT_MODEL_TIMEOUT_SECONDS`：默认 120 秒，总等待时间受限制。
- `DOGHUNT_MODEL_MAX_OUTPUT_TOKENS`：默认最多生成 4096 tokens；tokens 是模型计算用量的文字单位，此预算同时包含思考与最终回答。极高强度可能增加等待和用量；若回答被截断，应结合预算和超时配置调整。

修改 `.env` 后重启后端，再点击页面“检查配置”。配置是独立副本，Codex 后续切换模型或更新认证不会自动同步到网站。

打开聊天页，输入真实资料或明确标记的假设资料并点击“发送”。输入“今天有哪些比赛”会查本机赛程，输入“第 2 场”选中上一列表中的比赛。查询和选场均不调用模型。正式提问可能产生多次模型请求，同一会话串行处理，不自动重试。单条最多 12000 字符，单次发送最多 41 条消息、共 60000 字符，超限时自动摘取早期要求并保留近期问答。异常后输入保留，可手动重试；超时不保证供应商未计费。

聊天回答逐段显示。后端核对所选协议的完成状态后交付完整回答。网页安全排版模型回答。

浏览器请求 `/api/v1/health`，Vite 再把 `/api` 转发到 `127.0.0.1:8000`。这种转发像一个收发窗口，页面只需使用自己的地址，不必额外配置跨站访问。

**任何 API Key 都不能放到前端代码或 `VITE_` 开头的变量里**，这些内容可以被浏览器用户读到。三个位置的真实 `.env` 文件都由 `.gitignore` 排除，只有 `.env.example` 示例可以提交。

## 构建与本地检查

```sh
# 检查 TypeScript，然后生成 frontend/dist/ 页面文件
make build

# 后端聊天与中转兼容性离线检查，不消耗模型额度
(cd backend && .venv/bin/python -m unittest discover -s tests -v)

# 后端启动后，验证真实 HTTP 响应
curl --fail http://127.0.0.1:8000/api/v1/health

# 从前端入口检查转发链路，前后端都需启动
curl --fail http://127.0.0.1:5173/api/v1/health
```

默认响应：

```json
{"status":"ok","app":"Operation DogHunt","environment":"development","version":"0.1.0"}
```

构建后可运行 `npm --prefix frontend run preview`，在 `http://127.0.0.1:4173` 本地预览；连接检查仍需要启动后端。

当前命令只监听本机。尚未配置公网部署、登录保护或生产运行方式；Vite 的开发转发和 preview 不属于生产服务器。部署时需要让 `/api` 转发到 FastAPI，并让其他前端页面路径回到 `index.html`，以支持刷新 `/memory` 等页面。

## 出问题时查看调用日志

后端运行时，每次请求都会记一条带编号的日志，写在 `data/logs/app-日期.jsonl`（保留 14 天）；聊天另存完整的提问、系统说明和回答到 `data/traces/`（保留最近 200 次）。两处都已被 Git 忽略，日志里的密钥会被替换成 `***`。

- 网页左侧栏底部点“调用日志”，或按 Ctrl/⌘+K 输入“日志”，打开 `/logs` 页面，按时间、类型或“只看有问题的”筛选，点开一次调用看它经过的每一步和出错的代码位置。
- 页面上的红色报错提示后面会附“编号 xxx，查看日志”，点它直接打开这次调用。
- 离线测试不写这两个目录；想换位置可设环境变量 `DOGHUNT_LOG_DIR`、`DOGHUNT_TRACE_DIR`。

## 已有盘口工具

侧栏“比赛与盘口”（`/matches`）提供比赛卡片，默认近 7 天，可切换今天、明天、全部已开盘；时间按北京时间显示。页面只读取已保存的快照，点击“更新盘口”才请求一次 The Odds API，通常消耗 2 credits，实际以页面返回为准。60 秒内不重复更新，无定时请求或自动重试；旧数据保留并标示采集与报价时间。

也可按 [API 取数使用说明](docs/guides/API取数使用说明.md) 独立运行 `scripts/fetch_nba_odds.py`，网站复用它的取数和保存逻辑。数据保存在 `data/odds/`，部署时需携带该脚本。数据源仅覆盖已开盘比赛，空列表不能证明全天没有比赛。聊天每次发送时读取该目录最新快照，并保留来源、时间、主客方向和平台区分；前端只传比赛与平台标识，不传报价。已选比赛或平台在最新快照失效时，需重新选场或取消选择。

## 后续开发入口

1. 补充伤病、球队效率和赛果等可靠数据来源（赛程已接 BALLDONTLIE 免费档）。
2. 在现有快照分析基础上完善资料查询与正式预测记录。
3. 在实际存储基础上实现任务恢复、长期记忆及复盘统计。

产品需求见 [NBA 预测网站需求文档](docs/requirements/NBA预测网站需求文档.md)，最新实施状态见 [交接索引](docs/handoff/INDEX.md)，全部文档见 [文档总目录](docs/README.md)。

## 共同开发与敏感配置

项目源码、文档、`AGENTS.md`（项目协作规则）、`.agents/skills/`（项目 Skill 与模板）、依赖锁文件和示例配置均随仓库共享。文档中的 `https://relay.example` 是脱敏占位地址，不能直接用于连接。

真实 API Key、中转地址和额外认证只保存在本地 `.env` / `.env.local`，不上传。协作者按各目录的 `.env.example` 自行创建配置。依赖目录、构建产物和运行数据由 `.gitignore` 排除，安装和运行时自行生成。本机用户目录中的全局 Skill 与其他应用配置不属于本项目；项目需要共享的 Skill 已放在 `.agents/skills/`。

协作开发请为任务创建分支，完成后提交 Pull Request（把代码改动交给同伴检查、合并的申请）。仓库公开不等于所有人可直接修改，写入权限由仓库管理员单独邀请。

### 每日学习（工作区 0015，默认关闭）

在后端应用迁移至 0015 后按 [配置示例](backend/.env.example) 设置。开关均以 `DOGHUNT_` 开头。由后端进程运行，离线期间不会补造错过的赛前预测。首次部署或长期停机后，检查当天赛程覆盖和盘口数据是否可用。

- `FORECAST_DAILY_AUTO` 负责赛前留档。赛前 AI 复核需要可用模型和非空授权说明 `FORECAST_DAILY_APPROVAL_REF`。美东每天最多调用 `FORECAST_DAILY_MAX_CALLS` 次（默认 20），只在开赛前 65 到 60 分钟的窗口复核。取盘口会另耗数据额度。独立的 `FORECAST_LEARNING` 启动本机赛后核对和赛前校准，默认 900 秒一轮。单独开启学习可处理已有留档。
- `FORECAST_LEARNING_FETCH` 允许 BALLDONTLIE 查分，需要现有赛程配置。另开 `FORECAST_LEARNING_STATS` 才会补 CBS Sports 和公开技术统计。源码环境需安装已有 research 依赖，镜像构建已包含。仅查看页面不会触发取数。
- `FORECAST_LEARNING_AI` 需要独立授权说明 `FORECAST_LEARNING_APPROVAL_REF` 和可用模型。美东每天最多一次，每个比赛日最多总结一次，优先最新的完整比赛日。材料修订后旧总结失效。
- 赛前、赛后分别计次。请求前持久化预留次数，失败或超时也占一次，重启不会重置。两者均无需单价，旧的 `FORECAST_DAILY_MAX_COST` 与 `FORECAST_LEARNING_MAX_COST` 不再限制费用。供应商仍可能收费，聊天用量统计独立。
- 使用 `DOGHUNT_RESEARCH_JOURNAL` 指向已初始化的可写绝对路径。未连接审核簿时仍保留数字复盘。只有预登记、试算和复验通过且人工确认后，才可在下一次赛前 60 分钟档使用。撤回从下一次锁定起恢复原始算法。详见[实施与验收记录](docs/handoff/2026-12-19-每日自动复盘与持续学习.md)。
