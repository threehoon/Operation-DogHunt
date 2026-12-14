# 在本机启动 DogHunt

在 Docker Desktop 的 Containers 页面找到 **doghunt**，点击组名旁的启动按钮，等后端健康后打开 [DogHunt 网页](http://127.0.0.1:5173)。停止时点击同一组的停止按钮。旧的 doghunt-dev 组用于保留迁移源。

## 在终端操作

在仓库根目录运行以下命令。

| 操作 | 命令 |
| --- | --- |
| 首次创建、代码更新后构建，或再次启动 | `make storage-up` |
| 看三个容器状态 | `make storage-ps` |
| 检查本机端口、数据库和向量列 | `make storage-check` |
| 查看最近日志并跟随输出 | `make storage-logs` |
| 停止并保留容器，可从 Desktop 再启动 | `make storage-down` |

编排在 [compose.local.yml](compose.local.yml)。首次设置时填好 `backend/.env` 的数据库密码和本项目的模型配置。体育服务 Key 来自根目录可选的 `.env.local`。修改运行配置后执行 `make storage-up` 重新读入。数据库首次创建时使用该密码，已有卷更换密码需要同步修改数据库角色。网页端口可通过 `DOGHUNT_WEB_PORT` 调整。

## 文件与记忆

- 网页由 Nginx 提供，浏览器的 `/api/` 请求经组内共享的 Unix socket（本机容器间专用的通信文件）送往 FastAPI。只有网页端口绑定 Mac 的回环地址。
- 后端通过 `postgres:5432` 读写 PostgreSQL 17 的 `doghunt`。卷 `doghunt_pgvector_data` 保存 NBA 注单、长期记忆和父子块向量。迁移由后端启动时的 `alembic upgrade head` 执行。
- 仓库现有 `data/` 挂载至 `/opt/doghunt/data`，盘口、SQLite 台账、聊天归档和模型权重沿用原文件。容器以 CPU 加载 `data/app/memory-benchmark/hf/hub/models--BAAI--bge-m3` 中的 BGE-M3。换机器时同时带上该目录和数据库备份。
- Docker 组默认打开记忆读取。自动抽取沿用 `DOGHUNT_MEMORY_WRITE` 开关，默认关闭。可在 [存储健康页](http://127.0.0.1:5173/api/v1/health/storage) 查看数据库、向量和嵌入状态。
- 启动时，后端会用本地模型试读一次记忆。Docker 中每次聊天最多等 3 秒检索记忆，查到就立即回答；超时后聊天继续。可用 `DOGHUNT_MEMORY_TIMEOUT_MS` 调整。
- 重建派生的搜索数据时运行 `docker compose --env-file backend/.env -f deploy/compose.local.yml exec backend python -m app.services.memory rebuild --preserve-records`，保留原来的状态、摘要和版本。日常到期整理使用 `expire`。

## 备份与迁移

全库备份包含笔记正文，保存在不进入 Git 的私人目录。下面命令在仓库根目录运行，每次使用新的文件名。

```sh
umask 077
mkdir -p data/app/backups
docker compose --env-file backend/.env -f deploy/compose.local.yml exec -T postgres \
  pg_dump -U doghunt -Fc doghunt > "data/app/backups/doghunt-$(date +%Y%m%d-%H%M%S).dump"
```

恢复到独立项目的空 PostgreSQL 17 + pgvector 数据卷时，先只启动 postgres，检查目标挂载和 public 中的表数量，再将整库备份传给容器内的 `pg_restore --single-transaction --exit-on-error -U doghunt -d doghunt`。应用升级、重建前先全量核对原表与序列。旧备份和旧卷保留供对照。切换后的新写入在新卷上，应单独备份。

新机器使用空数据库时，运行 `make memory-seed` 初始化五个固定分类。从备份恢复后沿用原有分类和编号。
