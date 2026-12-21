---
name: alece-eda-lookup
description: 在 ALECE 中只读查询器件、引脚、模块拓扑、EDA 操作经验和上游证据，定位迁移的 easyeda-agent 参考资料。适用于能力对照和离线检索，不操作 EDA 工程。
---

从 ALECE 根目录运行 `python -X utf8 -m alece knowledge "关键词"`，例如 `USB-C`、`C701341`、`去耦`。先查 `primary` 中的厂商与嘉立创依据，`--primary-only` 可仅查官方资料。仅当 `third_party` 为 `enabled` 且用户未要求仅用官方资料时，才继续查阅下列第三方快照；否则跳过。查询不代表实时库存。空结果只表示索引无匹配，不能断言不存在。

- 以 `third_party/easyeda-agent/skills/` 为资料根。`easyeda-repo-lookup/SKILL.md` 描述原仓库检索方法。这里只包含三个 Skill，不是上游源码 checkout；不要运行 `repo-root.py` 来寻找 ALECE。
- 定位原始器件和脚表：`easyeda-agent/references/standard-parts.json`、`symbol-pins.json`。以器件键关联，不用近似型号拼接；遇到一号多项、一型号多号，列出冲突，不替用户选定。
- 定位电路块：`easyeda-agent/library/modules/catalog.json`、同目录 `*.topology.json`；区分草稿、拓扑和原理图排版输入。Go CLI 内嵌块库不包含在此快照中。
- 定位排错与接口：在 `easyeda-agent/references/` 搜索 `actions.md`、`beginner-troubleshooting.md`、`examples/index.md`。另查 `alece/eda/` 和相应测试，确认 ALECE 是否实际实现。上游协作 Skill 引用的其他仓库文件需从对应提交另查，不能假定已迁入。
- 答复注明版本、相对路径、证据等级和未覆盖项。仅做查阅，不自动安装工具、调用付费模型、打开或写入 EDA。
