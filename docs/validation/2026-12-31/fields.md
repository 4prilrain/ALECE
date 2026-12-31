# 记录字段与核对方法

[回到档案首页](README.md) · [运行索引](journal.csv) · [文件清单](manifest.json)

所有表均为 UTF-8，CSV 首行为字段名。时间为 UTC，耗时单位为毫秒。CSV 空白和 JSON 的 `null` 表示缺值、不适用或无法确认。数值 0 只出现在原始记录给出零或可数集合确实为空时。多值字段用竖线分隔。

## 如何关联

1. 用 `label` 查[运行索引](journal.csv)。每个编号只出现一次。按 `started_utc` 的日期在对应 JSONL 中找到同名行。缺起始回执的记录见[无日期分片](receipts/undated.jsonl)。
2. 用同一编号查[模型与工程对照](sessions.csv)。`journal_status=outside_journal` 表示该补充目录没有同名主记录。没有记账行仅表示未在所列来源读到事件，不能据此证明未调用模型。
3. 工程或设计有多个副本时按 `label` 与 `slot` 共同定位。`direct` 指同名目录下的直接结果，`study-N` 按该目录内观察文件与布线文件共有的工程目录列表排序编号，`entry-*` 指另存的子项。序号用来匹配相关记录，不承诺是版本号或运行顺序。
4. 用 `label`、`slot`、`source` 在[补充证据摘要](source-hashes.csv)中定位来源。`graph_route` 对应布线总表及分次表，`observe` 对应原生观察，`checks` 对应质量分项，`turn3` 对应第三轮。批次以 `batch` 值作为摘要表的 `label`。
5. 独立历史表以 `collection` 和 `label` 为一组。`channel`、`electrical`、`modules`、`wiring` 分别表示四组历史归档，组内工程使用匿名编号。`outputs` 表示后续单独保存的文件。独立日志还以 `stream` 区分输出和错误流。不要仅凭同名就合并早期表和运行索引。

## 退出状态与诊断

| 字段 | 解释 |
| --- | --- |
| `status`、`exit` | 运行表的 `zero_exit`、`nonzero_exit`、`unconfirmed` 分别为零退出、非零退出、缺少可采信的结果。部分反例本来就应拒绝，零退出也可能只代表成功检查了不合格设计。 |
| `category`、`runner` | 按入口程序、命令类型、记录编号和相关文件归类。一个任务可含多种操作，分类只表示主要线索。`other` 保留难以归类的脚本，`unknown` 表示缺少有效入口。 |
| `pinned_input`、`changed_files` | 日志中明确列出的输入快照名，以及结束回执中变化文件列表的长度。并行任务可能在同一时间修改源码，不能据此认定修改者。 |
| `supplemental_sources` | 主要同名补充材料的类型，可继续查阅其他表。非穷举。 |
| `exception_types`、`markers` | 从输出中识别的异常名和固定信号，可来自子任务。如 `ui_timeout` 表示页面等待超时，`no_design_turn3` 表示第三轮没有可执行设计，`connection_check_missing` 表示缺少已核对接线。标记不判定根因。 |
| `gaps`、`issues` | 运行索引和原件摘要中的回执缺口。`missing_result` 表示缺少结果文件，其他两类表示起始或结束文件无法读取。设计表中的同名字段另指设计问题计数。 |

[日志读数](log-metrics.csv)只提取有明确格式的单元测试、批量检查、反例与规范检查摘要。`unit_state` 保留日志中的 OK 或 FAILED，`unit_ms` 为报告的运行时间。`blocked_by_group` 按日志顺序保留各组报告的拦截项数。`all_checks_marker` 只标记出现过检查通过提示。缺项不补推测值。嵌套任务可以重复打印同一份摘要。

[质量检查分项](qa.csv)按原行编号 `seq` 保序。`local-qa358` 的第 13 行只有零填充，保留 `gap=zero_filled` 和空退出码。该任务前 12 条回执可读。[批次明细](batches.csv)中的 `reported_utc` 为批处理记账时间，可能稍晚于子任务结束时间。

## 模型、设计与原模型复核

- [调用明细](model-events.csv)按 `source` 区分工作台 `meter` 与独立 `usage`。只提取两类直接记账文件，避免重复展开对话、设计副本和评审嵌套的用量。`seq` 按文件内次序计数，`op_index` 指工作台操作行。事件可能包含历史上下文，不能据此推算账单或去重后的请求总量。
- `stage` 分为需求大纲、架构、物料、接线与复核。`status=ok` 表示该次调用返回，后续仍可因设计约束而被退回。`returned` 缺失时不按请求模型补写。
- [设计状态](designs.csv)中的 `catalog`、`assignments`、`instances`、`repairs`、`issues`、`gaps` 等表示集合大小，`nets` 为原记录给出的网络数。`review_states` 依原件顺序记录复核状态。
- [原模型复核](reviews.csv)按 `seq` 保序。原字段 `attempt` 可能重新编号。`applied` 表示采纳修订，`reviewed` 表示完成复核，`rejected` 表示退回，`blocked` 表示阻断。另有不可用和跳过。`reason_topics` 仅按固定词表提取原因主题，允许多个主题并存。没有公开模型原文。
- [会话与工程对照](sessions.csv)汇总 220 份工作台记账文件、170 份独立用量文件。30 份未提供调用行。操作序列包含无模型调用的步骤，各次调用可按明细表还原。`alignment_blocked` 为第三轮一致性判定，`observations` 是本次归档找到的观察文件数。

## LCEDA 读数与制造边界

[工程观察](observations.csv)保留每份观察文件的器件数、原生焊盘计数、走线、过孔、ERC 列表长度、DRC 总数与飞线数。`pad_count` 与[工程核对](board-checks.csv)中的 `pads` 口径可能不同。例如分阶段番茄钟的原生计数为 99，工程器件焊盘为 95。两者均保留。

`erc_entries`、工程回读的 `erc`、图页错误 `sheet_errors`、浮脚 `floating` 分列。ERC 分组不能直接解释成错误数。DRC 与飞线可能对应同一未连通问题。严格格式错误 `strict_errors`、制造预审及装配干涉独立计数。旧报告的 `fit` 与固件二进制大小只描述当次归档，不能证明实物装配或固件工作正常。

[布线过程](routing.csv)区分完成、取消、失败与保存时尚在运行。`running` 只描述历史回执，并不表示此刻仍在运行。[尝试明细](route-attempts.csv)只展开原记录已有的分次结果。没有分次信息的记录不补造尝试。`cancel_requested` 是取消请求，`state` 是所记录的状态。

`review` 表示评审状态。`order_ready`、`physical_verified` 和 `stock_verified` 只转录原件中存在的布尔值。归档没有授予生产、采购或上电许可。

## 校验公开档案

在本目录核对 [SHA256SUMS](SHA256SUMS)。该文件覆盖除自身以外的归档文件。下面的命令只读取公开文件，不调用模型或 EDA。

```powershell
Get-Content -LiteralPath SHA256SUMS | ForEach-Object {
    $digest, $relative = $_ -split '  ', 2
    $actual = (Get-FileHash -LiteralPath $relative -Algorithm SHA256).Hash
    if ($actual -ne $digest) { throw "文件摘要不符 $relative" }
}
```

公开文件的校验值与私有原件的摘要分别保存。JSONL 中的 `files` 记录原始开始、结束、输出及输入摘要文件的字节数与 SHA-256。缺少的原件不生成摘要。原件仍由本地维护者保留。
