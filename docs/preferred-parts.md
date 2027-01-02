# 器件优选：通用器件的入选依据

默认 17 类、45 项：5 个主控订货型号和 40 个通用型号。每个内置型号唯一对应一个嘉立创 C 号、厂牌和供应商封装。**不以 ALECE 旧工程、布局模板、模拟测试或历史查库结果作为入选证据。**

## 怎样筛选

1. 先按 DIY 常见用途划分角色，比较能满足该角色的具体订货型号。核对立创商城的品牌、型号、封装、商品编号和现货。优先有较大备货、适合常规装配的器件。首批通用料现货均超过 10 万，专用芯片均超过 5 千；第二批的备货见逐项记录。这是采样结果，不是长期承诺或硬性门槛。
2. 按能用于复核的资料种类判断资料是否充足，不把重复转载或搜索条数当作独立证据。同名替代厂牌的外部案例只能参考电路用途，不能沿用另一厂牌的参数。电源、总线和保护器件优先查数据手册、评估板和应用电路；传感器还看驱动、示例和公开板图；阻容和连接器看精确料号的 BOM 及尺寸、额定值。
3. 下表把公开 BOM、作者实物记录与厂商测试分开。**BOM** 只说明项目列出该料号；**实物** 表示作者有实物或演示记录，不保证实装批次与 BOM 完全相同；**板级** 表示有该芯片的成品板资料，不证明使用了相同包装后缀或商城编号。厂商测试说明只适用于对应评估板。均不代表 ALECE 已做实物验证。

## 独立选型与扩库

打开「设置 → 器件优选」，选分类，展开「硬件选型代理」。例如选「传感器」，填入「3.3V 主板用 I2C 本地温度传感器，SOT-563 封装，只需测温。」选型不要求先设计电路。若有未应用的偏好，请先应用。

1. 「按需求选型」先查本机已采纳的相同条件。「扩展本类」跳过复用，只查当前清单外的型号。新选型由所选模型按需提出候选，程序对明确指定的完整订货号逐一核对。候选较多时分批查库，合并后独立复核。停用项和主控形态限制仍生效。
2. 在临时空工程只读查库，核对完整型号、立创编号、厂牌、封装、符号、脚号和焊盘。扩库还核对采购采样、对比型号、原厂资料与应用依据。允许提出表外型号。缺资料、无现货采样支持或脚表冲突时显示原因，不能通过此入口直接加入。
3. 通过资料检查的候选由同一模型在新上下文中复核。它只看原始条件、相关资料和模式偏好，收不到首轮建议理由。选择一项，点「加入优选」或「记住本次选型」，再「应用设置」。不会改写内置清单或已有工程。
4. 相同分类、需求、基础模式、补充提示词和主控形态偏好可跨重启复用一次已采纳的选择。每组条件只保留最近一项，其他条件的记录不会因数量增加而被挤掉。停用时跳过，移除并应用后清除对应记录。订货号、编号、资料或规则变化可能使旧选择失效。复用页提供「重新选型并查库」。
5. 新需求仍会从相关已启用型号中构造偏好，再由整机流程复核功能、供电、脚位和连接。手动添加依旧可用，不能据此获得复核记录。现货仅为静态采样，重新查库只更新原生资料，采购前请另查商城。

### 2027-01-01 候选资料

以下六项有独立[资料清单](../alece/selection_catalog.py)，不增加默认项。编号链接指向当日商城采样页，数量取 `stockNumber`。表中脚号按原生系统库记录，含底部焊盘。完整[逐脚标签、厂牌、备选及两次库存读数](validation/2027-01-01/evidence.csv)和[实测结论](validation/2027-01-01/README.md)可单独核对。

