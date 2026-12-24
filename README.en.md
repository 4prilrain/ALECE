<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/horizontal-on-dark.svg">
    <img src="docs/brand/horizontal.svg" width="356" alt="ALECE · Autonomous LCEDA Electronic Circuit Engineer">
  </picture>
</p>

<p align="center"><strong>Turn a plain-language request into editable schematics and a PCB.</strong></p>

<p align="center">
  <img src="docs/readme/toolchain.svg" width="478" alt="Development preview · Python 3.11+ · Windows · LCEDA Pro">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#board-walkthrough">Example</a> ·
  <a href="showcase/README.md">Showcase</a> ·
  <a href="#try-it-offline">Offline</a> ·
  <a href="#development">Develop</a> ·
  <a href="README.md">中文</a>
</p>

<p align="center">
  <a href="https://github.com/4prilrain/ALECE/actions/workflows/ci.yml"><img src="https://github.com/4prilrain/ALECE/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI (main)"></a>
  <a href="https://github.com/4prilrain/ALECE/releases"><img src="https://img.shields.io/github/v/release/4prilrain/ALECE" alt="Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0--only-17694b" alt="AGPL-3.0-only"></a>
</p>

[Docs (中文)](docs/index.md) · [Validation](docs/validation/README.md) · [Benchmarks](benchmarks/README.md) · [Changelog](CHANGELOG.md) · [Roadmap](ROADMAP.md) · [Contribute](CONTRIBUTING.md) · [Privacy](PRIVACY.md) · [Security](SECURITY.md)

New designs default to SoM first (Settings → General → Design preference). See the [module catalog and validation scope](docs/som-catalog.md). [Core boards and separately assembled modules](docs/p0-modules.md) prioritize verified LCSC codes. Wiring repairs trigger a fresh netlist check.

Preview: the [system design draft](docs/system-design.md) checks catalog identities, supports substitutions and missing parts, and uses pin data to propose wiring and check signal paths. It is not an order-ready product.

**ALECE** (Autonomous LCEDA Electronic Circuit Engineer) is a local circuit design assistant for Windows. Start with what the board should do, even if you haven’t chosen a chip or mapped out its pins. ALECE asks about constraints, looks up parts and proposes connections. For supported designs, it creates a native LCEDA Pro project after your approval, then reopens it in a separate session to check what was actually drawn.

## Quick start

**Current source (unreleased):** Run `python ALECE.pyw` with Python 3.11+. The workbench no longer includes projects and now supports [ESP32 antenna checks](docs/layout-review.md) and optional third-party references. The older dev17.5 ZIP below still includes six examples. Do not fabricate the old ESP32 layout.

