# ALECE CLI · Proposals, builds and audits

[Back to the README](../README.en.md) · [简体中文](cli.md)

## Verify a PCB package

Use a successful [live case](../README.en.md#three-live-pcb-cases) and the same PowerShell session with `$base` set. Install the delivery dependencies with `python -m pip install -e ".[delivery]"`. The example reads the SHA-256 from the original run. For received packages, obtain the digest independently from the originating workbench.

```powershell
$case = Join-Path $base "timer"
$receipt = Get-Content -LiteralPath "$case/result.json" -Raw -Encoding UTF8 | ConvertFrom-Json
$zip = Join-Path $case $receipt.package
python -X utf8 -m alece check-pcb-package $zip --sha256 $receipt.sha256
python -X utf8 -m alece reopen-pcb-package $zip --sha256 $receipt.sha256 --out "$base/reopen-timer"
```

The first check runs offline in memory and returns `verified`. The second requires a trusted project, LCEDA Pro and a new output directory. It reopens a native copy, checks sheet identities, terminals, pad bindings, stack, traces, vias, mounting holes and ground copper, and verifies that the host left the source bytes unchanged. Inspect `reopen.json` for `status=review`, `drc=0`, `ratlines=0` and the retained `erc_floating` list. Neither action calls a model or authorizes an order.

Select **Create working copy** in the original workbench or after checking the recipient's independent reopen record. The CLI can also extract the native project directly from a trusted package with its original digest.

```powershell
python -X utf8 -m alece copy-pcb-project $zip --sha256 $receipt.sha256 --out "$base/edit-timer"
$note = Get-Content -LiteralPath "$base/edit-timer/source.json" -Raw -Encoding UTF8 | ConvertFrom-Json
Join-Path "$base/edit-timer" $note.entry
```

Open the resulting `.eprj3` path in LCEDA Pro. Keep the whole `project` directory together. Copying checks the native files, schematic sheets, PCB and panel offline and requires a new destination. The receipt in `source.json` covers the original version. After editing, recheck the schematic cross-references, ERC, DRC and manufacturing data. To browse the original reports, extract the ZIP separately and open `先读我.html`.

Open `review/逐脚对照.html` to trace a control, pin or net. Inspect model revisions, zoom into a network and flip the board. Layer selections and scale persist through the flip. The X axis now points left. Lands, mask and paste come from Gerber graphics, holes from drill files, and traces and ground from the native board. Edition 16 adds top-side reference designators and service labels from the printed strokes. The viewer omits footprint outlines. The USB view checks full trace width against ground boundaries and holes. Continuous return paths and impedance require separate verification. Older packages retain the data and checks available in their own format.

In the original workbench, open **Explore PCB connections**. Select an acceptance item to see its source, the model's assessment at the time and the pins on this revision. Search by reference designator, LCSC number or net name. Alt + Left returns to the preceding view. The portable pages use numbered checks to keep the conversation private.

For a second trusted ZIP, obtain its original digest separately. The comparison writes `index.html` and `changes.json` to a new directory. Inspect material and pad identity, placement, connectivity, open pins, traces, vias, sheet files, mounting holes and ground changes separately. If either package lacks evidence for lettering, `lettering` is `null` and the change count is unknown.

```powershell
$nextZip = Read-Host "Path to second ZIP"
$nextHash = Read-Host "Original SHA-256 of second ZIP"
python -X utf8 -m alece compare-pcb-packages $zip $nextZip --before-sha256 $receipt.sha256 --after-sha256 $nextHash --out "$base/difference"
```

## Other workflows

Run these PowerShell commands from the repository root with Python 3.11+. These examples cover the button and I²C workflows. For the interactive designer and other boards, start the [workbench](../README.en.md#quick-start).

Each proposal needs a fresh output directory. The examples below use `runs/keys` for buttons and `runs/bus` for I²C. If you started with the README’s offline example, use `runs/readme-i2c` for the build and audit instead. Only the button workflow supports the repair experiment.

## Diagnostics

From a source checkout run `python -X utf8 -m alece health` or add `--json` for the `alece.health/1` report. The UI checks the selected saved model; the CLI checks the remembered startup connection. Neither decrypts credentials nor calls a provider. Apply changes to tool paths first.

This creates missing workspace/settings directories, tests temporary file creation and cleanup, checks the configured or discovered EDA via `--help` (8 seconds), and looks for optional FreeCAD files. It does not test sign-in, connectivity, drawing or export. Exit codes: `0` basic checks OK, `1` attention needed, `2` invocation error.


## Create a proposal

### Button board · model required

`plan` is an alias for `ask`. Specify `--provider deepseek` explicitly. This step does not launch EDA, but sends the request to that service and may incur charges.

This example asks for Undo, Redo, Play/Pause and Mute, from left to right. Sample output follows the command:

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

This is a proposal for a board with 17 parts. J1 pins 1 and 2 are 3.3 V and ground; pins 3–6 are active-low outputs. `runs/keys/` contains the request and proposal, not an EDA project yet. Use a new output directory for each plan.

### Interactive requests

Use the legacy `ask` command for conversational Chinese button requests. A model can interpret the request and ask follow-up questions. Local code creates the proposal. The model cannot write the project or approve its own work.

```powershell
python -m alece ask '把复制放左手边，粘贴放右手边，做成两个按钮。' --provider deepseek --interactive
```

For other compatible services, choose Settings → Models → Add model in the workbench. **Your request goes to the selected service and may incur charges.** In the CLI, enter keys at the hidden prompt, never in commands, requests or project files.

For `agent-check`, specify `--provider deepseek` and supply three snapshot directories for the same design: `--fault` (one miswire), `--clean` (correct wiring), and `--blocked` (multiple miswires).

### I²C fan-out · offline

```powershell
python -m alece plan-bus examples/i2c.json --out runs/bus
```

In the [two-port example](../examples/i2c.json), the host budget is 100 mA. The declared peaks are 40 and 10 mA, leaving **50 mA**. These are example inputs, not measurements. The [three-port example](../examples/i2c-three.json) adds a light sensor port.

The fan-out board uses `1: 3V3`, `2: GND`, `3: SCL`, `4: SDA`. The measurement board’s external header reverses pins 3 and 4. Verify by signal name, not position. The host supplies 3.3 V and the pull-ups. The board does not include a controller, regulator or peripherals. Use `runs/bus` for the next steps.

## Approve and build

This step needs LCEDA Pro on Windows, a runnable `lceda-pro.exe`, system library access and autorouting. The tested setup used Python 3.12.10 and LCEDA Pro 4.1.128.eafc08c8 in online mode.

Check the dimensions, parts and pin order, then **run the complete `python -m alece build` command printed at the end of your preview**. Its `--approve` code belongs to that proposal. ALECE creates a local `.eprj3` project, saves it and opens it in a separate session for inspection. No cloud project is created.

## Inspect the result

For the button example, open `runs/keys/report.json` for the per-pin comparison. To edit the board, copy the **entire** `runs/keys/execution/project/` directory first. To check the original build records offline, run:

```powershell
python -m alece audit runs/keys
```

`audit` recomputes the verdict from saved records. It does not open the editor or inspect later edits to your copy.

<details>
<summary>Files, exit codes and interrupted builds</summary>

| Path within a run | Contents |
| --- | --- |
| `request.json`, `proposal.json` | Request and proposed design |
| `execution/project/` | Native project, including files alongside the index |
| `execution/draw.json`, `execution/observe.json` | Part bindings, routing job and observations after reopening |
| `execution/schematic.png`, `execution/layout.png` | Optional previews, not used to decide the result |
| `execution/events.jsonl`, `execution/sessions.json` | Execution order, sessions and versions |
| `report.json`, `manifest.json` | Differences, per-pin records and file hashes |

`build` and `audit` return `0` for pass, `1` for mismatch, `2` for incomplete evidence or failure, and `3` for schematic warnings requiring review. Neither approval codes nor hashes are digital signatures.

After an interruption, inspect `execution/stopped.json` and `execution/events.jsonl`. If a write may still be in progress, check the session and the project copy before retrying.

</details>

## Verification examples

**Can all three sources report 38 endpoints and still disagree?** In a controlled test, we moved `J1.3` from Undo to Redo in a copy of the schematic without syncing the PCB. All three counts stayed at 38. Reopening the project exposed the exact mismatch:

![J1.3 should be KEY_UNDO. The schematic reads KEY_REDO, while the PCB netlist and pad still read KEY_UNDO.](readme/pin-check.svg)

The verifier derives the expected nets independently from the approved button order. It compares each pin against the schematic, PCB netlist and pad assignments. After approval, the repair tool changed just that schematic connection in a new copy. All three sources agreed on reopening, and the PCB file was byte-for-byte unchanged.
