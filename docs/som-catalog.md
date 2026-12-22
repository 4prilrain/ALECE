# SoM 器件库：首批贴片主控模组

2026-12-22，嘉立创 EDA 专业版只读查询。这里的可信等级是**完整订货身份、符号脚表和封装焊盘回读一致**，不表示库存、可贴装性、射频、驱动或整机已验收。它们不是带 USB 座或稳压器的成品开发板。库与器件优选分开，四项不替换用户的优选列表，也不限制表外选型。

| 厂商订货型号及原厂手册 | 立创编号 | 贴片封装尺寸 mm | 逻辑脚 / 实际焊盘 | USB D− / D+ 物理脚 |
| --- | --- | --- | --- | --- |
| [ESP32-C3-MINI-1-H4X v2.3](https://documentation.espressif.com/esp32-c3-mini-1_datasheet_en.pdf) | C41349510 | 13.2 × 16.6 × 2.4 | 53 / 61 | 26 / 27，仅串口及 JTAG |
| [ESP32-S3-WROOM-1-N16R8 v1.8](https://documentation.espressif.com/esp32-s3-wroom-1_wroom-1u_datasheet_en.pdf) | C2913202 | 18 × 25.5 × 3.1 | 41 / 49 | 13 / 14，支持 OTG |
| [ESP32-WROOM-32E-N4 v2.1](https://documentation.espressif.com/esp32-wroom-32e_esp32-wroom-32ue_datasheet_en.pdf) | C701341 | 18 × 25.5 × 3.1 | 39 / 47 | 无原生 USB |
| [ESP32-C6-WROOM-1-N8 v1.4](https://documentation.espressif.com/esp32-c6-wroom-1_wroom-1u_datasheet_en.pdf) | C5366877 | 18 × 25.5 × 3.1 | 37 / 37 | 13 / 14，仅串口及 JTAG |

四份手册见第 3 页订货表、第 10–12 页引脚图和说明。以实际变体为准，勿套用外置天线版本。C6 的 EDA 地焊盘编号按库保存，不将原厂裸露焊盘号直接当成 EDA 编号。完整映射见[器件库](../alece/som_catalog.py)与[脱敏回读](../tests/som_readback.json)，脚名从 1 顺排。C3 的 49、S3 的 41、32E 的 39 各是一个逻辑 GND 对九个物理焊盘，不能推广为任意重号都通过。

## 怎么复核

- 型号入口（已有绑定会使用指定编号）和直接编号入口各读取一次，四款型号、厂牌、封装、每个引脚和焊盘编号一致。离线复查：`python -m unittest tests.test_som_catalog`。授权后用 `python -m tools.audit_parts --live <新目录>` 在空白会话复查全库；不要上传原始回执。
- 选型及接线使用原厂资料卡；检查 GND、3V3、EN、NC、可识别的 USB 差分网络及 S3 八线 PSRAM 保留脚 28–30。检查网络名称不等于测量电压或验证 USB 信号完整性。天线须按原厂指南检查载板边缘及净空，尺寸不是装配模型。
- 成品板暂缓：ESP32-C3-DevKitM-1、ESP32-S3-DevKitC-1-N8R8 的封装字段为占位符；ESP32-S3-Zero 同名两号且两条记录缺厂牌。未把这些结果作为可装配依据。

## 真实流程记录

DeepSeek Flash，常规模式，三键 USB 快捷键盘。首轮把 `USB_DN` 误判成缺少 D−，修正识别后原始三次脚表均通过此项检查。第二轮重新从用户原话运行，选用 ESP32-S3-WROOM-1-N16R8，清单一次、接线两次；首次固件信号引用有误，自动纠正后得到 24 个器件、16 条网络，USB D−/D+ 分别接 13/14。状态仍为 `incomplete`：烧录进入方式、ESD 器件连接及电源时序等仍待核实。未写入 PCB，未进行 ERC、DRC、固件编译、外壳装配或实物测试。
