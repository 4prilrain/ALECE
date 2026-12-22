# ALECE 架构概览

Claude（Anthropic）参与了 ALECE 的架构设计。

ALECE 将方案设计、工程写入和结果复核分开。模型提出的方案不等于已经生成的工程。

- **方案设计**：工作台保留用户原话和补充条件，模型据此提出器件与连接方案。
- **工程写入**：只有用户确认且支持执行的方案才能进入绘制阶段。缺少执行器时保留方案，不为迁就执行器而替换主控。
- **结果复核**：重新打开嘉立创 EDA 原生工程，核对实际连接。工程检查不能替代实物测试。

参见[交互产品：选型与历史工程复核](interaction.md)。

## 从哪里读起

- 第一次运行：按[开发入门](development/README.md)离线生成一份 I²C 提案，不启动 EDA。
- 跟踪一次执行：看[模块接口与证据](architecture/interfaces.md)，区分工作台票据和命令行确认码。
- 增加硬件、模型或 EDA 操作：先看[扩展指南](development/extensions.md)。
- 理解约束：[确认与重放](adr/0001-approval.md) · [独立回读](adr/0002-observation.md) · [执行器选择](adr/0003-adapters.md)。

## 两条入口，不是一条通用流水线

```text
工作台界面 → workbench.Handler → Desk.preview → 草稿或可执行提案
                                    Desk.start → _generate → 按任务类型执行
命令行 → cli.main → workflow.plan_* → approved → build → review → audit
```

工作台的不同任务有各自的准备和复核逻辑。例如，整机分支调用 `product.build`，不能假设每个工程都能交给命令行 `workflow.audit`。反过来，结构化的 `plan-bus` 不必经过模型或工作台。

**能力边界**：能提出方案、能查到器件、能画局部电路和能生成整机是四种不同能力。当前 [product.py](../alece/product.py) 的 `ADAPTERS` 为空；保留整机构建和历史复核代码不代表开放了新整机生成。局部研究结果只覆盖实际检查的对象，不能推导出整机可制造、可下单或已通过实测。
