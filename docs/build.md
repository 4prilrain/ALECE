# 从源码运行、测试和打包

[首页](../README.md) · [版本说明](preview.md) · [命令行](cli.md)

用 Windows PowerShell 在仓库根目录运行。无需拉取开发者的运行目录或预先配置密钥。`--check` 只检查资源、启动临时回环服务并检查已安装的示例，不会请求模型或打开 EDA。正常启动请去掉 `--check`。

```powershell
python -X utf8 ALECE.pyw --check
python -X utf8 -m unittest discover -s tests -t .
python -X utf8 -m alece plan-bus examples/i2c.json --out runs/first-bus
```

命令行示例需要新的输出目录。单元测试的历史样本在 `tests/fixtures/`，只保留回归需要的结构化输入和预期结果，不需要访问模型服务。`tests/check_*_live.py` 是另行启用的联机试验，不属于单元测试，使用真实服务时可能计费。

## 可选的回放示例

Windows 包已带六个示例。源码用户可另取 [ALECE-dev17.4.3-examples.zip](https://github.com/4prilrain/ALECE/releases/download/dev17.4.3/ALECE-dev17.4.3-examples.zip)，放在仓库根目录。该包只包含审核过的演示快照，不含工作台历史。用于独立复核的事件顺序保留，机器路径、时间和会话标识已移除或替换，相应摘要已重建。原图纸与检查结论未改。内部的导出文件仅用于离线核对。

```powershell
$examples = '.\ALECE-dev17.4.3-examples.zip'
if ((Get-FileHash $examples -Algorithm SHA256).Hash -ne 'ba87dfed602899570322715da06815eff84cccbcc851bf076f0f2c57f3213dc5') { throw 'Sample checksum mismatch' }
if ((Test-Path runs) -or (Test-Path EXAMPLES.txt)) { throw 'Use a fresh checkout to avoid overwriting data' }
Expand-Archive -LiteralPath $examples -DestinationPath .
python -X utf8 ALECE.pyw --check
```

界面回归还需要 Chrome、Node.js 和 Node 版 Playwright。在解压示例后执行：

```powershell
npm install --no-save --no-package-lock playwright@1.62.1
foreach ($suite in 'workbench','modes','guidance','parts','interface','io','measurement') {
    python -X utf8 -m "tests.check_${suite}_ui"
    if ($LASTEXITCODE) { throw "UI check failed: $suite" }
}
```

## Windows x64 打包

在干净的源码目录中操作。首发使用 CPython 3.12.10 x64、PyInstaller 6.22.3。只需下载上述示例 ZIP，无需预先解压。脚本校验输入摘要，只打包指定的应用资源及示例，不从本地 `runs/` 取文件。已有同名产物时停止。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.22.3
.\.venv\Scripts\python.exe -X utf8 tools/build_windows.py .\ALECE-dev17.4.3-examples.zip
```

产物 `dist/ALECE-dev17.4.3-windows-x64.zip` 在写出前会解压到新目录运行 `ALECE.exe --check`。打包环境和时间会影响二进制摘要；发布页的 `SHA256SUMS.txt` 只对应本次上传的附件。项目源代码许可见 [LICENSE](../LICENSE)，Windows 包另附 Python 运行时和 PyInstaller 许可声明。
