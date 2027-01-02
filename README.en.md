<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/horizontal-on-dark.svg">
    <img src="docs/brand/horizontal.svg" width="356" alt="ALECE · Autonomous LCEDA Electronic Circuit Engineer">
  </picture>
</p>

<p align="center"><strong>Turn a plain-language request into editable LCEDA Pro schematics and a PCB.</strong></p>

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

**ALECE focuses on editable LCEDA Pro projects for people new to electronics.** The workbench checks the library, draws and routes the board, then closes and reopens it in LCEDA. The offline pin viewer links buttons, schematic sheets, pads and nets to the native board. Recipients can verify a copy away from the original workspace.

Select **Create working copy** to open a separate `.eprj3` project in LCEDA Pro. The original receipt applies only to the original files. A thickness-only revision retains the existing copper. Changing the board dimensions keeps the schematic sheets, component identities and connections, then updates placement and routing. [Verify, copy and compare PCB packages](docs/cli.en.md#verify-a-pcb-package).

Open the pin viewer in the workbench to trace a requirement to a checked pin or net. Click a pad to find its LCSC part number, schematic sheet and related acceptance checks. The original wording and the model's earlier assessment stay on the author's machine. A portable copy uses numbered checks and actual terminals.

Flip the board without losing the selected net or zoom. Compare copper lands, silkscreen lettering, mask openings, paste, plated slots and other holes with the native routing. The USB view measures how much ground copper lies beneath each trace. Continuous return paths and differential impedance still need separate checks.

[PCB acceptance table (中文)](docs/pcb-acceptance.md) · [Three live PCB cases](#three-live-pcb-cases) · [Package checks](docs/cli.en.md#verify-a-pcb-package) · [Makit public project review (中文)](docs/makit-review.md)

New designs default to SoM first (Settings → General → Design preference). See the [module catalog and validation scope](docs/som-catalog.md). [Core boards and separately assembled modules](docs/p0-modules.md) prioritize verified LCSC codes. ALECE recompiles and checks the complete netlist after the selected model submits a repair.

The [system design workflow](docs/system-design.md) checks catalog identities and pin connections and records substitutions and repairs. After confirmation, the workbench creates a separate project and reopens it in LCEDA Pro for ERC, DRC and footprint and pin checks. Studies remain ineligible for ordering.

If an action uses a reset or download switch, the review identifies the affected state, switch and physical pin. When routing stops early, the editable project remains available. The workbench reports ratlines and unconnected DRC items separately. Their counts can overlap. Manufacturing review distinguishes routed vias from footprint vias and identifies plated slots that need JLC confirmation. See the [case records and limitations](docs/pcb-acceptance.md).

**Standard mode produces schematics and a PCB by default.** In Settings → Experimental features, enable Generate enclosure or Generate firmware to add either output. Each unlocks its own optional check, FreeCAD fit check or Compile firmware. Apply settings to save the choices for the selected mode. Review the actual output scope before drawing.

The selected model checks the physical pin table against the original request. ALECE independently tests proposed edits and can return failures to that same model during the design action. Standard mode allows up to four remote calls per system design, including parts selection, wiring and review. Requirements dialogue and architecture selection are metered separately. Drawing still requires confirmation. Reopen the project to compare accepted changes with the schematic, PCB pads and any generated action table. Physical tests and manufacturing approval remain separate.

**Follow a button on the board.** Open the full board in the pin explorer. On designs with a verified action table, step through presses, releases and timer expiry. The markers show which indicators are expected to light at their actual PCB positions. Input-only views trace connected pads, nets and controller pins. These checks run without firmware or a powered board. See the [validation notes](docs/p0-handoff.md).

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

**Current source build.** Standard mode helps beginners combine ready-made modules on a carrier board. Professional mode starts from chips and support circuits for a complete board. For general pin-level designs, the model explains its choice of 2, 4, 6 or 8 copper layers unless you specify the count. Fine-tune mode replaces Teaching and can apply placement, rotation or layer changes to a new copy of a supported local design.

Projects used in software acceptance checks are visibly labeled as test-only. They are neither physically validated nor trusted as inputs to later designs. The workbench blocks fine-tuning or resuming a design from a labeled test board. A `software_recorded` archive state means only that software checks were recorded.

For pin-by-pin designs, use **实时绘图** (Live drawing) to watch LCEDA draw and **只看对话** (Chat only) for a compact view. Dedicated system layouts and dimension changes to an original system board run in the background. Select **接管** (Take over), wait for the paused state, edit, then select **读取改动** (Read edits). Review the differences before resuming. You can also leave the window open or allow it to close for independent verification. See the [drawing guide](docs/live-drawing.md) and [fixed-value audit](docs/hardcoded-values.md) in Chinese. Older downloads may differ.

The current source preserves long requests, clarification answers and the selection history for the same draft and model. General designs query the catalog in batches and fit sheets to the space required by symbols, wires and labels. Incomplete searches are flagged. Review part identities, connections, board dimensions and copper layers before approving a drawing.

Fine-tune accepts fractional angles. “把 R2 旋转 17.25 度” turns R2 counterclockwise by 17.25° from its current orientation. “把 R2 旋转到 17.25 度” sets its final orientation to 17.25°. Check the designator and the new position in the preview. Test projects cannot serve as the source for a revision.

To reuse design preferences, open **Settings → Work modes → Custom mode**. For example, name a mode “Hand soldering” and add “Prefer hand-solderable parts and explain why.” Apply the settings, then select that mode in the chat composer.

**Part selection in the current source (unreleased)**　Open **Settings → Preferred parts → Part selection agent**. Choose a category, enter the requirements and select **Select part** or **Expand category**. Review the catalog evidence and the separate model assessment, then add a part and apply the settings. Identical criteria can reuse that choice. Pro and Super modes can request an extra wiring or pin assignment check when needed. See the [admission criteria](docs/preferred-parts.md) and [DeepSeek results and limitations](docs/validation/2027-01-01/README.md) in Chinese.

<details>
<summary><strong>Models, costs and privacy</strong></summary>

- **Remote providers:** Use a Chat Completions or Responses compatible endpoint. Requests include your description, clarifications and relevant design data such as candidate connections and board dimensions, not the entire project. Connection tests and design requests may incur charges.
- **Local inference:** For local servers supporting JSON Schema and thinking controls (such as Strata or llama.cpp), select **Local model · Structured output** and enter the loopback URL and model ID. Start with **Auto**. The connection test validates a fixed outline, not your project. Legacy llama.cpp profiles keep thinking off. Leave the key blank if the server does not require authentication. The package includes neither model weights nor a server.
- **Credentials:** The workbench encrypts saved keys for the current Windows user. Keep keys out of prompts, project files and issue reports.

</details>

## Three live PCB cases

Use the full source tree on Windows with Python 3.11+ and LCEDA Pro. Open LCEDA once and confirm access to the CLI and system library. In an isolated Python environment at the repository root, run the following commands. Omit `--live` to read just the three user messages for each case without contacting a provider or opening LCEDA.

```powershell
python -m pip install -e ".[delivery]"
python -X utf8 -m alece health
python -X utf8 -m tools.pcb_case timer
python -X utf8 -m tools.pcb_case buttons
python -X utf8 -m tools.pcb_case drum
```

Live runs send requirements and design data to DeepSeek and incur charges. Set `ALECE_DEEPSEEK_API_KEY` locally and keep the key private. Run one case at a time. Read each `preview.json` before typing `DRAW` to confirm a new LCEDA project.

```powershell
$base = Join-Path $env:LOCALAPPDATA ("ALECE-Cases-" + (New-Guid))
python -X utf8 -m tools.pcb_case timer --live "$base/timer"
python -X utf8 -m tools.pcb_case buttons --live "$base/buttons"
python -X utf8 -m tools.pcb_case drum --live "$base/drum"
```

| Case | Expected design checks |
| --- | --- |
| Timer | 90 × 100 mm, 1.0 mm thick, two layers. Check the 25-minute red light and restart actions. |
| Two-player light box | Two independent buttons and lights, including both buttons held and all four press and release orders. |
| Pocket drums | Separate playing keys, keycap allowance, digital audio and left and right headphone paths. Only the three beginner inputs are used. |

Each successful `result.json` includes the model, call counts, version, ZIP path and SHA-256. Expect `review`, zero schematic errors, zero DRC violations and zero ratlines. Check the retained ERC open pins and manufacturing warnings separately. Run `python -X utf8 -m tools.pcb_case timer --audit "$base/timer"` to audit a closed case offline. Substitute both the case name and directory for the other cases. Keep failed runs intact. Real hardware, audio and production approval remain unverified.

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

**Interactive products (experimental, current source)** use the model to select the controller, power source, audio path and firmware framework. [Preferred parts](docs/preferred-parts.md) provide reference parts and LCSC codes. Supported designs can include enclosure sources, button and indicator programs, timers or short synthesized sounds. Input diagnostics are labeled separately. ALECE does not flash devices or order boards. [Scope and validation (Chinese)](docs/interaction.md)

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