| 完整型号及封装 | 编号与采样件数 | 原厂依据与案例 | 引脚与限制 |
|---|---|---|---|
| TMP102AIDRLR · SOT-563 | [C99269](https://item.szlcsc.com/100482.html) · 26,997 | [TI SBOS397I 第 3 页](https://www.ti.com/lit/ds/symlink/tmp102.pdf#page=3) · [SparkFun 模块示例](https://learn.sparkfun.com/tutorials/tmp102-digital-temperature-sensor-hookup-guide/all) | 1–6 为 SCL、GND、ALERT、ADD0、V+、SDA。芯片供电 1.4–3.6 V，5 V 直供被拦截。 |
| OPT3001DNPR · USON-6-EP (2.1 × 2.1 mm) | [C90462](https://item.szlcsc.com/91649.html) · 30,000 | [TI SBOS681C 第 3、33 页](https://www.ti.com/lit/ds/symlink/opt3001.pdf#page=3) · [TI 评估板](https://www.ti.com/tool/OPT3001EVM) | 1–7 为 VDD、ADDR、GND、SCL、INT、SDA、EP。核对底部焊盘接地与光窗。 |
| INA226AIDGSR · VSSOP-10 | [C49851](https://item.szlcsc.com/50860.html) · 5,068，复查 5,066 | [TI SBOS547C 第 3 页](https://www.ti.com/lit/ds/symlink/ina226.pdf#page=3) · [TI 评估板](https://www.ti.com/tool/INA226EVM) | 1–10 为 A1、A0、Alert、SDA、SCL、VS+、GND、VBUS、VIN−、VIN+。6、9、10 脚手册写 VS、IN−、IN+。名称差异尚未放行。 |
| ESP32-C6-WROOM-1-N8 · SMD (25.5 × 18 mm) | [C5366877](https://item.szlcsc.com/6203223.html) · 1,085 | [Espressif v1.4 第 10–11 页](https://documentation.espressif.com/esp32-c6-wroom-1_wroom-1u_datasheet_en.pdf#page=10) · [DevKitC-1](https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32c6/esp32-c6-devkitc-1/user_guide.html) | 1、28 接地，2 供电，3 使能，22 为 NC，29–37 为底部地焊盘。其余 IO、串口逐脚见上表链接。核对绑带和 USB 串口/JTAG 限制。 |
| TLV1117LV33DCYR · SOT-223 | [C15578](https://item.szlcsc.com/16257.html) · 16,328 | [TI SBVS160C 第 3 页](https://www.ti.com/lit/ds/symlink/tlv1117lv.pdf#page=3) · [TI 评估板](https://www.ti.com/tool/TLV1117LV33EVM-714) | 1 为 ADJ/GND，本固定版本接地。2 输出，3 输入，4 输出散热片。按实际负载复核压差与温升。 |
| TLV75733PDRVR · WSON-6 (2 × 2 mm) | [C2868428](https://item.szlcsc.com/3073105.html) · 0 | [TI SBVS322C 第 3 页及应用电路](https://www.ti.com/lit/ds/symlink/tlv757p.pdf#page=3) | 1–7 为 OUT、NC、GND、EN、NC、IN、EP。商城现货快照为零，暂缓采纳。 |

## 采购快照及案例

2026-12-22（北京时间）读取立创商城商品详情的 `stockNumber`，单位为件；不含在途、合作库存和单独的 SMT 库存。点击编号重新核对。数字仅为文档快照，程序不会把它作为实时库存发送给模型。

### 主控：每个系列一个默认订货版本

先排除原厂不推荐新设计、库身份不完整或封装脚号不能解释的版本。满足需求后，比较同渠道单价、实际备货、近期销售和生态资料；优先常用封装、可复核的原厂参考设计和明确的生命周期。销量和资料覆盖用于判断普及程度，不是故障率或实测可靠性。下列人民币价格是上述商城采样的首档展示值，非采购报价。

| 需求 | 唯一默认型号 | 商城 | 选用理由及边界 |
|---|---|---|---|
| 紧凑联网 | ESP32-C3-MINI-1-H4X | [C41349510](https://item.szlcsc.com/43083447.html) | 4 MB，16.6 × 13.2 mm。¥13.08 / 2,440 件；原厂推荐 H4X，旧 H4、N4 均不推荐新设计；同尺寸旧 H4 本次无现货。比 [WROOM-02-N4](https://item.szlcsc.com/3281215.html) 小，贵 ¥0.57，库中分割地焊盘标识明确。[原厂模组资料](https://documentation.espressif.com/esp32-c3-mini-1_datasheet_en.pdf) |
| 联网、显示与音频 | ESP32-S3-WROOM-1-N16R8 | [C2913202](https://item.szlcsc.com/3198300.html) | 16 MB Flash + 8 MB PSRAM。¥21.80 / 10,511 件；[N8R8](https://item.szlcsc.com/3198299.html) ¥20.98 / 3,584 件；[N8R2](https://item.szlcsc.com/3198302.html) ¥18.49 / 9,691 件。N16R8 近期销售字段 5,909，另两款分别为 939、984。比 N8R8 多 ¥0.82，Flash 容量翻倍。[原厂模组资料](https://documentation.espressif.com/esp32-s3-wroom-1_wroom-1u_datasheet_en.pdf) |
| 通用控制 | STM32F103C8T6 | [C8734](https://item.szlcsc.com/9243.html) | ST，64 KB，LQFP-48；¥5.52 / 37,125 件，近期销售字段 14,801。[ST 引脚与规格](https://www.st.com/resource/en/datasheet/stm32f103c8.pdf) |
| USB 和自定义接口 | RP2040 | [C2040](https://item.szlcsc.com/2392.html) | Raspberry Pi 裸芯片，¥4.43 / 55,714 件；另一同名条目 C2961140 回读无厂牌。计入外部 Flash 和供电等成本，不当成开发板。[原厂资料](https://datasheets.raspberrypi.com/rp2040/rp2040-datasheet.pdf) |
| 低功耗蓝牙 | NRF52840-QIAA-F-R7 | [C3606858](https://www.lcsc.com/product-detail/C3606858.html) | [Nordic 订货表](https://docs.nordicsemi.com/r/bundle/ps_nrf52840/page/ordering_info.html)将旧 QIAA-R 标为不推荐新设计。保留 QIAA 引脚资源，选 AA-F 版本的 7 英寸卷带。厂商 aQFN73，库标 QFN-73(7x7)，实查 74 个焊盘。未取得与上面同口径的国内库存，不能把旧料 C190794 的库存算给新料。 |

**使用规则。** 用户明确指定的完整料号、设计约束和计算值优先。模型可选表外型号或说明理由采用其他版本，不为兼容某个生成器改选主控。停用内置主控系列会阻止自动选用变体；移除仅取消偏好。旧系列名和 `PMBT3906` 自动迁移，重复项保留停用。自定义 C 号只是查询键，不是已验证事实。内置型号直接按编号回查；型号、厂牌或封装冲突就停，不切换同名物料。手动明确输入其他 C 号仍可单独查看。

**回读边界。** 本批 45 个型号均按完整型号经嘉立创 EDA 专业版 CLI 回读。两个 ESP 模组分别在第 49、41 脚出现 9 个同号 GND 焊盘；必须逐个接地，不能按普通一脚一焊盘处理。TLV9002IDR 是多单元符号，身份已核对，但通用接线器暂不自动展开。电阻阻值、电容容量是不同电气需求，不相互合并。离线核对示例：`python -X utf8 -m alece knowledge C3606858 --primary-only`。

### 第一批：基础器件（24 项）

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

### 第二批：开关、模拟、电池、驱动及外设（16 项）

同日（2026-12-22，北京时间）按上述口径采样。下表列出可直接复查的设计资料；商品页可另查对应封装和规格书。**系列案例**只支持这一类器件的应用方式，不能确认后缀、封装或引脚相同。

| 类别 / 作用 | 厂商型号 | 立创商城 | 现货快照 | 可复核的外部资料与边界 |
| --- | --- | --- | ---: | --- |
| MOS 管 · N 沟道 | AO3400A | [C20917](https://item.szlcsc.com/21629.html) | 694,041 | [紫外线检测板 BOM Q2][uv] 与[开关电路 Q2][switch]。按实际栅压核对导通电阻，不能按阈值电压判断完全导通 |
| MOS 管 · P 沟道 | AO3401A（ElecSuper 静芯） | [C5224202](https://item.szlcsc.com/5925711.html) | 67,537 | 原 [AOS C15127](https://item.szlcsc.com/15801.html) 两次原生回读身份不符。静芯 SOT-23-3L，按该厂规格复核栅源电压、导通电阻和体二极管方向；[高边开关案例][switch]不是该厂牌验证 |
| 三极管 · NPN | MMBT3904LT1G | [C81464](https://item.szlcsc.com/82615.html) | 1,005,474 | [TI PMP30440 BOM Q3](https://www.ti.com/lit/df/tidrxv8/tidrxv8.pdf)，对应 onsemi 订货号。小信号用途，需核算基极电流 |
| 三极管 · PNP | PMBT3906,215 | [C8670](https://item.szlcsc.com/9169.html) | 67,927 | [NXP AN10174 图 5 电路与图 6 实测](https://www.nxp.com/docs/en/application-note/AN10174.pdf#page=3) 列出 PMBT3906。商城选 Nexperia，应用电路不证明采购渠道 |
| 双运放 · 低压信号调理 | TLV9002IDR | [C398360](https://item.szlcsc.com/380590.html) | 44,307 | [TI 规格和模型](https://www.ti.com/product/TLV9002)、[温度采样参考设计 §2.2.5](https://www.ti.com/lit/ug/tidueg8a/tidueg8a.pdf#page=7)。适合慢信号，先核对闭环带宽和失调 |
| 双运放 · 通用低功耗 | MCP6002T-I/SN | [C7377](https://item.szlcsc.com/7854.html) | 98,077 | [Microchip 产品资料](https://www.microchip.com/en-us/product/mcp6002)、[mTouch 演示板](https://ww1.microchip.com/downloads/en/DeviceDoc/41407A.pdf#page=28)。轨到轨不代表带载输出无压差 |
| 锂电池 · 单节线性充电 | MCP73831T-2ACI/OT | [C424093](https://item.szlcsc.com/417116.html) | 14,801 | [SparkFun 充电板及原理图](https://www.sparkfun.com/sparkfun-lipo-charger-basic-micro-usb.html)。本型号为 4.2 V 终止电压；需核对电芯、充电电流、温升与独立保护，不能替代电源路径管理 |
| 锂电池 · 充电与升压 | IP5306 | [C181692](https://item.szlcsc.com/193089.html) | 25,802 | [18650 灯电路](https://oshwhub.com/583703056a/ip5306-li-dian-chi-chong-fang-dian-ban)、[M5Stack Basic 板级资料](https://docs.m5stack.com/en/core/Basic)。后者为定制 I²C 版，不能套用寄存器；低功耗设备先验证轻载关断 |
| 电机 · 双 H 桥 | DRV8833PWPR | [C50506](https://item.szlcsc.com/51516.html) | 31,699 | [TI DRV8833EVM 评估板与用户指南](https://www.ti.com/tool/DRV8833EVM)。有刷直流或双极步进；按堵转电流、限流及裸焊盘散热复核 |
| 电机 · 单极步进 | ULN2003ADR | [C7512](https://item.szlcsc.com/7989.html) | 238,673 | [TI 资料](https://www.ti.com/product/ULN2003A)、[喵伴旋转底座电路及实物演示](https://oshwhub.com/esp-college/esp-echoear-base)。七路下拉阵列，注意压降和续流，不能替代双 H 桥 |
| 存储器 · SPI NOR | W25Q128JVSIQ | [C97521](https://item.szlcsc.com/98729.html) | 12,691 | [对应 C97521 的方案板设计](https://oshwhub.com/micespring/w25q128-spi-nor-flash-module)。128 Mbit 即 16 MiB，SOIC-8 宽 208 mil；另核对启动兼容性 |
| 存储器 · I²C EEPROM | AT24C02C-SSHM-T | [C6203](https://item.szlcsc.com/6669.html) | 122,192 | [Microchip 产品资料](https://www.microchip.com/en-us/product/at24c02c)、[微雪 Open429I-C §2.9 读写例程](https://files.waveshare.com/upload/7/73/Open429I-C-HAL-Libraries-UserManual-EN.pdf#page=13)（AT24C02 系列）。容量 256 字节，检查页边界和写入寿命 |
| 显示驱动 · LED 数码管 | TM1638 | [C19187](https://item.szlcsc.com/19892.html) | 9,111 | [TM1638plus 模块接线及示例](https://github.com/gavinlyonsrepo/TM1638plus)。可扫描按键，核对模块段位映射、供电与逻辑电平 |
| 显示驱动 · 段码 LCD | HT1621B | [C7532](https://item.szlcsc.com/8009.html) | 6,972 | [HT1621 系列六位液晶模块及驱动示例](https://github.com/valerionew/ht1621-7-seg)。按具体玻璃核对 COM、SEG、偏压和占空比；两种显示驱动均不是屏模组 |
| 音频 · I²S 扬声器功放 | MAX98357AETE+T | [C910544](https://item.szlcsc.com/978950.html) | 16,066 | [Adafruit 模块原理图及 PCB](https://learn.adafruit.com/adafruit-max98357-i2s-class-d-mono-amp/downloads)、[播放器实物案例](https://learn.adafruit.com/ambient-machine/the-ambient-machine-circuit)。单片单声道，桥接输出负端不能接地 |
| 音频 · 单声道编解码 | ES8311 | [C962342](https://item.szlcsc.com/1044199.html) | 37,197 | [乐鑫 ESP32-S3-Korvo-2 V3.1 板级资料](https://docs.espressif.com/projects/esp-board-manager/en/latest/references/boards/esp32_s3_korvo_2_3.html)。核对时钟、模拟前端及输出负载，驱动扬声器需另配功放 |

[uv]: https://oshwhub.com/course-examples/project_ehneibfk
[switch]: https://oshwhub.com/eda_spkvxhvf/project_wpkftqhv

## 取舍与后续复核

- 同一型号 W25Q128JVSIQ 的 [C113767](https://item.szlcsc.com/115003.html) 本次现货为零，采用 C97521。NPN 比较了 [先科 MMBT3904](https://item.szlcsc.com/85272.html)（61,230 件）与 onsemi C81464，后者备货更多且有完整订货号的厂商参考 BOM。
- [BQ24074RGTR](https://item.szlcsc.com/55331.html) 本次为 3,730 件，未设为通用默认项。有电源路径、多串电池、其他化学体系或特殊终止电压需求时应另行选型，不能用本批充电器件直接代替。偏好匹配只按需求文字初筛，不是电气校验。
- [AP2112K-3.3TRG1](https://item.szlcsc.com/52131.html) 与 [AHT20 该商品](https://item.szlcsc.com/515997.html) 本次商城现货字段为零，不列为默认项。这不代表所有渠道缺货、芯片停产或不能手选。
- 100 nF 比较了同为 0603、50 V 的 [C14663](https://item.szlcsc.com/15331.html)（4,100 件）和 C1591（332,263 件），按本批商城备货优先选后者。商城库存和贴片基础库不是同一指标。若以贴片成本为首要目标，应重新核算。
- 表中电阻为 0603、±1%、100 mW；电容为 0603，必须结合直流偏压、温度、容差及厂商稳定性条件复核有效容量。封装相同不意味着可直接替换。新设计先满足电气、机械与制造要求，再在满足条件的器件中考虑偏好。
- 后续扩充时需记录商品页、采样日期、替代项、资料种类与公开案例。库存只反映单次查询，不能推出长期供货稳定性。工程验证应另行记录板号、版本、测试条件与结果。
