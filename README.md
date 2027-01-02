<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/horizontal-on-dark.svg">
    <img src="docs/brand/horizontal.svg" width="356" alt="ALECE · Autonomous LCEDA Electronic Circuit Engineer">
  </picture>
</p>

<p align="center"><strong>用自然语言生成可在嘉立创 EDA 专业版继续编辑的原理图和 PCB</strong></p>

<p align="center">
  <img src="docs/readme/toolchain.svg" width="478" alt="开发预览版 · Python 3.11+ · Windows · 嘉立创 EDA 专业版">
</p>

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="#示例解析">示例</a> ·
  <a href="showcase/README.md">Showcase</a> ·
  <a href="#离线体验">离线体验</a> ·
  <a href="#开发指南">开发</a> ·
  <a href="README.en.md">English</a>
</p>

<p align="center">
  <a href="https://github.com/4prilrain/ALECE/actions/workflows/ci.yml"><img src="https://github.com/4prilrain/ALECE/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI (main)"></a>
  <a href="https://github.com/4prilrain/ALECE/releases"><img src="https://img.shields.io/github/v/release/4prilrain/ALECE" alt="Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0--only-17694b" alt="AGPL-3.0-only"></a>
</p>

[文档](docs/index.md) · [硬件验证](docs/validation/README.md) · [评测](benchmarks/README.md) · [更新记录](CHANGELOG.md) · [路线图](ROADMAP.md) · [贡献指南](CONTRIBUTING.md) · [隐私](PRIVACY.md) · [安全报告](SECURITY.md)

**ALECE 面向没有电路经验的用户，重点是交付可继续编辑的嘉立创 EDA 专业版工程。** 说出想做什么、怎样使用、有哪些限制。确认方案后，ALECE 用 LCEDA 查库、绘图、布线、关闭并重开核对。打开随包的《逐脚对照》，可以从一只按键追到原理图、焊盘与走线，切换铜层查看地铜和安装孔。

