# Operation DogHunt

以聊天为入口的 NBA 分析项目。前端采用 **Vue 3 + TypeScript + Vite + Vue Router**，后端采用 **FastAPI**。

Vue 负责页面；TypeScript 帮忙提前检查代码中的常见错误；Vite 负责启动开发页面和打包；Vue Router 负责页面之间的切换；FastAPI 负责后台接口。

项目用到的外部 API、后端接口、配置位置和地址变更维护方式，统一见 [API 地址清单](docs/api/README.md)。修改接口地址后使用 `$api-address-maintenance` 同步。

## 本机 Docker

在 Docker Desktop 启动 **doghunt** 组后打开 [DogHunt](http://127.0.0.1:5173)。首次创建和更新代码用 `make storage-up`。启停、运行配置、备份和持久化位置见 [Docker 使用说明](deploy/README.md)。

## 当前可以做什么

当前配置：使用用户填写的项目独立 Key、`https://relay.example` 与 `gpt-6.2-sol`，真实网站后端已返回“项目模型连接成功。”。修改 `backend/.env` 后需重新加载后端；不读取或导入其他应用凭证。

- 打开网站先看到可旋转、缩放的 3D 指挥室启动页：点击“进入系统”进入下面的功能，也可以从左侧菜单或场景里的设备直接进入某个模块。同一标签页进入一次后不再出现，访问 `/welcome` 可以再看。声音默认关闭。
- 在启动页点“开始比赛 PLAY”，战术桌会变成球馆，可以用键盘或手柄打一场 3v3 街机篮球（WASD 移动、Shift 加速、J 投篮、K 传球、L 变向或抢断、Esc 暂停；防守时不按加速键会面向持球人滑步）。电脑对手的能力比玩家一方略高。只需启动前端。
- 进入系统后是延续启动页风格的深色控制台：左侧六个工位，顶部状态条显示盘口快照、模型配置、后端连接和北京时间，按 `Ctrl+K` 可以快速跳转。聊天首页和比赛与盘口用后端的真实数据，需要启动前后端。
- 预测记录页默认只读 NBA 全场让分试点台账，可单独进入沙盘演示。效果统计页展示沙盘演示数据。长期记忆页默认读取本机记忆库，也可单独开启演示。
- 设置页显示真实的运行状态，并可调整只保存在本机浏览器里的显示偏好（赔率格式、默认报价平台、动态背景、演示数据）。
- 页面自动请求后端连通检查，在顶部状态条显示实际连接状态；失败时点一下可以重新检查。
- 填写本项目独立的模型配置后，在聊天页调用指定模型，直接询问已保存的比赛与盘口，或补充资料继续追问。
- 查看 FastAPI 自动生成的接口文档。
- 继续独立使用已有的手动盘口取数脚本。
- 按 [NBA 全场让分试点](docs/codebase/spread-pilot.md) 用已保存快照离线拆解单场、锁定赛前预测并结算，对照基础方法和盘口。它独立于聊天与网站演示统计，目前不代表方法已经验证有效。
- 在独立的“比赛与盘口”页面查看 NBA 已开盘比赛、北京时间、让分与大小分、两侧赔率，切换日期和报价平台；点击“更新盘口”手动获取新数据。选好平台后可点“交给 AI 分析”进入聊天。

**已接通模型聊天与保存盘口联动。** 每次提问由后端读取最新保存的快照，不会自动请求外部盘口；有选场时只提供所选比赛及平台，未选场但提到球队时只提供这些球队的比赛，否则提供已保存的全部比赛与平台；聚焦到少数比赛时附带后端算好的多平台共识、盘口变动和两队休息天数（赛程来自 BALLDONTLIE 免费档，更新盘口时顺带获取，需配置 Key）。回答逐段显示，中途失败的半截内容会被丢弃。过期数据仍是旧快照，需要在比赛页手动更新。聊天在页面切换时保留，刷新或关闭网站后清空。后端连接成功只表示 FastAPI 能响应；“模型已配置”只检查配置齐全，不会自动调用模型。正式预测保存、记忆自动写入和通用后台任务仍未实现。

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

打开聊天页，输入真实资料或明确标记的假设资料并点击“发送”。每次发送会产生一次模型请求，带上当前页面的历史对话；不自动重试，同一后端进程同时只允许一个请求。默认每轮最多 20 次提问，单条最多 12000 字符、总上下文最多 60000 字符。异常后输入保留，可手动重试；超时不保证供应商未计费。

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
