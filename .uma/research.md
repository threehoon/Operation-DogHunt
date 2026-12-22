---
artifact: research
status: draft
owner: lead
updated: 2026-12-13T17:09:47.271Z
---

# 效果统计与持续进化系统调研

负责人 lead · 2026-12-14 · v1.0 · 待审阅

## 背景与目标

单用户工作台需要把真实成交、赛前判断和终场验证连接起来。十轮讨论确认综合概览、AI 战绩、个人战绩、人机对比、比赛复盘和系统进化六个入口。首期要能在不调用模型、不刷新外部数据的条件下录入、核对和追溯真实记录。

## 调研范围、发现与证据

- [统计视图](../frontend/src/views/StatisticsView.vue) 的正式分支读专项试点，完整走势只在演示分支。聊天校准和用量在分支之外。导航预览标记见 [modules.ts](../frontend/src/startup/modules.ts)。
- [注单模型](../backend/app/models/wagers.py) 和 [仓储](../backend/app/repositories/wagers.py) 可记录同场多笔、修订号与状态变更时刻。缺实际成交时间、金额含义、实际净额与独立核对状态。列表[有分页](../backend/app/api/routes/wagers.py)，汇总应在后端算全量符合条件的记录。
- [聊天存档](../backend/app/core/applog.py) 默认保留最近 200 次。[校准](../backend/app/services/calibration.py) 对每场每玩法选最近记录。[服务](../backend/app/services/chat/service.py) 把程序卡与模型回复分别保存。不得把卡片直接当模型最终推荐。
- [采样](../backend/app/services/strategy_lab/sampling.py) 使用 1440、360、60、15 分钟。新方案使用 240、60、15 分钟，须独立协议。[结算](../backend/app/services/strategy_lab/settle.py) 隔离处理赛果修订。[研究审核](../backend/app/services/strategy_lab/review.py) 独立于正式记忆。原单日试验有独立授权边界，见[实验室执行文档](../docs/plans/2026-12-13-预测策略实验室与迭代执行文档.md)。

## 结论与风险

先做真实注单汇总和持久化赛前档案，复用五态结算、版本冲突保护、原始分析卡和实验室的验证逻辑。将漏采、无方向、未启用、未核对及统计失败分开表示。个人资金只取已确认人民币记录。研究资料和历史轨迹不可冒充正式前瞻样本。

## 未决事项

OPEN：美式赔率录入金额可能表示 Risk 或 To Win。先保留手填净额，未明确时禁用该笔金额推算。外部刷新、付费模型、长期任务的启用范围和预算需单独授权。此次只做静态核对。原有注单需求与规格的批准不延伸到新功能。
