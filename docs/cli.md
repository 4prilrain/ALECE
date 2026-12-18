# ALECE 命令行 · 提案、构建与复核

[返回项目首页](../README.md) · [English](cli.en.md)

在仓库根目录打开 PowerShell，使用 Python 3.11+。本指南演示按键板和 I²C 分线板两条命令行流程。其他电路的交互设计请使用[工作台](../README.md#快速开始)。

每次预览都要指定一个新目录。下面用 `runs/keys` 保存按键板，用 `runs/bus` 保存 I²C 板。如果已经按首页做了离线体验，构建和复核时改用 `runs/readme-i2c`。文末的错接修订实验只适用于按键板。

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
