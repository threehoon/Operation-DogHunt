# 聊天助手提示词

首页聊天框模型的静态提示词。当前策略见 [篮球数据分析师开发文档](../../../../docs/plans/2026-12-14-篮球数据分析师策略框架与开发文档.md#decision)，读取与拼装代码在 `app/services/chat/prompt/`。

## 当前版本

以 `versions.lock.json` 的 `active` 为准，下表同步列出：

| 顺序 | 模块 | 当前版本 | 内容 |
| --- | --- | --- | --- |
| 1 | role | `chat_role_v4` | 独立判断比赛走势和价格，单独复核正式记录。 |
| 2 | sources | `chat_sources_v17` | 区分球员终场样本、上一场分钟和本场伤病，明确各段场均与合计。 |
| 3 | odds | `chat_odds_v18` | 只问预测时给球队估分。明确问取舍时才按有效报价谈盘口线。 |
| 4 | method | `chat_method_v20` | 每项先形成综合估分，再核对价格与反证。 |
| 5 | knowledge | `chat_knowledge_v3` | 按 PRE、ANA、DAT 和 DEC-02 分工取用方法。独立实验的引文要求不进入日常回答。 |
| 6 | output | `chat_output_v25` | 单场默认每项给一个综合预测和一句比赛依据。正式取舍独立记录。 |

另有**可选附加块**，不进静态拼装，只在用到该能力时追加：

| 附加块 | 当前版本 | 内容 |
| --- | --- | --- |
| analyst | `chat_analyst_v13` | 初判区分同一球员的负荷和效率变化，出战与替代职责另核。 |
| agent | `chat_agent_v14` | 工具未找到关键事实时按已有依据完成估分。报价无法核实时保留估分及比赛依据。 |

版本文件放在 `modules/{模块}/`，例如 `modules/method/chat_method_v8.md`。拼装：六个静态模块按上表顺序用空行连接，再由 `service.py` 追加当前北京时间、快照说明和 `<saved_odds_snapshot>`。Agent 模式另在静态提示词后追加附加块（`agent.py` 读取，不参与静态哈希）。两段式分析开启时（默认开启，见 `chat_analyst_pass`），`service.py` 先用静态提示词 + analyst 附加块做后台推演（配置联网时允许模型自主调用 `web_fact`，有调用次数、轮次与总时限，过程不进入前端事件和存档正文），再把备忘录注入最终回答提示词；Agent 模式开启时不叠加这一层。时间和快照不进静态哈希。后端进程只读一次文件，改完要重启后端。

## 其他文件

| 文件 | 用途 |
| --- | --- |
| `versions.lock.json` | 当前版本、各文件哈希与字数、静态提示词哈希；按版本名登记，由命令生成，不手写 |
| `modules/{模块}/` | 各模块的全部版本文件，旧版本保留 |
| `records/CHANGELOG.md` | 改版记录 |
| `records/issues.md` | 使用中发现的问题 |
| `eval/eval_cases.md` | 回归问题集 |
| `eval/snapshots/` | 回归用的固定盘口快照（S-）和赛程比分、伤病资料（D-），用法见 `eval_cases.md` |

每轮的 `<prediction_review>` 和 `<knowledge_base>` 由 [聊天服务](../../services/chat/service.py) 拼装。复核按玩法生成，知识库正文按独立版本读取，两者都不计入静态字数。

## 修改方法

1. 直接改文件也可以，改完调用 `$chat-prompt-maintenance`，它会补版本号、改版记录和锁文件。
2. 已登记的版本内容不能再改，哪怕只是错别字；改动一律存为新版本，旧文件保留。
3. 漏了记录时，离线测试 `test_chat.py` 会失败并提示运行 Skill。

```sh
cd backend
.venv/bin/python -m app.services.chat.prompt check
# 改了附加块（modules/analyst/、modules/agent/）时，除了 --active 还要切换附加块：
.venv/bin/python -m app.services.chat.prompt lock --active chat_role_v4 chat_sources_v15 chat_odds_v16 chat_method_v17 chat_knowledge_v3 chat_output_v18 --addon agent=chat_agent_v12 --addon analyst=chat_analyst_v9
```
