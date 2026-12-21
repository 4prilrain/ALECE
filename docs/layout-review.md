# 当 DRC 为零，天线却压在底板上

两份旧 ESP32 最小系统初版都通过了宿主 DRC，且飞线为零。一份用 `module-1`，另一份走默认网格。两者都没有验证模组天线下方是否有底板。现在原生初版由器件身份触发布局检查，工作台不再根据模板名称推断天线是否合格。旧版只读复算，不覆盖原件。

![同一份 8 器件设计：左为历史反例，右为按新规则重建的 PCB](readme/wroom-layout-comparison.png)

紫线是板框，左侧黄色矩形是模组天线端。图像来自嘉立创 EDA 专业版的实际导出，左旧右新；结论来自回读数据，而非图片识别。

## 尺寸与边界

- 仅核实 `ESP32-WROOM-32E-N4` / `C701341` / `SMD,25.5x18mm`，顶层、0°、天线朝左，板框是从 `(0,0)` 起的矩形。未核实的 ESP32 WROOM、WROVER、MINI 系列组合不按普通网格放置。外置天线型号不能沿用这套尺寸。
- [乐鑫布局指南：模组在底板上的位置](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32/pcb-layout-design.html#placement-of-esp32-modules-on-base-board)优先建议天线伸出底板。厂商还描述了无法伸出时的净空方案，本规则不验证该替代方案，也不把它判为通过。
- [乐鑫模组规格书 v2.1 图 13](https://documentation.espressif.com/esp32-wroom-32e_esp32-wroom-32ue_datasheet_en.pdf#page=43)：端部到 1、38 脚中心 7.49 mm，天线区长 6.19 mm。按嘉立创库的实际方向，`伸出量 = 7.49 − max(x1, x38)`，`天线内缘距板边 = 伸出量 − 6.19`。原点并非模组外形中心。实测坐标以 mil 乘 0.0254 换算为 mm。
- ALECE 额外要求焊盘外包矩形距板边、安装孔均至少 0.30 mm，100 nF 电容与模组 3V3 脚的同网焊盘中心距不超过 4 mm。这些是项目筛查值，不是乐鑫或板厂的通用工艺规格。未接线的单封装研究不核对去耦。

## 回读记录

复用旧设计的两份器件和接线决定，不请求模型。通过嘉立创 EDA 专业版 4.1.128 新建、实际放置、布线、保存，结束写会话，另开读会话。两次测量一致：天线伸出 6.492 mm，内缘距板边 0.302 mm；焊盘到板边最小 0.523 mm，到安装孔最小 2.348 mm；去耦焊盘中心距 3.500 mm。数值是名义几何推算，未扣除实际加工和装配公差。

| 原始路径 | 器件 | 新板尺寸 | 走线 / 过孔 | 飞线 / DRC | ERC 未接脚提示 |
|---|---:|---|---|---|---|
| `module-1` | 8 | 48 × 46 mm | 128 / 18 | 0 / 0 | 1 组，27 脚 |
| 默认网格 | 7 | 48 × 46 mm | 96 / 13 | 0 / 0 | 2 组，共 32 脚 |

两份均为评审稿，`manufacturing: false`。未验证电源完整性、地回流、实际天线效率、外壳干涉、下载和上电。未接脚要按用途逐项判定，不自动忽略。两次回放不能说明任意新需求的成功率。

## 维护与来源

参考 [easyeda-agent 的工作流](https://github.com/zhoushoujianwork/easyeda-agent/blob/main/.agents/skills/easyeda-agent/SKILL.md)和[布局检查顺序](https://github.com/zhoushoujianwork/easyeda-agent/blob/main/.agents/skills/easyeda-agent/references/pcb-layout.md)：按器件和阶段加载约束，先检查布局再布线，回读不完整不报成功。布局规则独立实现；后续单独[引入了 MIT 许可的 Skill 资料](../third_party/easyeda-agent/README.md)，未引入上游 CLI 或守护进程。ALECE 的[项目级复核 Skill](../.agents/skills/alece-layout-review/SKILL.md)用于维护和离线复核；工作台实际执行的是 Python 规则，不依赖助手阅读说明。

`core/compose.json` 记录布线前实测，`core/observe.json` 保存独立重开后的原始事实，`study.json` 的 `summary.layout_checks` 保存两阶段测量。`routing_complete` 只有宿主报告 `completed` 且 `partial` 明确为布尔 `false` 时为真。使用 `python -X utf8 -m unittest tests.test_layout_rules` 可离线复核反例，不需要内置工程。
