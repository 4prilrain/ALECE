---
name: alece-circuit-design
description: 在 ALECE 中把电子产品需求转为器件候选、接线、原理图和 PCB 初版，按阶段查阅已迁入的 easyeda-agent 设计经验。已有板的几何复核用 alece-layout-review。
---

# 从需求到可复核初版

从 ALECE 根目录工作。下文 `设计包` 是 `third_party/easyeda-agent/skills/easyeda-agent/`，`参考` 是它的 `references/`。先运行 `python -X utf8 -m alece knowledge "关键词"`，优先读取 `primary` 对应的原厂和嘉立创文档、真实器件库。仅 `third_party` 为 `enabled` 且用户未要求仅用官方资料时，才查 `设计包/SKILL.md` 及下表的第三方参考列；否则跳过这些资料和模块目录，直接使用 ALECE 落点。把上游命令视为接口示例，不是本项目的权限或本机已有能力。

| 要做的事 | 查阅参考 | ALECE 落点 |
|---|---|---|
| 明确功能、供电、操作及验证条件 | `design-pre-analysis.md`、`design-flow.md`、`design-decisions.md` | `alece/requirements.py`、`architecture.py`；区分用户明确约束与模型猜测 |
| 选型、替代料、模块复用 | `part-selection.md`、`document-source.md`、`reusable-module-library.md` | `python -X utf8 -m alece knowledge "关键词"`；`alece/parts.py` 与 `eda/lookup.js` 实查库 |
| 原理图和网表 | `schematic.md`、`schematic-layout-conventions.md`、`schematic-wiring.md` | `alece/design_agent.py` 按真实编号组网；`board_study.py` 负责原生初版 |
| 板框、接口、摆放 | `pcb.md`、`pcb-layout-conventions.md`、`auto-layout-sop.md` | `alece/layout_rules.py` 与 `alece-layout-review`；先确认实际放置再布线 |
| 走线、制板检查 | `pcb-routing.md`、`pcb-design-rules.md`、`pcb-config.md` | 比对 `core/graph_route.json` 和 `core/observe.json`，检查供电、地回流和接口，确认当前工艺适用范围 |

- 查 `设计包/library/modules/catalog.json` 的成熟度与 `topologyAsset`。角色不能直接替换为位号；逐项对照输入输出方向、供电域和引脚编号。库身份或引脚不一致时，不要借用另一变体的拓扑。
- 先用低风险、可复核的方案满足明确需求。若增加稳压器、烧录器或外设改变供电或使用方式，应说明取舍；不以删掉用户所需功能换取通过率。
- 用户许可后才进入实际写入。遵守工作台确认机制、单写入锁和独立重开，不自动运行上游脚本，不盲目重放超时写入。交付说明哪些是资料推断、哪些有实际回读、哪些仍要实物验证。
