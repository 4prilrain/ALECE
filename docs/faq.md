# 常见问题

## 不接模型也能体验吗？

可以。除[离线试算](index.md)外，在源码根目录运行 `python -X utf8 -m showcase filter`。两路初始截止频率均为 159.15 Hz，替换 C1 后仅第一路超差，变为 15915.49 Hz。这个反例检查参数变化，不会生成新板。

## 工作台在本机，需求也只留在本机吗？

不一定。选择远程接口后，需求、补充提示和设计所需的上下文会送到该服务，测试和设计都可能计费。不要把密钥写进需求。需要离线操作时，优先使用不调用模型的命令；使用本机推理时还要确认服务没有转发请求。

## 工程和设置分别放在哪里？

工作台工程通常在程序旁的 `runs/workbench/`，Windows 设置通常在 `%LOCALAPPDATA%\ALECE`。命令行提案则写到 `--out` 指定的位置。升级前关闭工作台并备份工程，新版沿用设置不代表旧工程已经迁移。

## 应该选 .epcb2 还是 .eprj3？

「首板核对」选 `.epcb2`。继续编辑工程时，复制整个 `project` 目录，用专业版打开副本里的 `.eprj3`。单独的索引文件不能代替工程。

## 为什么模型选到了芯片，却没有生成板子？

选型、查库、接线和整板绘制是不同步骤。查看最后完成的步骤和待确认项；若需求涉及交互整机，先对照[支持范围](limitations.md)。不要用更高权限替代缺失的设计依据。

## 如何在本地预览本站？

在源码根目录的独立 Python 虚拟环境中运行：

```powershell
python -m pip install -r tools/docs-requirements.txt
python -m mkdocs build --strict --site-dir build/docs-site
python -m mkdocs serve
```

访问终端显示的本机地址。输出目录仅用于生成站点，构建会清理该目录。普通推送和拉取请求只构建，不发布。维护者如需发布，先将仓库 Pages 来源设为 GitHub Actions，再从默认分支手动运行 Docs 并勾选 `deploy`。