**[Download for Windows x64](https://github.com/4prilrain/ALECE/releases/download/dev17.5/ALECE-dev17.5-windows-x64.zip)** · [17.5 release notes and checksums](https://github.com/4prilrain/ALECE/releases/tag/dev17.5)

Extract the entire ZIP to a new writable folder and run `ALECE.exe`. No Python installation is required. You can open six included examples or [check a board](#try-it-offline) without an API key. For English navigation, go to **设置 → 常规设置 → 工作台语言**, choose **English**, then select **应用设置**. Project text, prompts and some tool messages stay in their original language.

To create a new board, prepare a model endpoint and install and sign into LCEDA Pro. Try **给我一块 ESP32 最小系统板。** (Design an ESP32 minimum system board.)

1. **Connect a model.** Open **Settings → Models → Add model** and enter the base URL, model ID and API key. Test the connection, then select **Save and use**. To switch later, use the **Current model** dropdown and select **Apply**.
2. **Describe the board.** In **常规模式** (Standard), enter a request in Chinese and select **开始设计** (Start design). Review the power supply, external devices and intended behavior. Correct any assumptions before proceeding.
3. **Generate the project.** Check **Settings → Local tools** for LCEDA Pro. If needed, browse to `lceda-pro.exe` and select **Apply**. Approve the plan with **生成电路板** (Generate board). Inspect the PCB, each schematic sheet and any unresolved issues.
4. **Keep editing.** Choose **打开工程目录** (Open project folder). Copy the entire `project` directory and open the `.eprj3` in that copy. The index alone does not contain the drawings.

To reuse design preferences, open **Settings → Work modes → Custom mode**. For example, name a mode “Hand soldering” and add “Prefer hand-solderable parts and explain why.” Apply the settings, then select that mode in the chat composer.

<details>
<summary><strong>Models, costs and privacy</strong></summary>

- **Remote providers:** Use a Chat Completions or Responses compatible endpoint. Requests include your description, clarifications and relevant design data such as candidate connections and board dimensions, not the entire project. Connection tests and design requests may incur charges.
- **Local inference:** For local servers supporting JSON Schema and thinking controls (such as Strata or llama.cpp), select **Local model · Structured output** and enter the loopback URL and model ID. Start with **Auto**. The connection test validates a fixed outline, not your project. Legacy llama.cpp profiles keep thinking off. Leave the key blank if the server does not require authentication. The package includes neither model weights nor a server.
- **Credentials:** The workbench encrypts saved keys for the current Windows user. Keep keys out of prompts, project files and issue reports.

</details>

## Board walkthrough

This driver board demonstrates reusable circuits composed during development. The [ESP32 example](docs/preview.md#esp32-示例) demonstrates model-generated wiring with actual library pins.

> **Design goal** · Drive four 12 V brushless motors from one board.

[![Four motor driver channels, left to right, after reopening the PCB in LCEDA Pro](docs/readme/drive/pcb.png)](docs/readme/drive/pcb.png)

<p align="center">
  <strong>Four-channel motor driver</strong> · 222 × 82 mm · 128 parts<br>
  <sub>Schematics &nbsp; <a href="docs/readme/drive/P1.png">P1</a> &nbsp; <a href="docs/readme/drive/P2.png">P2</a> &nbsp; <a href="docs/readme/drive/P3.png">P3</a> &nbsp; <a href="docs/readme/drive/P4.png">P4</a> &nbsp; · &nbsp; <a href="docs/readme/drive/review.json">Verification report</a></sub>
</p>

The four channels above correspond to schematic sheets P1 through P4, from left to right. A model planned the system, and ALECE reused one three-phase driver circuit and its power routing across all four channels.

The design assumes sensorless three-phase motors and separate supplies with a common ground. The channels share a PWM command but provide individual speed feedback. **A shared command does not guarantee equal motor speeds.**

ALECE saved the project and reopened it in a separate LCEDA Pro session. Here’s what the [verification report](docs/readme/drive/review.json) shows:

| Check | Result for this project |
| :--- | :--- |
| Schematics | 4 sheets, 32 parts per sheet, 0 electrical rule check (ERC) findings |
| PCB | 600 pads, 2,107 trace segments, 400 vias, 0 unrouted connections |
| Design rules | 0 design rule check (DRC) findings under the active LCEDA rules |

> [!IMPORTANT]
> **Do not fabricate or power this design as supplied.** It has not been bench-tested. Clean rule checks cannot establish safe operation. Startup and stall currents, protection, connector ratings and copper temperature rise still need review.

Not every request results in a complete board. Missing part data or conflicting connections may leave you with a proposal, a partial circuit or questions to resolve. [Design scope and verification →](docs/preview.md)

## Reproducible cases

The [Showcase](showcase/README.md) includes both station revisions, an ESP32 project, a four-channel driver and three offline checks. From the source root with Python 3.11+, run `python -X utf8 -m showcase` or append `filter`, `keys` or `holes`. Expect a cutoff shift from 159.15 to 15,915.49 Hz, a J1.3 mismatch and a two-fault stop, and one X101.A tolerance conflict. These are offline checks, not new EDA runs or hardware tests.

## Try it offline

**Interactive products (experimental, source builds):** The model selects the controller, power source, audio path and firmware framework. [Preferred parts](docs/preferred-parts.md) bind 45 default MPNs to individual LCSC codes, not a whitelist. You can continue with component and wiring checks via LCEDA Pro CLI. There is currently no active backend for generating a PCB, firmware and enclosure together. ALECE keeps the selected architecture rather than switching boards or presenting a partial circuit as a complete product. Existing projects remain available for review. [Scope and validation (Chinese)](docs/interaction.md)

**Already have a PCB?** Select **首板核对** in the workbench and open an LCEDA Pro `.epcb2` board file. Check holes, pads and spacing against component drawings and process rules. Missing dimensions stay unresolved. This read-only check does not require a running EDA session. [Example files and rules →](docs/pcb-rules/README.md)

**Starting from source?** Run this command from the repository root to check the power budget for two I²C peripherals. No model, API key or EDA installation is needed.

```powershell
python -m alece plan-bus examples/i2c.json --out runs/readme-i2c
```

The [sample input](examples/i2c.json) allocates 100 mA to the host supply. A display and a sensor declare peaks of 40 mA and 10 mA, leaving **50 mA**. These are input values, not measurements. The command creates a proposal only. Choose a new output directory for each run.

## Development

For a source checkout, use Python 3.11+ from the repository root. The core requires only the standard library.

```powershell
python ALECE.pyw
python -m alece --help
python -X utf8 -m unittest discover -s tests -t .
```

**Preflight (source checkout, not in the dev17.5 ZIP):** Open Settings → Local tools → Run diagnostics, or run `python -X utf8 -m alece health`. No model requests. [Details and JSON output](docs/cli.en.md#diagnostics)

- [CLI guide](docs/cli.en.md) · Build an approved proposal, audit saved records and diagnose or repair a connection in a copy.
- [Preview notes (Chinese)](docs/preview.md) · Model setup, EDA prerequisites, results and limits.
- [Build and test (Chinese)](docs/build.md) · UI fixtures, browser checks and Windows packaging.

## License

**Third-party material:** [easyeda-agent Skills v1.27.0](third_party/easyeda-agent/README.md) (© 2026 zhoushoujianwork and contributors, [MIT](third_party/easyeda-agent/LICENSE)). Settings → General lists primary references and lets you toggle third-party hints (on by default). Manufacturer and LCEDA sources always take priority. `python -X utf8 -m alece knowledge USB-C` follows this preference; `python -X utf8 -m alece knowledge C701341 --primary-only` only searches local primary notes. Opening originals requires network access. No offline hit confirms availability or a verified design.

ALECE source code is licensed under the [GNU Affero General Public License, version 3 only](LICENSE) (`AGPL-3.0-only`).

---

<p align="center">
  <a href="docs/brand/README.md">Logo and mascot</a> ·
  <a href="#quick-start">Back to quick start ↑</a>
</p>
