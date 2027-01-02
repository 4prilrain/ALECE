# CI 与合并检查

在默认分支的保护规则中选择 [CI 工作流](../.github/workflows/ci.yml) 的三个检查名：

- `Offline / Python 3.11`
- `Offline / Python 3.12`
- `Chrome UI and Windows ZIP`

三个任务均在 Windows 上运行。不要按文件路径跳过必需检查。两个 Python 版本均检查公开文件、元件索引、单元测试和入口自检。3.12 另跑 Ruff、局部 mypy 和离线链接检查。桌面任务使用校验过的独立样例和模拟模型，检查浏览器回归及打包自检，不代表真实 EDA 或硬件验证。

## 本地复现新增检查

在仓库根目录使用 Python 3.12 和临时虚拟环境。以下为 PowerShell 示例：

```powershell
python -m pip install mypy==1.18.2 coverage==7.10.7 markdown-it-py==4.3.0
python -m mypy --check-untyped-defs alece/modes.py tools/easyeda_index.py tools/check_links.py
python -m unittest tools.check_links_test
python tools/check_links.py
$env:COVERAGE_FILE = Join-Path $env:TEMP '.coverage-alece'
python -m coverage run --source=alece -m unittest discover -s tests -t .
python -m coverage xml -o "$env:TEMP/coverage.xml"
```

mypy 检查上述文件及其导入，包括无注解函数体。逐步扩大范围，不全局忽略错误。链接检查读取 Git 文件列表和工作区正文；新文件需加入索引才计入。检查根目录及 `docs/` 下 Markdown 的本地路径、图片、常用 HTML 引用和范围内文档的标题锚点。路径区分大小写，不请求远程网址。标题转换只模拟常见写法，不保证与所有渲染器一致。

3.12 单测通过后仅上传 `coverage-python-3.12` 中的 `coverage.xml`，保留 7 天。报告缺失会失败；覆盖率用于观察趋势，不设置未经验证的百分比门槛。不要上传工作区、原始数据库、日志、样例或用户配置。

## 独立检查输入和绘图边界

以下检查使用新建的内存数据或临时目录，不加载历史工程。浏览器检查使用本机 Chrome 和 Playwright，验证工作台显示及导出。脚本模拟不会产生真实 EDA 回读。

```powershell
python -m unittest tests.test_unbounded_inputs tests.test_board_layers tests.test_board_edit tests.test_design_scale tests.test_live_drawing tests.test_test_project_boundaries
python -m unittest tests.test_part_selection tests.test_eda_transport tests.test_study_pages
node tools/check_scripts.cjs
node tests/check_catalog_paging.cjs
node tests/check_layers.cjs
node tests/check_live_guard.cjs
python -m tests.check_limits_ui
python -m tests.check_live_ui
```

## 依赖维护

[Dependabot](../.github/dependabot.yml) 每周检查根目录 Python 清单及 GitHub Actions，每类最多同时打开 3 个版本更新 PR。工作流内直接安装的 pip/npm 版本仍需人工维护。检查上游变更和兼容性，保留 Action 完整提交 SHA、只读权限和禁用凭据持久化；不自动合并，不向 PR 提供密钥。样例更新须独立核对 SHA-256。
