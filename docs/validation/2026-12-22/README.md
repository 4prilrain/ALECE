# 可信器件与整机接线复盘 · 2026-12-22

本轮四类需求共 38 次尝试，记录 169 次模型调用。17 次未取得硬件架构，测试脚本按约定停止；21 次进入整机流程，其中 2 次未走完选型、10 次未通过接线、9 次得到基本连接结构。**21 次均为 `incomplete`，整机交付通过数为 0。** 多次修订中反复运行了失败场景，不是同一版本的成功率测试。收尾代码为 `deae5b8`，没有逐轮源码快照。

## 如何查验

- [逐次记录](runs.json)：按下表的短编号搜索 `run`。`prompts` 为工作台累计输入，promo 按「；补充：」分三轮传入，其他三项各一轮。常规模式调用 `Desk.preview`，取得架构后再调用 `Desk.plan_design`；返回模型为 `deepseek-flash`。未进入整机的记录列出当时的问题主题，不把主题直接认定为失败根因。
- `calls` 含阶段、状态、模型、耗时与用量；`catalog` 是该次保留的查库行，并非全部通过；`diagnostics` 包含中间纠错，`repairs` 是改动脚位，`added` 是追加物料。`issues` 与 `gaps` 保留当时的风险，包括补线前留下的提示，不等于独立复测结论。`sha256` 对应本机存档 `ds-p0-<编号>/` 的原始 JSON。公开版不含本机工程、配置和访问链接。
- [器件核对表](catalog.json)：嘉立创 EDA 专业版只读回读，按型号或 C 编号检索厂商、封装、引脚和焊盘。首批 67 种通过 65 种，另单查 100 Ω 的 C22775 通过。15 个新绑定有 `identity_verified` 结果，其余 `null` 表示不适用。AD7606C-16BSTZ 与 INA226AIDGSR 因脚名差异未放行。原厂手册版本与页码未逐项签核，不能据此认定电气等效。重查命令见[整机设计](../../system-design.md)。

## 最后几次发生了什么

- 鼓机 `msoas44s`：修补 6 个主控脚后记录 45 条网络，仍须验证 I²S、I²C 复用与耳机输出。键盘 `d8b8z9u4` 修补 3 个脚后记录 17 条网络，仍须核查 USB 与时钟。
- 番茄钟 `vslzkxgl`：追加 BOOT0 下拉 R6，但 SW1 信号路径不通过。感光灯 `pdwdb8j0` 停在需求阶段，另轮 `yelwxeo0` 进入接线后按键和 PWM 仍断路。随后补入 C22775，仅单独查库，未重跑完整感光灯。
- 发布工作树复核：701 项单测通过，Ruff 检查、格式和工作台 JS 语法通过。未完成整机绘图、ERC、DRC、固件编译、外壳装配、CAM 或实板验收。下一步优先检查主控复用能力与信号路径，而非放宽准入检查。

## 全部尝试

`timer` 番茄钟，`keys` 三键键盘，`sensor` 感光灯，`promo` 口袋鼓机。横线表示没有相应记录。

| 批次 | 场景 | 编号 | 主控 | 查库行 | 实例 | 网络 | 最远阶段 |
|---|---|---|---|---:|---:|---:|---|
| matrix1 | timer | mha2hu1n | — | — | — | — | 未进入整机 |
| matrix1 | keys | 90uz2rmv | RP2040 | 12 | — | — | 清单未通过 |
| matrix1 | sensor | 7rj46ea6 | — | — | — | — | 未进入整机 |
| matrix2 | keys | j92cdr5n | STM32F103C8T6 | 13 | 33 | — | 接线未通过 |
| matrix2 | timer | s4s2ge8s | — | — | — | — | 未进入整机 |
| matrix2 | sensor | wsglwyjd | — | — | — | — | 未进入整机 |
| matrix2 | promo | njd_4wpa | RP2040 | 16 | 39 | — | 接线未通过 |
| matrix3 | timer | dxhc4rmn | — | — | — | — | 未进入整机 |
| matrix3 | sensor | z3kdhwl2 | — | — | — | — | 未进入整机 |
| matrix3 | keys | a5sf60ld | STM32F103C8T6 | 15 | 29 | 16 | 有连接结构 |
| matrix4 | timer | 7z336_4g | STM32F103C8T6 | 13 | 29 | 15 | 有连接结构 |
| matrix4 | sensor | ok0xdhfd | — | — | — | — | 未进入整机 |
| matrix5 | sensor | mwwk1zj_ | — | — | — | — | 未进入整机 |
| matrix5 | promo | pj9sfrz2 | ESP32-S3-WROOM-1-N16R8 | 16 | 41 | — | 接线未通过 |
| matrix6 | sensor | b11jtw_1 | — | — | — | — | 未进入整机 |
| matrix7 | sensor | n2a3evg8 | STM32F103C8T6 | 15 | 30 | — | 接线未通过 |
| matrix8 | sensor | dn5csi51 | STM32F103C8T6 | 17 | 29 | — | 接线未通过 |
| matrix9 | sensor | jiq_4g2s | — | — | — | — | 未进入整机 |
| matrix9 | keys | h5_8nlvn | RP2040 | — | — | — | 清单未通过 |
| matrix9 | timer | 8m5999n6 | — | — | — | — | 未进入整机 |
| matrix9 | promo | cta6kr96 | STM32F103C8T6 | 15 | 40 | — | 接线未通过 |
| matrix10 | sensor | c2vxedyu | — | — | — | — | 未进入整机 |
| matrix10 | timer | npez9r27 | — | — | — | — | 未进入整机 |
| matrix10 | keys | l07ua00z | STM32F103C8T6 | 13 | 32 | 19 | 有连接结构 |
| matrix11 | sensor | izk0kq29 | STM32F103C8T6 | 15 | 22 | 14 | 有连接结构 |
| matrix11 | timer | 1o5wcdq0 | STM32F103C8T6 | 13 | 24 | 14 | 有连接结构 |
| matrix12 | promo | lddalcyi | — | — | — | — | 未进入整机 |
| matrix12 | keys | j3apa8by | STM32F103C8T6 | 13 | 27 | 18 | 有连接结构 |
| matrix12 | timer | jgm761_3 | — | — | — | — | 未进入整机 |
| matrix12 | sensor | u4m1hvlm | STM32F103C8T6 | 17 | 24 | — | 接线未通过 |
| matrix13 | promo | txzhu93d | RP2040 | 18 | 55 | — | 接线未通过 |
| matrix13 | timer | fysoh5xr | — | — | — | — | 未进入整机 |
| matrix14 | timer | ctbz43yi | ESP32-C3-MINI-1-H4X | 12 | 15 | 11 | 有连接结构 |
| matrix-final | sensor | pdwdb8j0 | — | — | — | — | 未进入整机 |
| matrix-final | keys | d8b8z9u4 | STM32F103C8T6 | 15 | 27 | 17 | 有连接结构 |
| matrix-final | timer | vslzkxgl | STM32F103C8T6 | 14 | 23 | — | 接线未通过 |
| matrix-final | promo | msoas44s | RP2040 | 19 | 48 | 45 | 有连接结构 |
| matrix-sensor-final | sensor | yelwxeo0 | STM32F103C8T6 | 20 | 25 | — | 接线未通过 |
