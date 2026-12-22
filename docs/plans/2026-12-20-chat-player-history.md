# 球员逐场历史库与双窗口对照 Implementation Plan

**Goal:** 使用本机已保存的终场数据，支持可核对的同队同人表现变化。
**Architecture:** 原 JSON 保留，可重建 SQLite 按比赛、球队、采集版本保存整份出场记录。聊天在开赛前按本轮时点读取，原有估分不变。

## Global Constraints
- 不刷新外部数据，不部署或提交。只用隔离样例写入测试，真实目录只读盘点。
- 保留旧分钟、原接口和原锁定版本，后端目录用 `.venv/bin/python -m unittest discover -s tests -q` 验证。

## Review Focus
1. 时间与身份、订正和重复补录由 Task 1 验证。
2. 个人样本量、跨队与前后窗口混用由 Task 2 验证。

### Task 1: 球员历史索引
**Files:**
- Create: `backend/app/integrations/player_history.py`
- Modify: `backend/app/integrations/previous_box.py`
- Test: `backend/tests/test_player_history.py`

**Interfaces:**
- Consumes: CBS 已验证的整队终场版本。
- Produces: `previous_box.historical(game, now)` 原结构，截止时点前可用的最近一版。提供本地扫描及显式补录。

- [ ] 先测试重复、订正、时间截止、隔离和损坏降级，运行 `.venv/bin/python -m unittest discover -s tests -p test_player_history.py`。
- [ ] 原缓存写入后增量索引，按时间查两处可信版本并复测。

### Task 2: 前后五场个人比较
**Files:**
- Modify: `backend/app/services/chat/player_form.py`, `backend/app/services/chat/evidence.py`, `backend/tests/test_chat_player_form.py`
- Create: `backend/app/prompts/chat/modules/output/chat_output_v23.md`, `backend/app/prompts/chat/modules/analyst/chat_analyst_v13.md`

**Interfaces:**
- Consumes: `previous_box.historical(game, now)` 与同季最近十场日志。
- Produces: `player_form.players[].previous5` 与前后五场样本门槛，沿用原表格和盲判输入。

- [ ] 先写前后各至少三场、部分缺失、身份变化、算术与显示用例，再运行 `.venv/bin/python -m unittest discover -s tests -p test_chat_player_form.py`。
- [ ] 锁定提示词，同步记录和代码地图，复跑全套及独立复核。
