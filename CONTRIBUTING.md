# 参与 ALECE

先查已有 Issue。大改动先说明使用场景、替代方案和验收条件；漏洞请走[安全报告](SECURITY.md)。参与讨论请遵守[行为准则](CODE_OF_CONDUCT.md)。

每个 PR 解决一个问题。修复缺陷请补回归用例，行为变化请同步文档。确认有权按项目许可（AGPL-3.0-only）贡献代码；第三方材料另列来源和许可。使用 AI 时遵守 [AI 政策](AI_POLICY.md)。

在仓库根目录使用 Python 3.11+，按 [CI](.github/workflows/ci.yml) 安装对应版本的 Ruff：

```sh
python -m ruff check .
python -m ruff format --check .
python -m unittest discover -s tests -t .
```

提交前按[隐私说明](PRIVACY.md)脱敏。PR 中列出实际结果和未测项；涉及绘图时区分模拟测试、EDA 重开回读和实板验证。合并流程见[治理规则](GOVERNANCE.md)。

## 开发与验收

从[离线入门](docs/development/README.md)开始。创建 `feature/<主题>` 或 `fix/<主题>` 分支（Codex 使用 `codex/<主题>`），提交标题写清动作和对象，正文说明原因与验证方法。保持 Ruff 检查通过，不以关掉检查代替修复。推送到自己的分支后向 `main` 发起 PR。

器件变更须附原厂手册版本、页码、完整料号、封装和引脚映射；供应商编号须查库核实。新增电路能力至少覆盖正常、拒绝和边界用例，说明 ERC、DRC 与实板验证分别做到哪一步。不得为通过测试跳过检查。中英文入口、命令示例及[变更记录](CHANGELOG.md)与行为变化一起更新。
