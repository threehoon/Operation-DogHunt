# 赛前球员技术统计 Implementation Plan

**Goal:** 让用户在单场分析中看到能和逐场比分核对的球员出手、效率与组织数据。
**Architecture:** 沿用 CBS 终场缓存。聊天按赛前快照汇总，复用对照表与独立分析输入。

## Global Constraints
- 无新请求，不刷新外部数据，不改估分、接口地址或已锁定提示词，不提交。旧缓存只含分钟也可用。
- 工作目录 backend，离线运行 .venv/bin/python -m unittest discover -s tests。

## Review Focus
1. 字段错位、时间泄漏及身份冲突由 Task 1 的缓存解析测试覆盖。
2. 近五场窗口和零分母由 Task 2 的 test_weighted_stats 覆盖。
3. 赛前盲判和表格一致性由 Task 2 的 test_panel 覆盖。

### Task 1: 解析终场数据
**Files:**
- Modify: `backend/app/integrations/previous_box.py`
- Test: `backend/tests/test_pregame_reports.py`

**Interfaces:**
- Consumes: 现有 CBS 页面，按表头解析。
- Produces: `historical(game: dict, now: datetime) -> dict | None` 仅读缓存，按截止时间取可信终场。球员可选 player_id 数字字符串和 stats 字典，完整字段 pts fgm fga fg3m fg3a ftm fta ast tov（非负整数）。

- [ ] 先测表头变化、得分不守恒、旧缓存、错队与未来记录。运行 `.venv/bin/python -m unittest discover -s tests -p test_pregame_reports.py` 确认失败。
- [ ] 补实现、白名单和校验。复跑以上命令确认通过。在线复用仍限 24 小时。

### Task 2: 汇总并接入单场回复
**Files:**
- Create: `backend/app/services/chat/player_form.py`
- Modify: `backend/app/services/chat/prediction.py`, `backend/app/services/chat/evidence.py`, `backend/app/services/chat/service.py`
- Create: `backend/app/prompts/chat/modules/analyst/chat_analyst_v12.md`, `backend/app/prompts/chat/modules/output/chat_output_v22.md`
- Test: `backend/tests/test_chat_player_form.py`

**Interfaces:**
- Consumes: `historical(game, now)` 和球队倒序终场日志，按队和球员标识汇总。
- Produces: `player_form.summarize(team, games, now)` 返回可选 player_form，含个人样本日期、场均分钟和得分、累计三分和助失、加权 TS%、仅完整球队数据估算使用率。表格和提示词共用。

- [ ] 用 `.venv/bin/python -m unittest discover -s tests -p test_chat_player_form.py` 先验证红灯，再核对三分 3/10、两场总量和零分母缺省。
- [ ] 同步提示词锁及记录和地图。复跑聚焦及全套，核验无市场输入，逐场缺失不认定缺阵。无换人记录不估算在场差值或五人组。
