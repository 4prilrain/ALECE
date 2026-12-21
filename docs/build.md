# 从源码运行、测试和打包

[首页](../README.md) · [版本说明](preview.md) · [命令行](cli.md)

用 Windows PowerShell 在仓库根目录运行。无需拉取开发者的运行目录或预先配置密钥。`--check` 只检查资源、启动临时回环服务并验证工作台首页，不会请求模型或打开 EDA。正常启动请去掉 `--check`。

```powershell
python -X utf8 ALECE.pyw --check
python -X utf8 -m unittest discover -s tests -t .
python -X utf8 -m alece plan-bus examples/i2c.json --out runs/first-bus
```

命令行示例需要新的输出目录。单元测试的历史样本在 `tests/fixtures/`，只保留回归需要的结构化输入和预期结果，不需要访问模型服务。`tests/check_*_live.py` 是另行启用的联机试验，不属于单元测试，使用真实服务时可能计费。

## 界面回归

工作台只访问 `runs/workbench` 中的本地版本。UI 回归需要 Chrome、Node.js 和 Node 版 Playwright。仅改版测试使用两份历史工程夹具；请将已校验的旧回放包解压到独立测试目录，并将 `ALECE_TEST_STATIONS` 设为其中的 `runs/station-13a` 路径（含 `v1`、`v2`，见 CI）。不会装到工作台或发行包中。

```powershell
npm install --no-save --no-package-lock playwright@1.62.1
foreach ($suite in 'workbench','modes','preferences','guidance','parts','interface','io','measurement') {
    python -X utf8 -m "tests.check_${suite}_ui"
    if ($LASTEXITCODE) { throw "UI check failed: $suite" }
}
```

## Windows x64 打包

在干净的源码目录中操作。本次使用 CPython 3.12.10 x64、PyInstaller 6.22.3。无需示例 ZIP。脚本只打包指定的应用资源，不从本地 `runs/` 取文件。已有同名产物时停止。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.22.3 pywebview==6.2.1
.\.venv\Scripts\python.exe -m pip install --no-deps gerbonara==1.6.3
.\.venv\Scripts\python.exe -X utf8 tools/build_windows.py
```

产物 `dist/ALECE-dev17.5-windows-x64.zip` 在写出前会解压到新目录运行 `ALECE.exe --check`。打包环境和时间会影响二进制摘要；发布页的 `SHA256SUMS.txt` 只对应本次上传的附件。项目源代码许可见 [LICENSE](../LICENSE)，Windows 包另附 easyeda-agent、Gerbonara、Python 运行时和 PyInstaller 许可声明。打包只使用 Gerbonara 的文件解析模块，不包含其命令行和 Web 服务。串口诊断、固件缓存和高级分析请使用源码版 CLI。

## CI

每次推送、拉取请求或手动运行 [CI](../.github/workflows/ci.yml) 时，在 Windows 上分两条路径检查：

- Python 3.11 和 3.12：检查 Git 索引、运行单元测试（含 I²C 余量和孔径正反例）及无回放包启动自检。3.12 另检查 Python 代码和格式。
- Python 3.12 和 Node 24：解析网页、测试脚本及按宿主方式组合的 EDA 脚本。在临时目录校验历史夹具 SHA-256，运行空白工作台自检、八套 Chrome 回归、打包和解压后的 EXE 自检。仅构建验证，不上传安装包、不发版。

本地按本页步骤复现。在干净的公开 Git 工作树中，另执行：

```powershell
python tools/check_public.py
python tools/easyeda_index.py
python -m pip install ruff==0.17.7
python -m ruff check .
python -m ruff format --check .
node tools/check_scripts.cjs
```

`check_public.py` 只读取 Git 索引中的文件，检查常见私有路径、配置和凭据特征，不输出命中内容。请在暂存后、推送前运行；推送后的 CI 无法阻止首次泄露，也不能代替人工审查。CI 无需模型密钥，不启动 EDA，不证明真实模型、真实绘板或实物功能通过。
