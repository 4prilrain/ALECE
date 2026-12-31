# ALECE 命令行 · 提案、构建与复核

[返回项目首页](../README.md) · [English](cli.en.md)

在仓库根目录打开 PowerShell，使用 Python 3.11+。本指南演示按键板和 I²C 分线板两条命令行流程。其他电路的交互设计请使用[工作台](../README.md#快速开始)。

每次预览都要指定一个新目录。下面用 `runs/keys` 保存按键板，用 `runs/bus` 保存 I²C 板。如果已经按首页做了离线体验，构建和复核时改用 `runs/readme-i2c`。文末的错接修订实验只适用于按键板。

## 核对收到的 PCB 资料

从[三个真实案例](../README.md#三个真实-pcb-案例)中任选一份已通过核对的结果。安装 `python -m pip install -e ".[delivery]"`，在同一个 PowerShell 窗口中沿用 `$base`。以下例子从生成时的原始记录取摘要。接收他人资料时请从原工作台另取可信摘要，不能用收到的 ZIP 重新计算一个值代替原始回执。

```powershell
$case = Join-Path $base "timer"
$receipt = Get-Content -LiteralPath "$case/result.json" -Raw -Encoding UTF8 | ConvertFrom-Json
$zip = Join-Path $case $receipt.package
python -X utf8 -m alece check-pcb-package $zip --sha256 $receipt.sha256
python -X utf8 -m alece reopen-pcb-package $zip --sha256 $receipt.sha256 --out "$base/reopen-timer"
```

第一条核验命令只在内存中核对包内记录，预期为 `verified`。第二条仅用于可信工程，需要本机嘉立创 EDA 专业版。它把原生工程复制到一个全新目录，调用独立会话重新打开。核对图页、逐脚网络、焊盘、板框、叠层、走线、过孔、地铜、ERC、DRC 和飞线，关闭后确认原生文件未被改写。查看 `reopen.json` 中的 `status=review`、`drc=0`、`ratlines=0` 和 `erc_floating`。两种核验都不调用模型，不改变下单状态。

### 另建可编辑的 LCEDA 工程

在作者工作台点「新建编辑副本」。收到其他人的工程时，先用独立回执核对资料包，再从重开记录点「新建编辑副本」。用命令行时可以直接从可信 ZIP 和独立摘要提取原生工程。

```powershell
python -X utf8 -m alece copy-pcb-project $zip --sha256 $receipt.sha256 --out "$base/edit-timer"
$note = Get-Content -LiteralPath "$base/edit-timer/source.json" -Raw -Encoding UTF8 | ConvertFrom-Json
Join-Path "$base/edit-timer" $note.entry
```

最后一行显示工程入口。用嘉立创 EDA 专业版打开该 `.eprj3`，移动时保留整个 `project` 目录。已有目录不会被覆盖。创建副本仅在本机提取原生文件并核对图页、PCB、拼板与文件摘要，不启动编辑器或模型。`source.json` 保留原版回执和文件清单，`checked_after_edits=false` 表明后续编辑没有经过核验。改过板子后应重新做 ERC、DRC 和制造文件检查。

### 离线查阅资料

另行完整解压原始 ZIP，打开《先读我.html》。独占大器件图页带接线索引，P 后的数字表示页码。编辑电路后须重新核对索引。

1. 在离线《逐脚对照》里选操作键、网络或验收项，核对物理脚、实际焊盘和原理图页。「模型复核」可回看改线前后的网络、补件与换料。
2. 放大所选区域，取消顶层或底层以便单看另一面。「翻到底面」保留所选层和比例，X 轴改向左，孔号仍正向显示。H1 至 H4 的尺寸在《先读我》中。铜焊盘、阻焊和锡膏来自制造图，成孔和槽孔来自钻孔表，走线与地铜来自原生板。第 16 版资料包还可显示顶层位号和维护键文字，底视时文字呈镜像。图中省略封装线框。
3. 选「USB」，点一条数据线，核对下方实铜、孔边及铺铜边界余量。覆盖全线宽仍需检查实际回流和阻抗。早期资料包按原版核对，缺少某项数据时不能推断该项已通过。
4. 在「用料」中先核对单板用量，再按位号核对表贴候选和贴装坐标。混合封装与插件的装配方式须另审。表贴候选数量不代表库存、代贴资格或已确认的工厂旋转角。

回到生成工程的工作台，点「打开逐脚对照」。在「器件」里输入位号或立创料号，在「网络」里查网名。点「验收项」查看用户原话、验收方法与本版实接端点。原模型的判断保留了当时尚未修复的问题。核对当前状态时，请同时查看实际修订和改版尺寸。用「上一步」或 Alt + 左方向键返回。上述核对不调用模型，不重新绘图。

### 比较两份工程

工作台对已支持的 PCB 可用「修改板子尺寸」另建独立版本。核对预览并确认后选择「和上一版对照」。也可以对任意两份受支持且来源可信的资料运行以下命令。第二份的 ZIP 路径和独立回执从对应工作台取得。

只改板厚时，验证除介质厚度外的 PCB 文件内容保持不变。改宽或高时，先保留原理图、拼板、原生器件及焊盘网络关联，逐个核对封装内焊盘和过孔，再重新布局、绘制板框、布线、铺铜与检查丝印。尺寸改版不替换器件，也不改变功能。需要改变电路时，从原需求继续设计。

```powershell
$nextZip = Read-Host "另一份 PCB 资料包的完整路径"
$nextHash = Read-Host "另一份原始回执的 SHA-256"
python -X utf8 -m alece compare-pcb-packages $zip $nextZip --before-sha256 $receipt.sha256 --after-sha256 $nextHash --out "$base/difference"
```

打开新目录中的 `index.html`，核对图页、器件、封装、未接脚、网络改名、端点增减、摆放、安装孔及走线。完整数据在 `changes.json`。当两版均有丝印证据时，还会核对顶层文字、笔画与位置。若任一版缺少证据，`lettering` 为 `null`，表示无法比较。板厚仅考虑支持的明确标称值。两版都须分别核验通过，不能从外观相同推定接线或功能等价。

## 环境诊断

当前源码版：从仓库根目录运行 `python -X utf8 -m alece health`，或追加 `--json` 获取 `alece.health/1` 报告。图形入口在「设置 → 本机工具 → 环境诊断」。更改路径后请先应用设置。

- 检查在 `runs/workbench` 和设置目录创建并删除临时文件的能力；如果目录不存在，会创建目录。损坏的设置不会被重写，此时先备份并修复，再检查模型和工具。
- 图形界面检查当前选中的已有连接；CLI 检查“下次启动沿用”的连接。仅检查配置，不解密密钥或请求服务。如需确认连通性，请另点「测试连接」，可能计费。
- 只对已应用或自动找到的 EDA 调用 `--help`，检查 `open`、`session`、`invoke` 三项命令，超时 8 秒。未验证登录、器件库或实际绘图。FreeCAD 仅检查 STEP 工具文件，缺失不阻塞基础诊断。
- 退出码 `0`：基础项正常；`1`：至少一项待处理；`2`：参数或执行错误。报告不包含路径、接口地址、密钥或原始命令输出。它不是工程验收报告。

## 生成提案

### 按键板 · 需要模型

`plan` 是 `ask` 的别名，请显式指定 `--provider deepseek`。这一步不启动 EDA，但会向所选模型发送需求，可能计费。

```powershell
python -m alece plan '四键控制台，从左到右是撤销、重做、播放暂停、静音。' --provider deepseek --out runs/keys
```

```text
4 键输入子板 · 84 × 34 mm · 17 个器件
J1.1 接 3.3 V，J1.2 接地。按下有效低电平。主控、USB、固件不在本次范围。
从左第 1 键：撤销 → J1.3
从左第 2 键：重做 → J1.4
从左第 3 键：播放暂停 → J1.5
从左第 4 键：静音 → J1.6
```

以上是成功预览的示例。模型理解通过核对后，`runs/keys/` 里才会有设计提案，此时还没创建 EDA 工程。这个命令只处理[支持的按键动作](../alece/panel.py)。换个方案时，请用新的输出目录。

### 交互式提问

想用自己的说法描述按键，可以用 `ask`。模型负责理解需求和追问，本地程序生成提案。模型不能直接写入工程，也不能给自己的结果判定通过。

```powershell
python -m alece ask '把复制放左手边，粘贴放右手边，做成两个按钮。' --provider deepseek --interactive
```

如需使用其他兼容服务，请在工作台的「设置 → 模型接入 → 添加模型」中配置。**需求会发给所选服务，可能产生费用。** 在命令行中按隐藏提示输入密钥，不要把密钥写进需求、命令或工程文件。

运行 `agent-check` 时，请用 `--fault`、`--clean`、`--blocked` 分别指定同一设计的单点错接、正确接线和多点错接快照目录，并显式选择 `--provider deepseek`。

### I²C 分线板 · 可离线运行

```powershell
python -m alece plan-bus examples/i2c.json --out runs/bus
```

[双口示例](../examples/i2c.json)给主控设了 100 mA 的供电预算。两个外设声明的峰值分别是 40 和 10 mA，所以预览显示还剩 **50 mA**。这些是示例输入，不是实测值。想再接光照传感器，可用[三口示例](../examples/i2c-three.json)。

本分线板所有排针均为 `1: 3V3`、`2: GND`、`3: SCL`、`4: SDA`。测量小板的外接读数口则是 `3: SDA`、`4: SCL`，请按信号名逐脚核对，不要按位置直插。主控侧须提供 3.3 V 和上拉；板上不含主控、外设或稳压器。构建和复核时使用 `runs/bus`。

## 确认后生成工程

需要 Windows 上的嘉立创 EDA 专业版，能运行 `lceda-pro.exe`、读取系统器件库并使用自动布线。已验证环境为 Python 3.12.10、EDA 4.1.128.eafc08c8 在线模式。

核对尺寸、器件和引脚后，**复制并执行预览最后一行的完整命令**。命令中的 `--approve` 确认码对应本次提案。`python -m alece build` 在新目录创建本地 `.eprj3` 工程，保存后用另一个会话重开检查，不创建云工程。

## 查看结果

以按键板为例，打开 `runs/keys/report.json` 看逐脚对照和差异。想继续编辑，请先复制整个 `runs/keys/execution/project/` 目录，保留原始记录。也可以随时离线复核这次构建：

```powershell
python -m alece audit runs/keys
```

`audit` 只复算已有快照，不启动 EDA，也不检查你后来编辑的副本。

<details>
<summary>运行目录、退出码与中断处理</summary>

| 相对运行目录的路径 | 内容 |
| --- | --- |
| `request.json`、`proposal.json` | 输入需求与待确认的设计 |
| `execution/project/` | 可编辑的完整工程，不能只复制索引文件 |
| `execution/draw.json`、`execution/observe.json` | 器件绑定、布线任务与重开后读到的数据 |
| `execution/schematic.png`、`execution/layout.png` | EDA 成功导出时的预览图，不参与判定 |
| `execution/events.jsonl`、`execution/sessions.json` | 执行顺序、会话和版本 |
| `report.json`、`manifest.json` | 分项检查、逐脚对照和文件摘要 |

`build` / `audit` 退出码：`0` 通过，`1` 实测不符，`2` 证据不足或运行失败，`3` 原理图有警告待复核。确认码和文件摘要都不是数字签名。

中断时先查 `execution/stopped.json` 和 `execution/events.jsonl`。写入状态不明时不要直接重跑，先核对会话和工程副本。

</details>

## 工程实测

**端点数都对，线就接对了吗？** 我们在四键工程的副本里把原理图 `J1.3` 从「撤销」错接到「重做」，没有同步 PCB。原理图、PCB 网表和焊盘仍然各有 38 个端点。重开工程逐脚比对，差异就出现了：

![错接试验示意：J1.3 应为 KEY_UNDO。原理图读到 KEY_REDO，PCB 网表和焊盘仍为 KEY_UNDO。](readme/pin-check.svg)

检查器根据已确认的按键顺序，独立推导每个引脚应接的网络，再逐脚核对原理图、PCB 网表和实际焊盘。获准修订后，程序只改了新副本中的这一处原理图连接。再次重开，三路逐脚一致，PCB 文件没有变化。
