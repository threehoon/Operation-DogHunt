# 聊天助手提示词

首页聊天框模型的静态提示词。设计依据见 [聊天预测提示词设计文档](../../../../docs/design/聊天预测提示词设计文档.md)，读取与拼装代码在 `app/services/chat/prompt/`。

## 当前版本

以 `versions.lock.json` 的 `active` 为准，下表同步列出：

| 顺序 | 模块 | 当前版本 | 内容 |
| --- | --- | --- | --- |
| 1 | role | `chat_role_v1` | 角色与能力边界 |
| 2 | sources | `chat_sources_v6` | 来源分级、采集时间和冲突处理 |
| 3 | odds | `chat_odds_v11` | 选场、平台、时效及卡片字段，区分净胜分、让分点和总分线 |
| 4 | method | `chat_method_v9` | 按服务端分析卡解释。新资料和假设另写有条件的判断 |
| 5 | output | `chat_output_v7` | 结论置顶，按玩法引用依据、预计范围和把握原因 |

另有一个**可选附加块**，不进静态拼装，只在用到该能力时追加：

| 附加块 | 当前版本 | 内容 |
| --- | --- | --- |
| agent | `chat_agent_v2` | Agent 模式的工具使用规则，含受限联网的四类事实与来源分级；`{max_calls}`、`{max_web_calls}` 由后端按配置替换 |

版本文件放在 `modules/{模块}/`，例如 `modules/method/chat_method_v8.md`。拼装：五个静态模块按上表顺序用空行连接，再由 `service.py` 追加当前北京时间、快照说明和 `<saved_odds_snapshot>`。Agent 模式另在静态提示词后追加附加块（`agent.py` 读取，不参与静态哈希）。时间和快照不进静态哈希。后端进程只读一次文件，改完要重启后端。

## 其他文件

| 文件 | 用途 |
| --- | --- |
| `versions.lock.json` | 当前版本、各文件哈希与字数、静态提示词哈希；按版本名登记，由命令生成，不手写 |
| `modules/{模块}/` | 各模块的全部版本文件，旧版本保留 |
| `records/CHANGELOG.md` | 改版记录 |
| `records/issues.md` | 使用中发现的问题 |
| `eval/eval_cases.md` | 回归问题集 |
| `eval/snapshots/` | 回归用的固定盘口快照（S-）和赛程比分、伤病资料（D-），用法见 `eval_cases.md` |

## 修改方法

1. 直接改文件也可以，改完调用 `$chat-prompt-maintenance`，它会补版本号、改版记录和锁文件。
2. 已登记的版本内容不能再改，哪怕只是错别字；改动一律存为新版本，旧文件保留。
3. 漏了记录时，离线测试 `test_chat.py` 会失败并提示运行 Skill。

```sh
cd backend
.venv/bin/python -m app.services.chat.prompt check
# 改了附加块（modules/agent/）时，除了 --active 还要切换附加块：
.venv/bin/python -m app.services.chat.prompt lock --active chat_role_v1 chat_sources_v6 chat_odds_v11 chat_method_v9 chat_output_v7 --addon agent=chat_agent_v2
```
