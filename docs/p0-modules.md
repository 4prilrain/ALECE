# 第二批 P0：核心板与独立装配模块

首批[贴片主控库](som-catalog.md)保留 C3、S3、C6。ESP32-WROOM-32E-N4 不再参与首批候选或裸片回退评审；仍可手动检索，历史天线资料与旧工程复核独立保留。

## 查库等级：身份和逻辑接口

2026-12-23 UTC 在空白嘉立创 EDA 专业版会话实查。以下是物料绑定，不是库存承诺、焊接认证或物理装配结论。

| 物料 | 嘉立创编号 | 核验范围 |
| --- | --- | --- |
| [LCKFB-LSPI-SkyStar-STM32F407VET6-LITE](https://wiki.lckfb.com/zh-hans/tkx/tkx-stm32f407vxt6/) | C22370035 | 立创天空星青春版，80 脚、80 焊盘 |
| [LCKFB-LSPI-SkyStar-GD32F407VET6-LITE](https://wiki.lckfb.com/zh-hans/tkx/tkx-gd32f407vet6/) | C20607214 | 立创天空星青春版，80 脚、80 焊盘 |
| [金升阳 K7803-1000R3](https://www.lcsc.com/product-detail/C111278.html) | C111278 | SIP 11.5 × 9 mm；Vin、GND、+Vo；3.3 V 降压，非充电模块。不能凭同名替换其他厂牌。 |
| 兴飞 PZ254V-11-02P / 07P / 08P | C492401 / C492406 / C492407 | 2.54 mm 直插排针，按 1 至 2 / 7 / 8 编号 |

天空星的封装名称是占位符 `-`。仅整机逻辑底稿按精确型号、厂牌、料号、符号与封装标识、全部逻辑脚名和焊盘号交叉检查。不推断排母尺寸、朝向或引脚电流。不得把 STM32 与 GD32 的固件、复用功能互换。板载下载、实际供电方向、安装高度以及与外壳的干涉仍待验证。

[逐脚映射与校验](../alece/board_modules.py) · [公开器件字段回读](../tests/board_readback.json) · [载板物料锁定](../alece/trusted_parts.py)。使用 `python -m unittest tests.test_board_modules tests.test_som_catalog` 离线复查。

## 采购范围与独立装配

按用途先找立创渠道的模块，再评估板载电路。单款缺货、查库失败、封装缺失或模型判断都不证明同用途产品买不到。如确需外购，须另行记录用途、硬性约束、商城检索依据与同用途替代不可行的原因，经人工审核后再入库。当前没有批准的外购例外。用户明确自备的机械附件仍单独处理。

下表只有微雪 LCD（C359940）进入自动候选；料号已回读，不代表现货。BOB-21250、微雪 OLED (C)、DFR0559 仅保留原厂资料及历史线束复核，不据此断言立创不销售。

独立装配板不计作嘉立创已贴装器件。下表的连接器顺序是 ALECE 载板端约定，不是模块的原厂脚号。两项 `WAVESHARE-` 名称为内部检索键，不是订货号。须核对实物版本、电平、方向、插头、装配空间及电流能力。采用后单独导出 `external_ports`，缺少排针、信号、线序或装配说明会阻止结构通过。

| 模块 | 载板端 | 限制 |
| --- | --- | --- |
| [SparkFun BOB-21250 WM8960](https://learn.sparkfun.com/tutorials/audio-codec-breakout---wm8960-hookup-guide/all) | 8P，GND、5V、3V3、SCL、SDA、BCLK、LRCLK、DOUT | 仅播放，模拟与数字电源分供，需另购耳机线束。 |
| [微雪 1.8inch LCD Module](https://www.waveshare.com/wiki/1.8inch_LCD_Module) | 8P，3V3、GND、DIN、CLK、CS、DC、RST、BL | C359940 多次回读脚表一致，但封装名称缺失，仅作为外接 TFT。 |
| [微雪 0.96inch OLED Module (C)](https://www.waveshare.com/wiki/0.96inch_OLED_Module_(C)) | 7P，3V3、GND、MOSI、CLK、CS、DC、RST | 仅按四线 SPI 规划，实物跳线、线序及版本待核。 |
| [DFRobot DFR0559](https://wiki.dfrobot.com/dfr0559/) | 2P，5V、GND | 只使用稳压输出。电芯与充电输入留在外购板；不自动批准电池、保护、热设计或多电源并联。 |

[WM8960 原理图 v1.0，第 1 页](https://cdn.sparkfun.com/assets/d/5/f/c/f/Stereo_Audio_Codec_Breakout_WM8960_v10_Schematic.pdf)：载板 1–8 分别接 J4 的 1、4、8、10、9、15、14、13。无电容耳机模式下，另购绝缘 TRS 面板座直连 J5：8 为左、6 为右、7 为 OUT3 参考端。OUT3 不是地，不接机壳、接地音响或通用线路输出。未验证固件配置、时钟或实物音频性能。

## 回归记录

旧策略（仅供复盘）：真实 DeepSeek Flash 以宣传片原话选型。第一轮只给出芯片名，未落实外购板；第二轮识别 BOB-21250 并查得 8P 载板排针，但重复加入了载板耳机座。增加线束约束后，使用真实选型底稿重跑 BOM 与接线，得到 35 个器件、21 条网络；人工复盘发现 R12、R13 各有一端被标 NC，故不接受该结果为通过，并新增两端器件断线检查。未进行 PCB 绘制、ERC、DRC、固件编译、FreeCAD 装配或实板测试。

最后一次分阶段复测：模型先把外购件误列为贴片件，自动重选后通过接口选料检查；首轮接线缺少 I2C_SCL 信号绑定，修订后外购音频接口通过逻辑检查，但 SW3、SW4 缺少主控信号路径，达到本轮请求上限，保持 `incomplete`。

## 立创渠道优先回归（2026-12-23 UTC）

仅使用宣传片三句原话，DeepSeek Flash 选择 ESP32-C3-MINI-1-H4X（C41349510）及板载 ES8388（C365736）。18 种物料均有立创料号回读，未采用外购功能板。三次接线后仍有单端网络 `I2S_DSDIN:R13.1`，保持 `incomplete`。未确认实时库存、贴装或电气可行性，未生成可下单整机。
