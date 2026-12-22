# 模块接口与证据

以下是仓库内部调用约定，不是对外稳定的 SDK。路径相对仓库根目录。修改接口时同时检查生产者、消费者和保存过的记录。

## 工作台：从原话到任务

| 调用点 | 输入与返回 | 调用方要处理的边界 |
| --- | --- | --- |
| [providers.proposals](../../alece/providers.py) | `provider, context` 和关键字 `name, prompt, schema`；迭代得到 `(attempt, value)` | 格式纠正和设计纠正共用最多两次尝试。输出仍需领域校验；不要把连接探测当成方案通过。 |
| [architecture.review](../../alece/architecture.py) | `text, plan` → `requirements.compare` 的结果 | 仅当无待答问题且所有模块均可转换时传入 `lowering=True`。`workbench.require_alignment` 遇到 `blocked` 抛出 `Notice`。 |
| [workbench.delivery](../../alece/workbench.py) | 从方案卡的 `description`、`architecture` 和选型结果派生选项 | 选项不写回已保存方案。需要外部装配布局时，`study_for` 不提供普通研究入口。 |
| `product.decide` / `product.proposal` | 前者调用 `hardware_design.choose`；后者验证选型并调用匹配执行器，返回含 `hardware`、`product`、`panel` 的确认卡 | 无匹配时不得调用备用主控。确认卡是数据，不是执行授权。 |
| `Desk.start(ticket, automatic=False)` | 从 `drafts` 取出卡片、来源和时间；启动后台 `_generate`，返回任务状态 | 先检查模式、忙碌状态和 EDA 可用性。取出后即使过期或执行器复查失败，票据也不放回。`building` 不是完成。 |

## 命令行：用 I²C 分支追踪文件

1. [workflow.plan_bus](../../alece/workflow.py) 接收新目录 `Path` 和已解析的记录。`Fanout.parse` 检查输入，`record()` 与 `propose_fanout` 分别生成 `request.json` 和 `proposal.json`。`_save_plan` 返回 `(request, design, token)`，拒绝已有目录。
2. `approved(root, token)` 按 `i2c.fanout/1` 重新解析并生成提案。返回第三项是**完整摘要**，不是短确认码。`build` 取得写锁后创建 `execution/project/*.eprj3`，由 EDA 初始化文档身份。
3. [LCEDA.session](../../alece/eda/client.py) 检查新会话、无头模式、路径和归属。写会话执行 `draw`，关闭后另开读会话，向 `observe` 传入写入返回的 `identity` 作为预期值。`execution/sessions.json` 记录读写会话、批准摘要和工程相对路径。
4. `review(root)` 读取 `execution/observe.json`；本分支调用 [inspect_fanout](../../alece/verify.py)，参数是端口数、工程身份和观测结果。其他规格走各自检查器，不能仅靠更改 `schema` 复用验收结论。
5. `build` 保存根目录的 `manifest.json` 和 `report.json`，最后返回 `audit(root)` 的结果。清单覆盖范围由 `evidence(root)` 定义，不是整个目录的备份。`audit` 检查清单、重算复核并比较报告；**不会启动新的 EDA 会话**。

## 故障定位

- 未产生票据：先看待答问题、原话差异、模式和执行器匹配。不要向前端硬塞 `ticket`。
- 已有 `execution/`：查 `execution/events.jsonl` 的最后一次操作和会话归属。`unknown` 表示结果不确定，先人工核实，不自动重发或关闭其他会话。
- 复核不一致：保留原目录，对照请求、观测和报告定位差异。不要重写清单来让旧结论重新生效。历史整机按[交互产品复核说明](../interaction.md)处理。