[PCB 交付目标与验收表](docs/pcb-acceptance.md) · [三个真实案例](#三个真实-pcb-案例) · [资料包核验与版本对照](docs/cli.md#核对收到的-pcb-资料) · [Makit 公开工程研究](docs/makit-review.md)

新方案默认 SoM 优先，可在「设置 → 常规设置 → 设计偏好」调整。[首批模组与实查范围](docs/som-catalog.md)。[核心板与独立装配模块](docs/p0-modules.md)优先采用已核实立创料号的候选。所选模型提交修订后，程序会重新编译并检查整份网表。

[整机设计](docs/system-design.md)会查库、检查逐脚连接，记录换料和接线修订。工作台在确认后新建独立工程，再由嘉立创 EDA 专业版重开核对 ERC、DRC、封装和引脚。评审稿不能直接下单。

**看懂未通过的项目。** 按键若接到了下载或复位脚，复核会指出冲突的操作、开关和物理脚。布线未完成时，工作台保留可编辑工程，列出飞线和 DRC 的未连接项。两种计数不能相加。制造预审另列布线过孔、封装内过孔及需嘉立创核对的金属化槽。参见[实测记录与限制](docs/pcb-acceptance.md)。

**从一句要求查到板上的焊盘。** 在工作台点「打开逐脚对照 → 验收项」，选择一条用户原话，查看原模型当时的判断，再点本版的实际引脚或网络。也可以直接点板图上的焊盘，查立创料号、原理图页和相关验收项。改版后的实际尺寸和历史判断分开显示。

**把工程交给下一位使用者。** 完整解压，打开《先读我》里的《逐脚对照》。接手者可以放大、翻板，叠加制板文件中的焊盘、丝印文字、钻孔、阻焊开窗和锡膏，检查 USB 走线下方的地铜。包内通过验收编号追溯实接端点，用户原话和模型复核原文留在本机。详见[如何接收和独立复验](docs/cli.md#核对收到的-pcb-资料)。

**在 LCEDA 里接着改。** 点「新建编辑副本」，用专业版打开副本中的 `.eprj3`。改动只发生在副本里，原始工程、资料包和回执仍可复验。只想改尺寸时，用「修改板子尺寸」另建版本。只改厚度会保留原布线，改宽高则保留图页、器件身份和接线，重新布局布线。[副本和版本对照](docs/cli.md#另建可编辑的-lceda-工程)

**常规模式默认只生成原理图和 PCB。** 需要外壳或固件时，打开「设置 → 实验性功能」，勾选「生成外壳」或「生成固件」。选择外壳后可再选 FreeCAD 装配检查，选择固件后可再选编译。点「应用设置」按模式保存。生成前可以查看本次范围和程序实际能做的事。[操作步骤与限制](docs/interaction.md)

展开「原模型复核」，可以看到所选模型如何逐条检查需求、哪些改动被采纳或退回，以及还有哪些项目需要实测。程序在同一次设计中反馈校验结果，保留绘图确认。工程重开后可核对实际引脚、补件和动作表。常规模式一次远程整机设计最多发起 4 次请求，含物料、接线和复核。需求对话和架构选择单独计量。[复核过程和记录](docs/system-design.md)

**在板图上核对操作。** 打开「逐脚对照 → 全板 → 逐步核对按键与灯」，试着按下两个键，再松开其中一个。板图按已核对的动作表标出预计亮灯的位置。定时动作可以跳到到期时刻。只有输入接线依据时，点「查看按键的实接路径」追到网络和主控物理脚。这里不运行固件，实物表现仍需验证。[检查范围与限制](docs/p0-handoff.md)

## 快速开始

**当前源码（尚未打包发版）**：安装 Python 3.11+，在项目根目录运行 `python ALECE.pyw`。工作台不再内置工程；新增[ESP32 天线布局复核](docs/layout-review.md)与可选第三方资料。下方 dev17.5 是保留六个示例的历史版本，旧 ESP32 布局请勿直接打样。

**[下载 Windows x64 版](https://github.com/4prilrain/ALECE/releases/download/dev17.5/ALECE-dev17.5-windows-x64.zip)** · [17.5 更新说明与校验值](https://github.com/4prilrain/ALECE/releases/tag/dev17.5)

完整解压到一个可写的新文件夹，双击 `ALECE.exe`。无需安装 Python。可用[首板核对](#离线体验)检查已有文件，不需要密钥。

要让 ALECE 画一块新板子，请准备一个模型接口，并安装、登录嘉立创 EDA 专业版。例如，试着说 **「给我一块 ESP32 最小系统板。」**

1. **连接模型。** 打开「设置 → 模型接入 → 添加模型」，填写接口地址、模型 ID 和密钥。测试连接后点「保存并选用」。已有连接可在「当前模型」下拉框切换。
2. **描述需求。** 在常规模式下输入目标，点「开始设计」。先看供电、外部设备和使用方式。发现理解有误，直接补充条件。
3. **生成工程。** 在「设置 → 本机工具」确认已找到嘉立创 EDA 专业版；也可点「浏览」选择 `lceda-pro.exe`，再点「应用设置」。确认方案后点「生成电路板」，查看 PCB、各页原理图和待核对项。
4. **继续编辑。** 点「打开工程目录」，复制整个 `project` 目录，再用嘉立创 EDA 打开副本里的 `.eprj3`。只复制索引文件会丢失图纸。

**当前源码的工作模式**　常规模式面向初学者，优先组合现成模块、设计底板。专业模式面向工程师，按需求从芯片和外围电路开始规划整板。通用逐脚设计没有指定层数时，由模型在 2、4、6、8 层中选择并解释。微调模式可以打开已有版本，用自然语言调整器件位置、朝向或层数，确认后生成副本。

通用逐脚设计勾选「实时绘图」后可在 LCEDA 观看绘制。整机专用布局和原版改尺寸仅支持后台生成。点「只看对话」收起工作台。要亲自修改，点「接管」，等显示已暂停后编辑，再点「读取改动」。核对提示后决定继续、保留窗口或关闭并独立复核。参见[实时画板与微调](docs/live-drawing.md)和[固定值排查](docs/hardcoded-values.md)。旧下载包的功能可能不同。

当前源码会保留长需求、补充答案和同一草案的选型记录。通用设计按实际器件和连线查库，按符号、引线和标注占用的空间分页。若查库未完成，工作台会标明未核实的项目。绘图前仍需核对器件身份、端点、板框和层数。

微调可输入小数角度。“把 R2 旋转 17.25 度”表示从当前朝向逆时针转动，“把 R2 旋转到 17.25 度”表示指定最终朝向。请先在预览中核对位号和新位置。测试工程不能作为微调来源。

**想让 ALECE 记住你的设计偏好？** 在「设置 → 工作模式」中新建一个「手焊优先」模式，写下「优先选容易手工焊接的元件，并说明原因」。下次直接在对话框切换到这个模式。[查看设置与升级说明](docs/preview.md#工作台设置)

**单独选件（当前源码，尚未发版）**　在「设置 → 器件优选 → 硬件选型代理」选分类、填用途，点「按需求选型」或「扩展本类」。查库与独立复核通过后，选中合适的器件并应用设置。再次提交相同条件可直接复用。专业和超能模式还可按需核对复杂线束、分配主控脚位。[入选依据与限制](docs/preferred-parts.md) · [DeepSeek 实测记录和结论](docs/validation/2027-01-01/README.md)

<details>
<summary><strong>模型、费用与数据去向</strong></summary>

- **远程服务**：支持兼容 Chat Completions 或 Responses 的接口。需求、补充条件和相关设计信息（如候选接线、板框尺寸）会发给所选服务，不上传整个工程。测试连接和设计请求都可能计费。
- **本机推理**：启动支持 JSON Schema 和思考开关的本机服务（如 Strata 或 llama.cpp），选择「本地模型 · 结构化输出」，填写实际回环地址和模型 ID。建议先用「自动」测试方案结构。旧版的「llama.cpp · 关闭思考」配置仍保持关闭。服务未启用鉴权时密钥可留空。安装包不含模型权重或推理服务。
- **密钥**：工作台用当前 Windows 用户的凭据加密保存密钥。请勿把密钥写进需求、项目文件或问题报告。[设置示例与数据位置](docs/preview.md#接入模型)

</details>

## 三个真实 PCB 案例

以下命令用于当前源码。Windows 上安装 Python 3.11+ 和嘉立创 EDA 专业版，打开一次编辑器并确认可使用 CLI 和系统库。从完整源码根目录打开 PowerShell，在独立的 Python 环境中安装依赖。只想看三轮输入时可直接运行不带 `--live` 的案例命令，不调用模型或编辑器。

```powershell
python -m pip install -e ".[delivery]"
python -X utf8 -m alece health
python -X utf8 -m tools.pcb_case timer
python -X utf8 -m tools.pcb_case buttons
python -X utf8 -m tools.pcb_case drum
```

真实运行需要本机环境变量 `ALECE_DEEPSEEK_API_KEY`，会向 DeepSeek 发送案例需求和设计资料并计费。使用私有的全新目录，依次执行。每个案例先检查 `preview.json`，再按提示输入 `DRAW` 确认。不要把密钥写进仓库。

```powershell
$base = Join-Path $env:LOCALAPPDATA ("ALECE-Cases-" + (New-Guid))
python -X utf8 -m tools.pcb_case timer --live "$base/timer"
python -X utf8 -m tools.pcb_case buttons --live "$base/buttons"
python -X utf8 -m tools.pcb_case drum --live "$base/drum"
```

| 案例 | 预期结果 |
| --- | --- |
| `timer` 书桌番茄钟 | 90 × 100 mm、厚 1.0 mm 的双层板。核对 25 分钟后亮红灯和再次按下重新计时的动作 |
| `buttons` 双人灯盒 | 两组独立按键与灯位，核对单独按住、同时按住和四种按下与松开顺序 |
| `drum` 口袋鼓机 | 仅用三句生活化输入，核对多个独立敲击输入、键帽预留、数字音频和耳机左右声道 |

通过后，各目录的 `result.json` 给出本次模型、调用次数、工程版本、资料包路径和 SHA-256。预期状态为 `review`，图纸错误、DRC 和飞线各为零。保留逐脚复核过的 ERC 浮脚与制造提示。用 `python -X utf8 -m tools.pcb_case timer --audit "$base/timer"` 离线核对已关闭的案例。另两例同步替换案例名和目录。未通过时保留原始记录，切勿覆盖现场。动作表和电路核对不能证明已通电、能发声或可直接下单。

## 示例解析

下面是开发期间生成的四路驱动板，展示可复用电路的组合结果。另一条由模型按实际器件引脚规划接线的路径，见 [ESP32 示例与实测说明](docs/preview.md#esp32-示例)。

> **设计目标**　用一块板驱动四台 12 V 无刷电机。

[![嘉立创 EDA 重开后的四路三相驱动板，四个驱动通道从左至右排列](docs/readme/drive/pcb.png)](docs/readme/drive/pcb.png)

<p align="center">
  <strong>四路三相驱动板</strong> · 222 × 82 mm · 128 个器件<br>
  <sub>原理图　<a href="docs/readme/drive/P1.png">P1</a>　<a href="docs/readme/drive/P2.png">P2</a>　<a href="docs/readme/drive/P3.png">P3</a>　<a href="docs/readme/drive/P4.png">P4</a>　·　<a href="docs/readme/drive/review.json">工程检查记录</a></sub>
</p>

图中四个通道从左到右分别对应原理图 P1 至 P4。模型规划整板方案后，ALECE 复用了同一套三相驱动电路和功率走线。

这版设计假设使用无感三相电机。四路分别供电、共地，共用一个 PWM 指令，各自输出转速反馈。**共用指令不保证四台电机同速。**

ALECE 在独立的嘉立创 EDA 会话中重开工程，得到以下[检查结果](docs/readme/drive/review.json)：

| 核对项 | 这份工程的结果 |
| :--- | :--- |
| 原理图 | 4 页，每页 32 个器件，电气规则检查（ERC）0 项 |
| PCB | 600 个焊盘，2,107 段走线，400 个过孔，0 条飞线 |
| 设计规则 | 按本次工程启用的规则检查，DRC 违规 0 项 |

> [!IMPORTANT]
> **这是一份工程评审稿，请勿直接打样或上电。** 规则检查只覆盖设计文件。启动与堵转电流、保护电路、端子载流和铜箔温升尚未做实物验证。

**交互产品设计（当前源码，实验功能）**　描述操作和预期效果后，模型选择主控、供电、音频路径和固件框架。[器件优选](docs/preferred-parts.md)提供参考和嘉立创料号。支持的方案可以继续绘图，并按需生成外壳和固件。暂时无法核实的动作会明确提示，输入诊断只能检查按键和部分总线。工作台不烧录、不下单。[能力范围与检查步骤 →](docs/interaction.md)

不是每个需求都能自动生成整板。器件资料不足或接线有冲突时，工作台可能只给出方案、局部电路或待确认的问题。[了解绘图范围与验收方法 →](docs/preview.md)

## 可复现实验

[Showcase 案例库](showcase/README.md) 收录四层环境站的两版图纸、ESP32 最小系统、四路驱动板和三个离线反例。**无需模型、密钥或 EDA。** 下载当前源码并解压，安装 Python 3.11 或更高版本，在仓库根目录打开 PowerShell，无需安装第三方包。

| 验收目标 | 运行命令 | 预期结果 |
| :-- | :-- | :-- |
| 识别滤波参数偏差 | `python -X utf8 -m showcase filter` | 两路各 159.15 Hz；换掉 C1 后仅第一路变为 15,915.49 Hz |
| 定位错接并限制修订 | `python -X utf8 -m showcase keys` | 定位 J1.3；两处错接停止，恢复后通过 |
| 核对孔径公差 | `python -X utf8 -m showcase holes` | 19 项尺寸符合；增加 0.01 mm 后仅 X101.A 冲突 |

运行 `python -X utf8 -m showcase` 可一次复跑三项。只复核已有输入，不修改工程，不代表实物测试。

## 离线体验

**测试工程。未经实物验证，不得用于生产，不作为后续工作的可靠来源。** 保留工程和导出目录中的 `TEST-ONLY.txt`。即使飞线、DRC、ERC 均为零，测试工程仍不得用作后续设计输入。

**有现成的 PCB？** 在工作台点「首板核对」，选择嘉立创专业版的 `.epcb2` 板文件。可以对照器件图纸和工艺规则检查孔径、焊盘与间距；缺少依据的尺寸会保留为待核对项。检查不会改写工程，也不需要启动 EDA。[示例文件与规则说明 →](docs/pcb-rules/README.md)

**只有源码？** 在仓库根目录运行下面的命令，试算两个 I²C 外设共用总线时的供电余量。无需模型、密钥或 EDA。

```powershell
python -m alece plan-bus examples/i2c.json --out runs/readme-i2c
```

[示例输入](examples/i2c.json)给主控分配了 100 mA 的供电预算，显示屏和传感器的峰值分别为 40 mA 和 10 mA，剩余 **50 mA**。这些是声明值，不是实测值。命令只生成提案；再次运行请换一个不存在的输出目录。

## 开发指南

[![CI](https://github.com/4prilrain/ALECE/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/4prilrain/ALECE/actions/workflows/ci.yml) · [检查范围及本地复现](docs/build.md#ci)

从源码运行需要 **Python 3.11+**，核心程序只使用标准库。在仓库根目录打开 PowerShell：

```powershell
python ALECE.pyw
python -m alece --help
python -X utf8 -m unittest discover -s tests -t .
```

**环境诊断（当前源码，未包含在 dev17.5 安装包中）：** 打开「设置 → 本机工具 → 环境诊断」，或运行 `python -X utf8 -m alece health`。检查工具路径、CLI、模型配置和目录写入，不请求模型。[判读结果及 JSON 输出](docs/cli.md#环境诊断)

- [命令行指南](docs/cli.md) · 从提案生成工程，离线复核快照，在副本中定位和修订错接。
- [发行说明](docs/preview.md) · 模型设置、EDA 环境、已验证的能力和已知问题。
- [构建与测试](docs/build.md) · 从源码启动、配置测试夹具、运行回归和构建 Windows 包。

## 目录结构

| 目录 | 用途 |
| :--- | :--- |
| `alece/` | 需求分析、设计规划与工程核对 |
| `alece/desk/` | 本地工作台与交互界面 |
| `alece/eda/` | 嘉立创 EDA 工程读写与回读 |
| `alece/skills/` | 板级建模与装配检查等扩展能力 |
| `showcase/` | 工程案例、离线实验及预期结果 |
| `examples/` | 示例需求与输入数据 |
| `tests/` | 自动化测试与界面回归检查 |
| `docs/` | 品牌素材、PCB 规则说明与示例配图 |
| `.github/` | 问题反馈模板与 [CI 工作流](.github/workflows/ci.yml) |
| `tools/` | Windows 发行包构建与版本资源 |

## 参赛信息

ALECE 参与嘉立创 EDA AI 驱动硬件开发工具生态热身赛，参赛赛道为 **AI Agent 赛道**。

**#嘉立创EDA AI生态热身赛**

[赛事官网](https://oshwhub.com/activities/ai-hardware-tool-ecosystem)

## 许可证

**第三方资料**：引入 [easyeda-agent Skills v1.27.0](third_party/easyeda-agent/README.md)（© 2026 zhoushoujianwork and contributors，[MIT](third_party/easyeda-agent/LICENSE)）。在「工作台设置 → 常规设置」可查看官方资料、切换「启用第三方资料」（默认开启）。厂商手册、指南和嘉立创资料始终优先。`python -X utf8 -m alece knowledge USB-C` 遵守该设置，`python -X utf8 -m alece knowledge C701341 --primary-only` 仅查询本地官方资料要点。查库和打开原文另需相应环境；索引不代表库存或实测结果。

ALECE 源代码采用 [GNU Affero 通用公共许可证](LICENSE)，仅限第 3 版（`AGPL-3.0-only`）。

---

<p align="center">
  <a href="docs/brand/README.md">ALECE 的标志与角色设定</a> ·
  <a href="#快速开始">回到快速开始 ↑</a>
</p>
