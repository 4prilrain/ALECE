# ADR 0003：按已选硬件匹配执行器

状态：已采用（根据现有实现补记）。

**背景**：能查到某个控制器，不代表已有对应引脚映射、机械布局和固件实现。自动换成已支持型号会改变用户确认的设计。

**决定**：[product.decide](../../alece/product.py) 委托硬件选型；`adapter` 只匹配，不重新选型。预览、任务启动和整机构建分别检查可执行性。历史工程复核不是重新开放退役型号的理由。

**代价**：选型覆盖面可以大于整机生成范围。没有匹配项时保留方案，不能承诺整机交付。新增实现必须覆盖[执行器契约](../development/extensions.md)，并保留 `tests/test_product.py` 中 `test_retired_and_unbound_tickets_stop_before_lookup` 的拒绝行为。
