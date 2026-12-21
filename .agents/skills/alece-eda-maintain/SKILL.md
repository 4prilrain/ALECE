---
name: alece-eda-maintain
description: 维护 ALECE 中的 easyeda-agent Skill 快照、数据索引、许可证与 EDA 知识适配，或将设计经验转为可回归的工程规则。不是上游仓库的发布或提交授权。
---

从 ALECE 根目录读取 `third_party/easyeda-agent/README.md` 和 `skills/easyeda-repo-maintain/SKILL.md`（后一个相对第三方目录）。区分上游操作约定与 ALECE 的实际工具链。不要为正常 ALECE 修改运行上游安装器或仓库定位脚本。

1. 普通改进落在 `alece/knowledge.py`、工程规则、项目级 Skill 或测试，不在第三方快照内直接改写。先保留一个会失败的最小用例，明确真实测量和模型建议的分界。
2. 仅当需要同步版本时，在独立临时目录取同一提交下的三套 Skill 和许可。复核上游目录、版权、例外路径、脚本、外链、软链接与新增数据的来源。对照 `tools/easyeda_index.py` 更新提交号、Git 树、文件模式、授权文本与两个链接目标记录。不要把未经审阅的可执行文件加入启动流程。
3. 比对标准件冲突、模块成熟度、主器件角色、料号和完整引脚图。仅确认新输入可信后运行 `python -X utf8 tools/easyeda_index.py --write`。审阅差异后同步 `alece/knowledge.py` 的 `INDEX_SHA256`。勿直接改生成的 JSON。检查原文与派生数据是否保留了许可。
4. 执行 `python -X utf8 tools/easyeda_index.py`、`python -X utf8 -m unittest tests.test_knowledge tests.test_layout_rules`、`python -X utf8 ALECE.pyw --check`。分发变更另查 Windows ZIP 和 wheel 中的 MIT 许可及索引，不能混入上游范例、脚本或本地项目。
5. 报告快照与适配层的差异，区分离线测试、现场 EDA 回读和实物验证。未获明确要求时不推送、不发版。
