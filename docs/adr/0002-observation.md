# ADR 0002：写入与回读使用独立会话

状态：已采用（根据现有实现补记）。

**背景**：保存应答可能早于落盘。同一会话的内存状态和写入脚本的返回值不足以证明工程可重新打开。

**决定**：[workflow.build](../../alece/workflow.py) 以 `single_writer` 协调写入，关闭写会话后用不同会话读取工程，并将预期身份传给 `observe`。由 Python 检查器对照请求复核，不以脚本成功退出代替验收。[LCEDA.session](../../alece/eda/client.py) 不关闭归属不明的会话。

**代价**：多一次打开工程的成本。临时目录中的协作锁不能阻止外部编辑器改写。操作结果不确定时需人工检查；离线 `audit` 只能复核快照，不能证明当前打开的工程仍一致。回归示例：`tests/test_product.py` 的 `test_bad_reopen_stops_before_firmware`。
