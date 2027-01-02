# 从源码运行、测试和打包

## 本次绘图与输入改动的验证

[定向检查](ci.md#独立检查输入和绘图边界)使用新建内存数据和独立临时目录，避开历史工程。实测按[实时画板与微调](live-drawing.md)核对目标和目录，从空目录用 DeepSeek 生成新方案。核对器件、每个端点、层数和绘图预览后再确认。在 LCEDA 接管、回读、复查并重开工程，留存每次尝试及中断的本地回执。不要提交工程、密钥或模型原始应答。

**测试工程。未经实物验证，不得用于生产，不作为后续工作的可靠来源。**

## PCB 交付回归

使用[三个真实案例](../README.md#三个真实-pcb-案例)生成独立样本。每次绘图都需要确认。并行运行多个编辑器或同时执行使用写入锁的测试会使结果失真，请逐一运行。测试保留输入、失败、原模型修订、两个独立会话和制造资料。归档内容须留在私有目录。

- `python -X utf8 -m unittest tests.test_pcb_atlas tests.test_pcb_changes tests.test_pcb_plane tests.test_pcb_faces tests.test_sheet_index` 检查逐脚定位、网络变更、孔位、圆弧、翻板和原理图跨页引用。请安装 `delivery` 依赖，以便运行制造图形测试。
- `python -X utf8 -m tests.check_pcb_cross_files <包一.zip> <包二.zip>` 使用原始包旁的 `receipt.json`。在内存副本中分别改变原理图、PCB、BOM、贴装、飞针、制造铜层、孔位和清单，重算外层摘要后仍应拒绝不一致。原件保持只读。
- 安装本机 Chrome 和测试用 Playwright。执行 `node tests/check_pcb_atlas.cjs <新的截图目录> <解压目录>` 检查离线《逐脚对照》中的内外链接、缩放、各层显隐和窄屏显示。解压前按[原回执核对 ZIP](cli.md#核对收到的-pcb-资料)。

## 整机复核回归

用 `python -m unittest tests.test_model_review tests.test_copper_paths tests.test_system_preflight` 检查纯电路、动作表、请求计数和铜层几何。用 `python -m tests.check_model_review_archive` 后接一份或多份本机保存的真实整机设计记录 JSON（含第五版原模型复核回执），验证回执、逐脚表、动作历史和变更检测。后者直接读取含 `model_review_version` 的设计对象，测试只修改内存副本。两条命令均不调用模型。

下列检查使用本机独立重开的工程目录作为参数。请给每次实验分配独立目录。

- `python -m tests.check_observed_review <工程目录>` 校验原理图、焊盘、固件和制造预审，并对副本逐项改变端点、灯位和证据。原始工程保持只读。
- `python -m tests.check_control_runtime <工程目录>` 用本机 GCC 或 Clang 编译项目模板和已核实的动作表，核对消抖、定时、再次触发和同次按键变化。
- `python -m tests.check_sound_runtime <工程目录>` 在本机无声比对按键触发和混音数据。两项运行检查均不执行归档中的任意源码，也不烧录。
- `python -m unittest tests.test_button_events tests.test_user_quantities tests.test_series_inputs` 检查动作顺序、人数与总数、串联输入及相应的拒绝条件。

端到端验收需经授权使用真实模型和独立 EDA 工程，开启相应附加项后再核对 FreeCAD 与固件编译。分别保留失败记录、原始模型输出、修改后的独立版本及真实重开结果。分享时仅导出脱敏的指标和结论。

[首页](../README.md) · [版本说明](preview.md) · [命令行](cli.md)

用 Windows PowerShell 在仓库根目录运行。无需拉取开发者的运行目录或预先配置密钥。`--check` 只检查资源、启动临时回环服务并验证工作台首页，不会请求模型或打开 EDA。正常启动请去掉 `--check`。

```powershell
python -X utf8 ALECE.pyw --check
python -X utf8 -m unittest discover -s tests -t .
python -X utf8 -m alece plan-bus examples/i2c.json --out runs/first-bus
```

命令行示例需要新的输出目录。单元测试的历史样本在 `tests/fixtures/`，只保留回归需要的结构化输入和预期结果，不需要访问模型服务。`tests/check_*_live.py` 是另行启用的联机试验，不属于单元测试，使用真实服务时可能计费。

当前源码的实验性功能测试可运行 `python -m unittest tests.test_optional_outputs tests.test_system_outputs tests.test_electrical tests.test_ground_review`。已安装 Chrome 和 Node Playwright 时，运行 `python -m tests.check_experimental_ui` 检查独立配置、开关联动、取消、保存与重开。该界面测试不调用模型或绘图。

打包包含外壳生成脚本。嘉立创 EDA 专业版、FreeCAD 和 PlatformIO 需单独安装。可在「本机工具」指定路径，也可通过 `ALECE_FREECAD_PYTHON` 和 `ALECE_PLATFORMIO` 指定本机程序。常规模式默认无需后两项。首次编译可能需要下载工具链，详见[数据与隐私](../PRIVACY.md)。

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
