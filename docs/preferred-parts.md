# 器件优选：通用器件的入选依据

原有 5 款主控由用户指定，沿用原设置。本页只评估新增的 24 款通用器件。**不以 ALECE 旧工程、布局模板、模拟测试或历史查库结果作为入选证据。**

## 怎样筛选

1. 先按 DIY 常见用途划分角色，比较能满足该角色的具体订货型号。核对立创商城的品牌、型号、封装、商品编号和现货。优先有较大备货、适合常规装配的器件。本批通用料现货均超过 10 万，专用芯片均超过 5 千；这是本次采样结果，不是长期承诺。
2. 按能用于复核的资料种类判断资料是否充足，不把重复转载或搜索条数当作独立证据。每项至少有商品规格和一项外部设计参考。电源、总线和保护器件优先查数据手册、评估板和应用电路；传感器还看驱动、示例和公开板图；阻容和连接器看精确料号的 BOM 及尺寸、额定值。
3. 下表把公开 BOM、作者实物记录与厂商测试分开。**BOM** 只说明项目列出该料号；**实物** 表示作者有实物或演示记录，不保证实装批次与 BOM 完全相同；**板级** 表示有该芯片的成品板资料，不证明使用了相同包装后缀或商城编号。厂商测试说明只适用于对应评估板。均不代表 ALECE 已做实物验证。

## 采购快照及案例

2026-12-22（北京时间）读取立创商城商品详情的 `stockNumber`，单位为件；不含在途、合作库存和单独的 SMT 库存。点击编号重新核对。数字仅为文档快照，程序不会把它作为实时库存发送给模型。

