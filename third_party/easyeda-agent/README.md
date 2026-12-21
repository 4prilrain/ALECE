# easyeda-agent Skills · ALECE 第三方资料清单

来源：[zhoushoujianwork/easyeda-agent](https://github.com/zhoushoujianwork/easyeda-agent/tree/add9e801a3351d8d56f85c3bb6a3749bca8f22c3/.agents/skills)，v1.27.0，提交 `add9e801a3351d8d56f85c3bb6a3749bca8f22c3`。

**Copyright (c) 2026 zhoushoujianwork and contributors** · [仓库许可](LICENSE) · [设计包 MIT 许可原文](skills/easyeda-agent/LICENSE)。MIT 允许复制、修改、再分发和商业使用，副本或实质部分须保留版权与许可声明。原仓库中 Apache-2.0 例外 `extension/src/beautify/` 不在导入范围内。ALECE 自有代码保持 AGPL-3.0-only。上游作者没有为 ALECE 提供认证或背书。

## 范围与适配

上游 `.agents/skills/` 中 199 个文件（包括[维护说明](skills/README.md)）迁入本目录 `skills/`。其中 192 个属于设计包，两个协作包各 3 个。上游只有设计包作为独立公开 Skill 发布；另外两套为仓库协作工具。**原文与工作台执行逻辑分离**，不在用户全局安装。原始入口中的命令和指向上游其他目录的相对链接应在原仓库理解，不能在 ALECE 直接照跑。

| 原始入口 | ALECE 项目入口 | 实际用途 |
|---|---|---|
| [easyeda-agent](skills/easyeda-agent/SKILL.md) | [alece-circuit-design](../../.agents/skills/alece-circuit-design/SKILL.md) | 按需查设计、器件、原理图、PCB、工艺知识，与[布局复核](../../.agents/skills/alece-layout-review/SKILL.md)衔接 |
| [easyeda-repo-lookup](skills/easyeda-repo-lookup/SKILL.md) | [alece-eda-lookup](../../.agents/skills/alece-eda-lookup/SKILL.md) | 只读检索，区分上游经验与本项目证据 |
| [easyeda-repo-maintain](skills/easyeda-repo-maintain/SKILL.md) | [alece-eda-maintain](../../.agents/skills/alece-eda-maintain/SKILL.md) | 维护数据、来源与测试，不改变 ALECE 的发布权限 |

上游两个协作包的 `scripts/repo-root.py` 原为指向 `../../../../scripts/agent-repo-root.py` 的软链接。为支持 Windows，存为[同一提交的目标文件](https://github.com/zhoushoujianwork/easyeda-agent/blob/add9e801a3351d8d56f85c3bb6a3749bca8f22c3/scripts/agent-repo-root.py)的普通副本；内容未改。该脚本要求完整上游 checkout，项目适配入口不调用它。除这两处链接展开和文件系统权限差异外，未改写原始 Skill。`ruff.toml` 仅隔离第三方源码的格式化，原文件由独立校验覆盖。

## 来源与设置

「工作台设置 → 常规设置 → 启用第三方资料」默认开启，已有设置缺少该键时同样开启。应用设置后新任务生效，已启动任务使用启动时的选择，历史工程不改写。关闭后工作台选型、接线与命令行查询均不读取第三方索引。安装包内仍保留数据与许可，不等于删除第三方依赖或获得赛事认可。

[官方资料卡](../../alece/primary_sources.py)复用项目已整理的厂商规格书、设计指南、嘉立创技术文档和封装图。离线可读的是要点和引用位置，点击标题联网打开原文。它们不覆盖全部器件，不自动抓取或解析任意 PDF。嘉立创实时查库仍遵守工作模式权限和本地 EDA 连接要求。库身份与引脚以实际回读为准，电气条件以适用的厂商文件为准，存在矛盾时应复核，不让第三方自动裁决。

`alece.references/1` 为 ALECE 的第三方只读索引格式，保留上游版本、修订、许可、条目键和成熟度。新版本重建后先审阅差异，再将生成器输出的摘要更新到 `knowledge.INDEX_SHA256`。可选包损坏或缺失时退回官方资料。CLI 结果 `primary` 为官方资料要点，`third_party` 表示可选来源状态，`supplement` 记录其归属，`parts` 按官方在前排列，`modules` 是第三方参考。若第三方和主资料型号或编号重合，不使用第三方自动选型或接线建议；查询仍可对照来源。

## 软件实际使用哪些内容

从仓库根目录执行：

```powershell
python -X utf8 -m alece knowledge USB-C
python -X utf8 -m alece knowledge C701341 --primary-only
python -X utf8 -m alece knowledge 旋转编码器
python -X utf8 tools/easyeda_index.py
```

- [索引生成器](../../tools/easyeda_index.py) 重算三个 Git 树与许可证、说明文件标识，验证软链接目标内容，再核对[数据索引](../../alece/skills/easyeda-index.json)。加 `--write` 可重建索引。索引由 `standard-parts.json`、`symbol-pins.json`、`library/modules/catalog.json` 和 11 份拓扑派生，包含原 MIT 许可。未打包原始脚本、范例工程、完整 Markdown 指令、CLI、Go 块库、daemon 或连接器。
- [运行时适配器](../../alece/knowledge.py) 支持 160 条器件记录、129 份引脚表与 35 个模块条目的离线查询。上游成熟度为 12 条 `draft`、22 条 `topology_ready` 和 1 条 `compose_ready`，不代表可生成 35 种成品。部分记录无真实料号或有重复，例如 `C2296` 对应两个键，`USBLC6-2SC6` 对应两个编号。保留原始资料供核对，不将这些歧义项作为自动选型提示。
- 模型选型仅补充明确提到、无歧义的完整型号或料号候选，仍须实时查库。接线阶段仅针对 11 份拓扑的主器件，按已核实的料号、型号与完整引脚号/名称映射精确匹配，传递场景及检查点。不会把参考引脚当成实测、强制套用网表或让数据执行命令。界面不展示上游样例。
- Windows ZIP 在程序内含数据索引，根目录附 `LICENSE-easyeda-agent.txt`；Python wheel 在 `dist-info/licenses` 附同一许可。单独分发 Skill、修改版或实质性摘录时同样带上适用的完整许可。比赛材料应区分上游资料、本项目适配、独立验收与实物验证，不将迁移资料列为独创成果。
