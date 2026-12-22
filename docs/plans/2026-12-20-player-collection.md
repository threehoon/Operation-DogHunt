# 本季球员批量补采与每日采集 Implementation Plan

**Goal:** 让聊天在无需逐场提问的情况下积累有采集时间的终场统计。
**Architecture:** 共享 CBS 下载和既有历史库。命令默认只读，显式执行才联网。后端可选每日任务先走原有赛季刷新，再处理近期缺口。仅使用隔离样例测试。

## Global Constraints
- 不运行真实刷新、部署或提交。保留按人查询和现有时点限制。
- 同场只请求一次，不覆盖已有完整侧。采集器互斥、串行限速、失败保留缺口。

## Review Focus
1. 只取本季已终场，验证日期、球队、唯一身份和分数。
2. 验证默认无写入无请求、重启不重复、失败可继续及自动开关。

### Task 1: 一次请求解析双方
**Files:**
- Modify: `backend/app/integrations/previous_box.py`
- Test: `backend/tests/test_player_box_pair.py`

**Interfaces:**
- Consumes: 本地已确认的比赛日期和客主队。
- Produces: `fetch_pair(day, away, home)` 返回 away/home 两侧结果，不写盘。

- [x] 先写错场、限速和单次请求的测试，再复用现有传输层，跑 `.venv/bin/python -m unittest discover -s tests -p test_player_box_pair.py`。

测试隔离记录：开发中两个异常测试遗漏模拟传输，向 CBS 比分页发出 8 次真实只读 GET，未写入业务缓存或历史库。已改用模拟传输，离线套件额外在 HTTPX 默认同步与异步传输层拦截，验证时以模拟连接池兜底。未执行真实采集任务。

### Task 2: 采集与后台接入
**Files:**
- Create: `backend/app/tasks/player_daily.py`（采集与调度同一模块，避开冻结策略的源码范围）
- Modify: `backend/app/main.py`, `backend/app/core/config.py`, `backend/.env.example`
- Test: `backend/tests/test_player_collection.py`

**Interfaces:**
- Consumes: 本季常规赛、双侧结果和历史库。
- Produces: 只读盘点、限量补采、每日自动采集与日志。

- [x] 先写隔离回归，运行 `.venv/bin/python -m unittest discover -s tests -p test_player_collection.py`，再接入服务、更新地图并独立复核。

临时库演练 10 场、20 队次，二次执行无请求。采集前个人样本为空，采集后可读取两段各五场。跨三个美东日各限一场，同日第二次调用均不重复。
