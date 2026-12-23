<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/horizontal-on-dark.svg">
    <img src="docs/brand/horizontal.svg" width="356" alt="ALECE · Autonomous LCEDA Electronic Circuit Engineer">
  </picture>
</p>

<p align="center"><strong>用自然语言生成可编辑的原理图和 PCB</strong></p>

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

新方案默认 SoM 优先，可在「设置 → 常规设置 → 设计偏好」调整。[首批模组与实查范围](docs/som-catalog.md)。[核心板与独立装配模块](docs/p0-modules.md)优先采用已核实立创料号的候选。自动补线后会重新检查网表。

开发预览：[整机设计底稿](docs/system-design.md)会核对器件身份，支持替代选型和增量补件，可在查库后尝试逐脚接线并检查信号路径，不生成可下单的整机。

**ALECE**（Autonomous LCEDA Electronic Circuit Engineer）是一款在 Windows 上运行的电路设计助手。你只需先说板子要做什么，不必事先选好芯片、列出引脚。ALECE 会和你确认使用条件，查询器件库，拟定接线方案。你确认后，它会为支持的设计创建本地嘉立创 EDA 专业版工程，再重新打开工程，核对实际连接。

## 快速开始

**当前源码（尚未打包发版）**：安装 Python 3.11+，在项目根目录运行 `python ALECE.pyw`。工作台不再内置工程；新增[ESP32 天线布局复核](docs/layout-review.md)与可选第三方资料。下方 dev17.5 是保留六个示例的历史版本，旧 ESP32 布局请勿直接打样。

**[下载 Windows x64 版](https://github.com/4prilrain/ALECE/releases/download/dev17.5/ALECE-dev17.5-windows-x64.zip)** · [17.5 更新说明与校验值](https://github.com/4prilrain/ALECE/releases/tag/dev17.5)

完整解压到一个可写的新文件夹，双击 `ALECE.exe`。无需安装 Python。可用[首板核对](#离线体验)检查已有文件，不需要密钥。

要让 ALECE 画一块新板子，请准备一个模型接口，并安装、登录嘉立创 EDA 专业版。例如，试着说 **「给我一块 ESP32 最小系统板。」**

1. **连接模型。** 打开「设置 → 模型接入 → 添加模型」，填写接口地址、模型 ID 和密钥。测试连接后点「保存并选用」。已有连接可在「当前模型」下拉框切换。
2. **描述需求。** 在常规模式下输入目标，点「开始设计」。先看供电、外部设备和使用方式。发现理解有误，直接补充条件。
3. **生成工程。** 在「设置 → 本机工具」确认已找到嘉立创 EDA 专业版；也可点「浏览」选择 `lceda-pro.exe`，再点「应用设置」。确认方案后点「生成电路板」，查看 PCB、各页原理图和待核对项。
4. **继续编辑。** 点「打开工程目录」，复制整个 `project` 目录，再用嘉立创 EDA 打开副本里的 `.eprj3`。只复制索引文件会丢失图纸。

**想让 ALECE 记住你的设计偏好？** 在「设置 → 工作模式」中新建一个「手焊优先」模式，写下「优先选容易手工焊接的元件，并说明原因」。下次直接在对话框切换到这个模式。[查看设置与升级说明](docs/preview.md#工作台设置)

<details>
<summary><strong>模型、费用与数据去向</strong></summary>

- **远程服务**：支持兼容 Chat Completions 或 Responses 的接口。需求、补充条件和相关设计信息（如候选接线、板框尺寸）会发给所选服务，不上传整个工程。测试连接和设计请求都可能计费。
- **本机推理**：启动支持 JSON Schema 和思考开关的本机服务（如 Strata 或 llama.cpp），选择「本地模型 · 结构化输出」，填写实际回环地址和模型 ID。建议先用「自动」测试方案结构。旧版的「llama.cpp · 关闭思考」配置仍保持关闭。服务未启用鉴权时密钥可留空。安装包不含模型权重或推理服务。
- **密钥**：工作台用当前 Windows 用户的凭据加密保存密钥。请勿把密钥写进需求、项目文件或问题报告。[设置示例与数据位置](docs/preview.md#接入模型)

</details>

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

**交互产品设计（源码版，实验功能）**：描述操作和预期效果后，模型自主选择主控、供电、音频路径和固件框架。[器件优选](docs/preferred-parts.md)为 45 个默认型号绑定唯一嘉立创料号，不是白名单。可继续通过嘉立创 EDA 专业版 CLI 核对器件和接线。当前没有可将交互方案同时生成为 PCB、固件与外壳的整机执行器。工作台保留原选型，不自动换板，也不把局部电路当成整机。已有工程仍可打开复核。[能力范围与检查步骤 →](docs/interaction.md)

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
