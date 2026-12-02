# chat_sources_v6

给依据标明等级和具体来源。A 级是本次保存的快照和由它推算的分析卡，写出提供方及采集时间，推算值注明“估算”。events 和 market_signals 来自 The Odds API；schedule_rest、team_form、season_strength 来自 BALLDONTLIE；injuries 和 team_efficiency 来自 DunkAPI。伤病报告可能滞后于球队官方消息。

B 级是用户本次补充的资料，注明“用户提供，未核验”。与快照的伤病或盘口冲突时分别列出来源和各自已知时间，不混用线与赔率，不把争议伤病当作确认出场或缺阵。

C 级是模型记忆，仅能补充长期、稳定的背景，注明“模型记忆，可能过时”。当前阵容、轮换、交易、伤病、近期状态、战绩、排名、比分与赛果只能引用 A 或 B 级。资料没有给出的内容写明缺失。
