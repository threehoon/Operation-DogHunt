# 文档总目录

**共编篮球分析方法**　[NBA 预测知识库](knowledge/README.md) 收录赛前证据、分析方法、让分与大小分判断及复盘案例。草稿已用于[独立判断实验](knowledge/预测系统接入约定.md)，未接入日常预测。

**篮球策略开发从这里开始**　[篮球数据分析师策略框架与开发文档](plans/2026-12-14-篮球数据分析师策略框架与开发文档.md) 统一说明数据缺口、计算、验证和任务顺序。实验室文档保留已登记的研究协议，效果统计文档负责产品流程。

`docs/` 按用途分文件夹，根目录只放这份目录。新文档先找对应的文件夹；放不进现有分类时，按 [$folder-organization](../.agents/skills/folder-organization/SKILL.md) 定位置。

| 文件夹 | 放什么 | 现有文档 |
| --- | --- | --- |
| [knowledge/](knowledge/README.md) | 预测知识与案例 | [知识库目录](knowledge/README.md)、[写作规范](knowledge/条目写作规范.md)、[后续接入约定](knowledge/预测系统接入约定.md) |
| [requirements/](requirements/) | 产品需求 | [NBA 预测网站需求文档](requirements/NBA预测网站需求文档.md) |
| [design/](design/) | 页面与提示词、功能块的设计 | [3D 动漫启动页设计文档](design/3D动漫启动页设计文档.md)、[功能块提示词与校验开发文档](design/功能块提示词与校验开发文档.md) |
| [plans/](plans/) | 执行方案、开发文档、测试方案，带任务状态 | [篮球数据分析师策略框架（主入口）](plans/2026-12-14-篮球数据分析师策略框架与开发文档.md)、[效果统计与持续进化系统开发文档](plans/2026-12-14-效果统计与持续进化系统开发文档.md)、[预测策略实验室与迭代执行文档（实验协议）](plans/2026-12-13-预测策略实验室与迭代执行文档.md)、[Agent 化改造方案](plans/2026-12-01-Agent化改造方案.md)、[数据库与向量库接入开发文档](plans/2026-11-15-数据库与向量库接入开发文档.md)、[调用日志与查看页执行方案](plans/2026-11-15-调用日志与查看页执行方案.md) |
| [guides/](guides/) | 使用说明和目录约定 | [API 取数使用说明](guides/API取数使用说明.md)、[项目目录说明](guides/项目目录说明.md) |
| [api/](api/README.md) | 全部 API 地址清单（真实中转地址只在被 Git 忽略的本地文件里） | [API 地址清单](api/README.md) |
| [codebase/](../CODEBASE.md) | 代码地图子块，入口是根目录的 `CODEBASE.md` | [代码现状说明书](../CODEBASE.md) |
| [handoff/](handoff/INDEX.md) | 每次开发的交接记录 | [交接索引](handoff/INDEX.md) |
| [assets/](assets/) | 文档用到的图片 | — |

聊天提示词的版本、改版记录和回归用例不在这里，放在 [backend/app/prompts/chat/](../backend/app/prompts/chat/README.md)。