| 类别 / 作用 | 厂商型号 | 立创商城 | 现货快照 | 可复核的外部资料与边界 |
|---|---|---|---:|---|
| 小负载 3.3 V LDO | XC6206P332MR-G | [C5446](https://item.szlcsc.com/5896.html) | 694,643 | [Perdican 开发板 BOM][per]，200 mA 级；不要直接当作无线模组电源 |
| 3.3 V LDO | ME6211C33M5G-N | [C82942](https://item.szlcsc.com/84106.html) | 179,543 | [三合一串口工具实物与 BOM](https://oshwhub.com/32_haozi/chuan-kou-gong-ju)、[STM32L051 开发板](https://oshwhub.com/mrharsh/stm32l051c8t6-he-xin-ban)；500 mA 级仍需核对峰值、压差、热耗散 |
| 同步降压 | TPS54202DDCR | [C191884](https://item.szlcsc.com/218471.html) | 96,355 | [TI 数据手册](https://www.ti.com/product/TPS54202)、[厂商已测试 EVM 与用户指南](https://www.ti.com/tool/TPS54202EVM-716)；芯片输入范围不等同于评估板工作范围 |
| 电阻 330 Ω | 0603WAF3300T5E | [C23138](https://item.szlcsc.com/23865.html) | 1,414,612 | [光耦继电器板，作者标注已验证](https://oshwhub.com/chenpengyu/project_ejaxqyyx) |
| 电阻 1 kΩ | 0603WAF1001T5E | [C21190](https://item.szlcsc.com/21904.html) | 7,275,264 | [小步机器人 BOM 与制作视频][robot] |
| 电阻 4.7 kΩ | 0603WAF4701T5E | [C23162](https://item.szlcsc.com/23889.html) | 10,246,684 | [Perdican BOM][per]、[LED 模块 BOM](https://oshwhub.com/freakstudio/da-gong-lv-dan-deng-zhu-led-mo-kuai) |
| 电阻 5.1 kΩ | 0603WAF5101T5E | [C23186](https://item.szlcsc.com/23913.html) | 7,211,246 | [氛围灯实物与 BOM](https://oshwhub.com/defu_1/defus-april-fools-daydefu)、[Perdican BOM][per] |
| 电阻 10 kΩ | 0603WAF1002T5E | [C25804](https://item.szlcsc.com/26547.html) | 5,044,402 | [小步机器人][robot]、[Perdican BOM][per] |
| 电阻 100 kΩ | 0603WAF1003T5E | [C25803](https://item.szlcsc.com/26546.html) | 8,323,524 | [Perdican BOM][per] |
| 电容 100 nF / 50 V | CL10B104KB8NNNC | [C1591](https://item.szlcsc.com/1943.html) | 332,263 | [小电脑供电模块 BOM](https://oshwhub.com/roboticlib/project_tzqcxewf)、[蓝牙中继 BOM](https://oshwhub.com/mlm520/esphome-bluetooth-relay-based-on) |
| 电容 1 µF / 16 V | CL10A105KO8NNNC | [C1592](https://item.szlcsc.com/1944.html) | 6,051,788 | [小步机器人 BOM 与制作视频][robot] |
| 电容 4.7 µF / 10 V | CL10A475KP8NNNC | [C1705](https://item.szlcsc.com/2057.html) | 557,016 | [音频混合电路 BOM](https://oshwhub.com/zengxianhui/mic-yun-fang) |
| 电容 10 µF / 10 V | CL10A106KP8NNNC | [C19702](https://item.szlcsc.com/20411.html) | 1,200,000 | [手持计数器实物与 BOM](https://oshwhub.com/lltt/project_cijwnhyp)、[语音扩展坞 BOM](https://oshwhub.com/q508/project_rkyojdzb) |
| 1×4 排针 | PZ254V-11-04P | [C2691448](https://item.szlcsc.com/2801085.html) | 769,755 | [Perdican 调试口 BOM][per]；同型号另有 [C492403](https://item.szlcsc.com/502959.html)，核对针长和机械图，不自动替换 |
| USB-C 母座 | TYPE-C-31-M-12 | [C165948](https://item.szlcsc.com/177331.html) | 183,142 | [实训焊接与实物][usb]、[调试终端实物](https://oshwhub.com/lmy0312/spark-plan-protoblade-debugging-)；确认脚位、固定孔和板边位置 |
| 轻触开关 | TS-1187A-B-A-B | [C318884](https://item.szlcsc.com/299976.html) | 356,687 | [树莓派 OCR 实物与作者按键料号勘误](https://oshwhub.com/yifan0131/RaspberryPiOCR)；注意按键帽高度 |
| 红色 LED | KT-0603R | [C2286](https://item.szlcsc.com/2659.html) | 6,783,957 | [Perdican BOM][per]；按实际供电和电流计算限流电阻 |
| 温湿度与气压 | BME280 | [C92489](https://item.szlcsc.com/93682.html) | 9,018 | [Adafruit 成品板、手册、驱动及原理图](https://learn.adafruit.com/adafruit-bme280-humidity-barometric-pressure-temperature-sensor-breakout/downloads) |
| 环境光 | BH1750FVI-TR | [C78960](https://item.szlcsc.com/80097.html) | 15,974 | [Adafruit 板级原理图](https://learn.adafruit.com/assets/92716)、[CircuitPython 驱动及示例](https://github.com/adafruit/Adafruit_CircuitPython_BH1750) |
| 六轴 IMU | LSM6DS3TR-C | [C967633](https://item.szlcsc.com/1054343.html) | 8,031 | [成品板、驱动与读数示例](https://learn.adafruit.com/adafruit-lsm6ds3tr-c-6-dof-accel-gyro-imu?view=all)、[Feather Sense Rev C](https://learn.adafruit.com/adafruit-feather-sense/downloads) |
| USB 转 UART | CH340C | [C84681](https://item.szlcsc.com/85852.html) | 53,562 | [ESP-TOOL 实物及演示](https://oshwhub.com/CYIIOT/esp-ji-lie-zi-dong-xia-zai-gong-ju)、[ESP32 教学板 BOM 与固件](https://oshwhub.com/course-examples/dan-pian-ji-esp32-zui-xiao-xi-tong-ban-xiang-mu) |
| 经典 CAN | SN65HVD230DR | [C12084](https://item.szlcsc.com/12661.html) | 6,644 | [TI 手册](https://www.ti.com/product/SN65HVD230)、[微雪板级原理图](https://files.waveshare.com/upload/c/c5/SN65HVD230-CAN-Board-Schematic.pdf)；不是 CAN 控制器 |
| 半双工 RS-485 | SP3485EN-L/TR | [C8963](https://item.szlcsc.com/9482.html) | 195,137 | 商城关联的 [STM32 工控板设计](https://oshwhub.com/cqzww/iot-ai)，只作应用参考；核对使能、终端、偏置及隔离需求 |
| USB 静电保护 | USBLC6-2SC6 | [C7519](https://item.szlcsc.com/7996.html) | 35,035 | [ST NUCLEO-H533RE 原理图第 7 页 U17](https://www.st.com/resource/en/schematic_pack/mb1814-h533re-c02-schematic.pdf#page=7)、[X-NUCLEO-CCA02M1 的 U1](https://www.st.com/resource/en/schematic_pack/x-nucleo-cca02m1_schematic.pdf)；不等于通过 ESD 测试 |

[per]: https://github.com/Gabouin/perdican#bill-of-materials
[robot]: https://oshwhub.com/eda_cprquqpow/xiao-bu-ji-qi-ren
[usb]: https://oshwhub.com/article/esp32-minimum-system-board-project-changchunguanghuaxueyuan

## 取舍与后续复核

- [AP2112K-3.3TRG1](https://item.szlcsc.com/52131.html) 与 [AHT20 该商品](https://item.szlcsc.com/515997.html) 本次商城现货字段为零，不列为默认项。这不代表所有渠道缺货、芯片停产或不能手选。
- 100 nF 比较了同为 0603、50 V 的 [C14663](https://item.szlcsc.com/15331.html)（4,100 件）和 C1591（332,263 件），按本批商城备货优先选后者。商城库存和贴片基础库不是同一指标。若以贴片成本为首要目标，应重新核算。
- 表中电阻为 0603、±1%、100 mW；电容为 0603，必须结合直流偏压、温度、容差及厂商稳定性条件复核有效容量。封装相同不意味着可直接替换。新设计先满足电气、机械与制造要求，再在满足条件的器件中考虑偏好。
- 后续扩充时需记录商品页、采样日期、替代项、资料种类与公开案例。库存只反映单次查询，不能推出长期供货稳定性。工程验证应另行记录板号、版本、测试条件与结果。
