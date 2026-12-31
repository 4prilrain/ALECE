"""Generate validated control, playback or input diagnostic sources. Never flash."""

import json
import os
import re
import subprocess
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from . import (
    button_events,
    codec_output,
    component_preferences,
    electrical,
    interaction_program,
    key_inputs,
    local_tools,
    nominal,
    series_inputs,
    som_catalog,
    sound_program,
    unused_pins,
    usb_port,
)
from .circuit import require


def compiler():
    """Use the selected installation, never an executable from the design."""
    paths = local_tools.paths.get()
    selected = (
        local_tools.locate("platformio") if paths is None else paths.get("platformio")
    )
    return (
        Path(selected)
        if selected and local_tools.checked("platformio", selected)
        else None
    )


def build_jobs():
    return max(1, min(6, (os.cpu_count() or 2) // 2))


CONSOLE_DEFAULTS = (
    "CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y\nCONFIG_ESP_CONSOLE_SECONDARY_NONE=y\n"
)
CONSOLE_ON = (
    "ESP_CONSOLE_USB_SERIAL_JTAG",
    "ESP_CONSOLE_USB_SERIAL_JTAG_ENABLED",
    "ESP_CONSOLE_SECONDARY_NONE",
)
CONSOLE_OFF = (
    "ESP_CONSOLE_UART",
    "ESP_CONSOLE_UART_DEFAULT",
    "ESP_CONSOLE_UART_CUSTOM",
    "ESP_CONSOLE_USB_CDC",
    "ESP_CONSOLE_NONE",
    "ESP_CONSOLE_SECONDARY_USB_SERIAL_JTAG",
)


def console_target(spec):
    """Accept only the profile selected from the verified physical pair."""
    desired = spec.get("electrical_review", {}).get("native_console")
    if desired is None:
        return None
    profile = module(spec)
    link = usb_port.path(spec["items"])
    require(profile.console_guide and link, "控制台缺少模组资料或原生 USB 数据对")
    chip, port, pair = link
    uart = [n for n, label in profile.pins.items() if label in {"TXD0", "RXD0"}]
    require(
        chip["labels"] == profile.pins
        and len(uart) == 2
        and all(
            chip["pins"][n] is None and chip["ref"] + "." + n not in spec["signals"]
            for n in uart
        )
        and desired
        == {
            "source": profile.console_guide,
            "D-/D+": list(profile.usb_console_io),
            "uart_open": [chip["ref"] + "." + n for n in uart],
            "controller": chip["ref"],
            "port": port["ref"],
            "target": profile.guide,
        }
        and all(
            series and spec["signals"].get(f"{chip['ref']}.{n}", {}).get("net") == inner
            for n, (_, inner, series) in zip(profile.usb_pads, pair, strict=True)
        ),
        "主控制台与模组、USB 专用脚或串口占用不一致",
    )
    return profile.guide


def console_guard(target):
    """Fail compilation if an existing sdkconfig overrides the defaults."""
    if not target:
        return ""
    tests = [
        f"!CONFIG_IDF_TARGET_{target.upper()}",
        *("!CONFIG_" + name for name in CONSOLE_ON),
        *("CONFIG_" + name for name in CONSOLE_OFF),
    ]
    return (
        '#include "sdkconfig.h"\n#if '
        + " || ".join(tests)
        + '\n#error "Expected native USB Serial/JTAG primary console on the selected target"\n#endif\n'
    )


def check_console_build(header, target):
    """Read the final IDF configuration, not the requested defaults or a CLI exit."""
    keys = (*CONSOLE_ON, *CONSOLE_OFF, "IDF_TARGET", f"IDF_TARGET_{target.upper()}")
    entries = {}
    for key, value in re.findall(r"(?m)^#define CONFIG_(\w+)[ \t]+(\S+)", header):
        if key in keys:
            require(key not in entries, "控制台编译配置重复")
            entries[key] = value
    require(
        entries
        == {
            "IDF_TARGET": f'"{target}"',
            f"IDF_TARGET_{target.upper()}": "1",
            **dict.fromkeys(CONSOLE_ON, "1"),
        },
        "实际编译目标或 USB Serial/JTAG 主控制台未通过核对",
    )
    return entries


def verify_console(spec, root, compiled):
    target = console_target(spec)
    defaults = root / "sdkconfig.defaults"
    header = root / "console-build.h"
    require(
        (defaults.is_file() and defaults.read_text("utf8") == CONSOLE_DEFAULTS)
        if target
        else not defaults.exists(),
        "固件控制台配置与电路不符",
    )
    if target and compiled.get("status") == "compiled":
        require(
            header.is_file()
            and header.stat().st_size < 4096
            and check_console_build(header.read_text("ascii"), target)
            == compiled.get("native_console"),
            "缺少 USB 串口主控制台的实际编译依据",
        )
    else:
        require(
            not header.exists() and "native_console" not in compiled,
            "未编译或未选择 USB 串口，不能宣称已验证控制台",
        )
    return console_guard(target)


def verify_sources(source, originals, *, built=False):
    """Account for every entry, including the single log created during compilation."""
    entries = {p.relative_to(source): p for p in source.rglob("*")}
    expected = set(originals)
    if built:
        expected.add(Path("build.log"))
    folders = {p for f in expected for p in f.parents if p != Path(".")}
    require(
        source.resolve() == source
        and entries.keys() == expected | folders
        and all(p.resolve() == p for p in entries.values())
        and all(entries[f].is_dir() for f in folders)
        and all(entries[f].is_file() for f in expected)
        and all(
            entries[f].stat().st_size == len(raw) and entries[f].read_bytes() == raw
            for f, raw in originals.items()
        ),
        "编译输入与生成源文件不一致",
    )


# A failed compiler may leave damaged objects. A second build is only safe
# from the original bytes in another empty directory, never from that cache.
CRASH = re.compile(
    rb"(?im)^.*:\d+(?::\d+)?: internal compiler error: "
    rb"(?:Segmentation fault|Illegal instruction|Bus error)\b"
)
REBUILD = (
    b"\n--- ALECE clean build after internal compiler crash, jobs=2 or fewer ---\n"
)


def recovery_record(raw, code, jobs):
    """Ordinary build failures are final. Preserve both attempts on a compiler crash."""
    if not code or REBUILD in raw or not CRASH.search(raw):
        return {}
    return {
        "first_exit": code,
        "first_jobs": jobs,
        "jobs": min(2, max(1, jobs // 2)),
        "first_sha256": sha256(raw).hexdigest(),
    }


def verify_build_log(root, result):
    log = root / "build.log"
    recovery = result.get("recovery")
    if not log.exists() and not recovery and result.get("status") != "compiled":
        return
    require(log.is_file() and log.stat().st_size <= 32_000_000, "编译记录缺失或过大")
    first, marker, second = log.read_bytes().partition(REBUILD)
    if not marker and "recovery" not in result:
        return
    require(
        marker
        and second.strip()
        and REBUILD not in second
        and isinstance(recovery, dict)
        and type(recovery.get("first_exit")) is int
        and recovery["first_exit"] != 0
        and type(recovery.get("first_jobs")) is int
        and 1 <= recovery["first_jobs"] <= 6
        and recovery
        == recovery_record(first, recovery["first_exit"], recovery["first_jobs"])
        and (
            (result["status"] == "compiled" and not CRASH.search(second))
            or result["status"] == "failed"
        ),
        "编译恢复记录与首次故障或复编日志不符",
    )


def run_compiler(exe, target, project, env, log, jobs):
    return subprocess.run(
        [str(exe), "run", "-e", target, "--jobs", str(jobs)],
        cwd=project,
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        env=env,
        timeout=900,
        check=False,
    ).returncode


def compiler_environment():
    keys = {
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PATH",
        "PATHEXT",
        "COMSPEC",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
        "PLATFORMIO_CORE_DIR",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in keys}
    env["PYTHONUTF8"] = "1"
    return env


def build(spec, source):
    """Recreate every compile input in isolation. Never run an imported project."""
    exe = compiler()
    if not exe:
        return {"status": "unavailable"}
    env = compiler_environment()
    with TemporaryDirectory(prefix="alece-fw-") as tmp:
        project = Path(tmp) / "source"
        info = generate(spec, project)
        target = {
            "controls": "controls",
            "sound": "sound",
            "input_diagnostic": "diagnostic",
        }[info["scope"]]
        originals = {
            f.relative_to(project): f.read_bytes()
            for f in project.rglob("*")
            if f.is_file()
        }

        verify_sources(source, originals)
        path = source / "build.log"
        jobs = build_jobs()
        with path.open("xb") as log:
            code = run_compiler(exe, target, project, env, log, jobs)
        return finish_build(
            exe,
            target,
            project,
            env,
            source,
            originals,
            code,
            jobs,
            info["scope"],
            console=console_target(spec),
        )


def finish_build(
    exe, target, project, env, source, originals, code, jobs, scope, *, console=None
):
    """Run at most one verified, clean recovery. No user or provider interaction."""
    path = source / "build.log"
    verify_sources(source, originals, built=True)
    extra = {}
    if code and (recovery := recovery_record(path.read_bytes(), code, jobs)):
        extra["recovery"] = recovery
        # Windows TEMP can be an 8.3 alias. Resolve the trusted parent once,
        # then still reject links or redirected entries inside the new tree.
        project = project.parent.resolve(strict=True) / "clean"
        project.mkdir()
        for name, content in originals.items():
            (project / name).parent.mkdir(exist_ok=True, parents=True)
            (project / name).write_bytes(content)
        verify_sources(project, originals)
        with path.open("ab") as log:
            log.write(REBUILD)
            log.flush()
            try:
                code = run_compiler(exe, target, project, env, log, recovery["jobs"])
            except (OSError, subprocess.SubprocessError) as exc:
                reason = type(exc).__name__
                log.write(
                    ("\n--- ALECE recovery stopped: " + reason + " ---\n").encode(
                        "ascii"
                    )
                )
                return {"status": "failed", "reason": reason, **extra}
        verify_sources(source, originals, built=True)
    if code:
        return {"status": "failed", "exit_code": code, **extra}
    require(
        all((project / f).read_bytes() == raw for f, raw in originals.items()),
        "编译期间隔离副本发生变化",
    )
    build_dir = project / ".pio/build" / target
    if console:
        header = (build_dir / "config/sdkconfig.h").read_text("utf8")
        values = check_console_build(header, console)
        extra["native_console"] = values
    binaries = {}
    for name in ("firmware.bin", "bootloader.bin", "partitions.bin"):
        file = build_dir / name
        require(0 < file.stat().st_size <= 32_000_000, "缺少编译产物")
        raw = file.read_bytes()
        with (source / name).open("xb") as out:
            out.write(raw)
        binaries[name] = {"size": len(raw), "sha256": sha256(raw).hexdigest()}
    if console:
        with (source / "console-build.h").open("x", encoding="ascii") as stream:
            for key, value in values.items():
                stream.write(f"#define CONFIG_{key} {value}\n")
    return {
        "status": "compiled",
        "binaries": binaries,
        **extra,
        "flashed": False,
        "scope": scope,
    }


def bindings(spec):
    parts = {p["ref"]: p for p in spec["items"]}
    controls = electrical.study_controls(spec)
    found = {}
    nets = set()
    for pin, signal in spec["signals"].items():
        ref, n = pin.split(".")
        d = parts[ref]
        profile = som_catalog.CATALOG.get(d["mpn"])
        require(
            profile
            and profile.pins == d["labels"]
            and profile.code == d["code"]
            and profile.package == d["package"],
            "未核实的固件引脚",
        )
        net = signal["net"]
        require(net and d["pins"][n] == net and net not in nets, "固件网络不一致")
        nets.add(net)
        if n not in profile.digital:
            if int(n) in profile.usb_pads or pin in controls:
                continue
            raise ValueError("专用脚不可自动配置")
        found[net] = int(profile.pins[n][2:])
    return found


def module(spec):
    modules = [
        som_catalog.CATALOG[d["mpn"]]
        for d in spec["items"]
        if d["mpn"] in som_catalog.CATALOG
    ]
    require(len(modules) == 1 and modules[0].build_board, "缺少编译目标")
    return modules[0]


def switch_inputs(spec, pins):
    keys = {}
    high = []
    chip = next(d for d in spec["items"] if d["mpn"] in som_catalog.CATALOG)
    rail = electrical.named(chip)["3V3"]
    branches, errors = series_inputs.inspect(spec["items"])
    require(not errors, "；".join(errors))
    if "electrical_review" in spec:
        require(
            spec["electrical_review"].get("series_inputs", {}) == branches,
            "串联输入与复位支路证据发生变化",
        )
    for net, number in pins.items():
        linked = [(pin, row) for pin, row in branches.items() if row["net"] == net]
        if linked:
            pin, row = linked[0]
            require(
                len(linked) == 1
                and row["kind"] == "input"
                and pin.split(".")[0] == chip["ref"]
                and chip["labels"][pin.split(".")[1]] == f"IO{number}"
                and row["switch"] not in keys,
                "串联输入与固件 GPIO 不符或误用了复位键",
            )
            keys[row["switch"]] = number
            continue
        controls = [
            d
            for d in spec["items"]
            if re.fullmatch(r"(SW|KEY|BTN)\d+", d["ref"]) and net in d["pins"].values()
        ]
        if not controls:
            continue
        ends = set(controls[0]["pins"].values())
        positive = ends == {net, rail}
        require(
            len(controls) == 1
            and electrical.switch_matches(controls[0], controls[0])
            and electrical.switch_valid(controls[0])
            and (ends == {net, "GND"} or positive)
            and list(chip["pins"].values()).count(net) == 1,
            "非独立逻辑输入触点",
        )
        pulls = 0
        for d in spec["items"]:
            if net not in d["pins"].values() or d in controls or d is chip:
                continue
            ends = set(d["pins"].values())
            if (
                re.fullmatch(r"R\d+", d["ref"])
                and len(d["pins"]) == 2
                and ends == {net, "GND" if positive else rail}
            ):
                pulls += 1
                require(
                    pulls == 1
                    and (nominal.value_in_si(d.get("nominal"), "Ω") or 0) >= 1000,
                    "按键偏置异常",
                )
                if positive:
                    pref = component_preferences.GROUPS["resistors"].parts.get(d["mpn"])
                    require(
                        pref
                        and pref.code == d["code"]
                        and d.get("nominal") == pref.nominal == "10kΩ"
                        and (d.get("maker"), d.get("package"))
                        == component_preferences.SUPPLIER[pref.code]
                        and d.get("footprint") == "50b4943912284dab97752312e589e9e2"
                        and d["labels"] == {"1": "1", "2": "2"},
                        "按键下拉身份不符",
                    )
            else:
                require(
                    not positive
                    and re.fullmatch(r"C\d+", d["ref"])
                    and len(d["pins"]) == 2
                    and ends == {net, "GND"}
                    and nominal.value_in_si(d.get("nominal"), "F"),
                    "按键网络另有负载",
                )
        if positive:
            require(
                pulls == 1
                and rail
                and rail != "GND"
                and electrical.source_rails({d["ref"]: d for d in spec["items"]})
                == [rail],
                "高有效输入缺少已核实的下拉或电源",
            )
            high.append(controls[0]["ref"])
        keys[controls[0]["ref"]] = number
    require(keys and len(set(keys.values())) == len(keys), "无可核实的输入组")
    return dict(sorted(keys.items())), sorted(high)


def switches(spec, pins):
    return switch_inputs(spec, pins)[0]


def contact_notes(spec):
    """Reconcile stale polarity instructions with the physical input table.

    This is read-only, including on PCB-only designs. Do not assert that
    firmware was generated, that internal bias is active, or that a level was measured.
    """
    try:
        keys, high = switch_inputs(spec, bindings(spec))
        service = {v.get("switch") for v in electrical.study_controls(spec).values()}
    except (KeyError, ValueError, StopIteration):
        return
    switches = {p["ref"] for p in spec["items"] if p["mpn"] in electrical.SWITCHES}
    if set(keys) != switches - service:
        return
    low = sorted(set(keys) - set(high))
    details = []
    if low:
        details.append("、".join(low) + " 按下接地，低电平有效，松开时须有上拉。")
    if high:
        details.append(
            "、".join(high) + " 按下接逻辑电源，高电平有效，松开时由外部电阻下拉。"
        )
    explanation = (
        "按实际开关触点核对，"
        + "".join(details)
        + "需逐键验证松开电平、按下电平和消抖。"
    )
    notes = []
    for original in spec["notes"]:
        relevant = re.search(
            r"按键|按钮|[\u4e00-\u9fff]键|按下|轻触|button|key press|switch input",
            original,
            re.IGNORECASE,
        )
        # A general statement about polarity is unsafe when inputs differ.
        high_claim = re.search(
            r"高(?:电平)?有效|按下(?:时)?接\s*(?:3[.V]3|电源|VCC|VDD)|外部下拉|active[ -]?high",
            original,
            re.IGNORECASE,
        )
        low_claim = re.search(
            r"低(?:电平)?有效|按下(?:时)?接(?:地|GND)|active[ -]?low",
            original,
            re.IGNORECASE,
        )
        mentioned = set(
            re.findall(
                r"(?<![A-Z0-9_])(?:SW|KEY|BTN)\d+(?![A-Z0-9_])", original.upper()
            )
        )
        if (
            relevant
            and not re.search(
                r"启动|复位|下载|维护|上电采样|boot|reset|download",
                original,
                re.IGNORECASE,
            )
            and mentioned <= keys.keys()
            and (
                high_claim
                and (not mentioned and low or mentioned.intersection(low))
                or low_claim
                and (not mentioned and high or mentioned.intersection(high))
            )
        ):
            spec["electrical_review"]["note_conflicts"].append(
                {"original": original, "actual": [explanation]}
            )
            notes.append(explanation)
        else:
            notes.append(original)
    spec["notes"] = list(dict.fromkeys(notes))


def control_plan(spec, keys, pins, *, historical=False):
    interaction = spec.get("interaction") or {}
    states = interaction.get("states")
    require(states, "没有与当前接线一起核对的按键和指示灯动作表")
    items = spec["items"]
    lights = dict(sorted(electrical.indicator_paths(items, pins).items()))
    service = {s["switch"] for s in electrical.study_controls(spec).values()}
    require(
        set(keys)
        == {p["ref"] for p in items if p["mpn"] in electrical.SWITCHES} - service
        and set(lights)
        == {p["ref"] for p in items if p["mpn"] in electrical.INDICATORS}
        and all(d["screened"] for d in lights.values())
        and {d["gpio"] for d in lights.values()} | set(keys.values())
        == set(pins.values())
        and len(keys) + len(lights) == len(pins) == len(set(pins.values()))
        and not spec["electrical_review"]["addresses"]
        and electrical.supply_capacity(items)["status"] == "review",
        "有未核实的输入、输出、限流或供电条件",
    )
    # Only the read-only comparison with a closed historical project may
    # reproduce its old interpretation. Generation and compilation always
    # apply the current requirements, even when given a pre-upgrade design.
    legacy = (
        historical
        and "timing_checks" not in interaction
        and spec.get("layout_version") in (10, 11, 12, 13)
    )
    interaction_program.validate(
        states, keys, lights, interaction["description"], check_restart=not legacy
    )
    if not legacy:
        interaction_program.verify_indication(
            states, [p for p in items if p["ref"] in lights], interaction["description"]
        )
    require(
        all(sum(lights[r]["upper_ma"] for r in s["lit"]) <= 20 for s in states),
        "同时点亮的指示灯超出固件输出初筛预算",
    )
    if not historical or "event_checks" in interaction:
        button_events.classify(states, keys, interaction["description"])
    return lights, states


def event_mode(spec, states, keys):
    interaction = spec["interaction"]
    if "event_checks" not in interaction:
        return {}
    require(
        type(interaction["event_checks"]) is int and interaction["event_checks"] == 1,
        "未知的按键事件复核版本",
    )
    mode = button_events.classify(states, keys, interaction["description"])
    outputs = {p["ref"] for p in spec["items"] if p["mpn"] in electrical.INDICATORS}
    pairs = (
        button_events.lamp_pairs(states, keys, outputs) if mode == "combined" else {}
    )
    return {"event_mode": mode, **({"lamp_pairs": pairs} if pairs else {})}


def preview(spec, *, historical=False):
    """Show the actual set of verified actions before creating any files."""
    try:
        module(spec)
        console = console_target(spec)
        pins = bindings(spec)
        keys, high = switch_inputs(spec, pins)
    except ValueError as exc:
        return {"scope": "unavailable", "reason": str(exc)}
    channel = {"native_console": console} if console else {}
    if spec.get("voices") or spec["electrical_review"].get("headphone_paths"):
        try:
            voices = sound_program.validate(spec.get("voices"), keys)
            route = codec_output.route(spec, keys, pins)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            return {
                **channel,
                "scope": "input_diagnostic",
                "reason": str(exc) if type(exc) is ValueError else "音频路径证据不完整",
            }
        return {
            **channel,
            "scope": "sound",
            **({"active_high": high} if high else {}),
            "inputs": keys,
            "route": route,
            "voices": voices,
            "actions": [
                f"{v['key']} · {v['name']} · {v['duration_ms']} ms" for v in voices
            ],
        }
    try:
        lights, states = control_plan(spec, keys, pins, historical=historical)
    except ValueError as exc:
        return {**channel, "scope": "input_diagnostic", "reason": str(exc)}
    return {
        **channel,
        "scope": "controls",
        **({"active_high": high} if high else {}),
        "states": len(states),
        **event_mode(spec, states, keys),
        "inputs": keys,
        "outputs": lights,
        "actions": interaction_program.summary(states),
    }


def project_settings(profile, target):
    return (
        f"[env:{target}]\nplatform = espressif32\nframework = espidf\n"
        f"board = {profile.build_board}\nboard_upload.flash_size = {profile.flash_mb}MB\n"
    )


def write_project(root, profile, target, pins, controls):
    root.mkdir(parents=True, exist_ok=False)
    (root / "src").mkdir()
    (root / "bindings.json").write_text(json.dumps(pins, indent=2), "utf8")
    (root / "controls.json").write_text(
        json.dumps(controls, indent=2, ensure_ascii=False), "utf8"
    )
    (root / "platformio.ini").write_text(project_settings(profile, target), "utf8")


def idle_setup(spec):
    if not spec.get("idle_inputs"):
        return {}, ""
    idle = unused_pins.idle_inputs(spec["items"])
    require(
        idle
        and all(spec["open_rules"].get(key) == detail for key, detail in idle.items()),
        "闲置输入与引脚记录不一致",
    )
    mask = " | ".join(
        f"(1ULL << GPIO_NUM_{detail['gpio']})" for detail in idle.values()
    )
    return {"unused_inputs": idle}, (
        "    // Ordinary unused pins only, never boot, USB, console or debug pins.\n"
        "    gpio_config_t idle = {.mode = GPIO_MODE_INPUT, .pull_down_en = GPIO_PULLDOWN_ENABLE,\n"
        f"        .pin_bit_mask = {mask}" + "};\n"
        "    ESP_ERROR_CHECK(gpio_config(&idle));\n"
    )


def require_requested_actions(spec, info):
    """Keep diagnostics available while refusing to substitute them for agreed actions."""
    expected = (
        "sound" if "voices" in spec else "controls" if "interaction" in spec else None
    )
    if expected:
        require(
            info.get("scope") == expected,
            "本次要求的固件功能未通过检查，不能用输入诊断替代。"
            + info.get("reason", "固件范围与动作表不符"),
        )


def generate(spec, root):
    info = preview(spec)
    require_requested_actions(spec, info)
    console = console_target(spec)
    high = info.get("active_high", [])
    levels = {"active_high": high} if high else {}
    if info["scope"] == "controls":
        pins = bindings(spec)
        keys = switches(spec, pins)
        lights, states = control_plan(spec, keys, pins)
        unused, setup = idle_setup(spec)
        write_project(
            root,
            module(spec),
            "controls",
            pins,
            {
                "inputs": keys,
                **levels,
                "outputs": lights,
                "states": states,
                **event_mode(spec, states, keys),
                "hardware_only": electrical.study_controls(spec),
                **unused,
            },
        )
        (root / "src/control.h").write_text(
            interaction_program.header(
                states, keys, lights, combined=info.get("event_mode") == "combined"
            ),
            "utf8",
        )
        (root / "src/main.c").write_text(
            interaction_program.main(keys, lights, setup, high), "utf8"
        )
        note = (
            "按键与指示灯控制程序。消抖 25 ms。上电按住的键须先松开。\n"
            + button_events.description(info.get("event_mode"))
            + "\n"
            + "时间由开机后的单调时钟计算，断电后回到状态 0。实际延时取决于时钟和调度。\n"
            + "\n".join(info["actions"])
            + "\n"
        )
    elif info["scope"] == "sound":
        unused, setup = idle_setup(spec)
        pins = bindings(spec)
        route = info["route"]
        write_project(
            root,
            module(spec),
            "sound",
            pins,
            {
                "inputs": info["inputs"],
                **levels,
                "voices": info["voices"],
                "route": route,
                "hardware_only": electrical.study_controls(spec),
                **unused,
            },
        )
        sound_program.write_bank(root, info["voices"])
        (root / "src/player.h").write_text(sound_program.PLAYER, "utf8")
        (root / "src/main.c").write_text(
            sound_program.main(info["inputs"], route, setup, high), "utf8"
        )
        note = (
            "按键短音合成程序，按下触发，按住不连发，可同时发声。上电按住的键须先松开。\n"
            "1 ms 音频块，连续 4 次按下触发，8 次松开后重新允许触发。同一键重按时交叉淡化。\n"
            f"音频由 {route['ref']} 的 {'/'.join(route['output'])} 送至 {route['jack']}，左右同声。仅按已复核的输出组配置。\n"
            "48 kHz，双声道 32 位时隙，MCLK 12.288 MHz，BCLK 3.072 MHz。寄存器写入后回读，失败时停止并尝试静音。\n"
            "输出级上电瞬态、实际负载、音量和耳机安全性未经实测。请先由专业人员用假负载和仪表验证，勿佩戴耳机试机。\n"
            + "\n".join(info["actions"])
            + "\n"
        )
    else:
        high = diagnostic(spec, root)
        note = "仅为输入诊断，尚未实现产品功能。" + info["reason"] + "。\n"
    if console:
        (root / "sdkconfig.defaults").write_text(CONSOLE_DEFAULTS, "utf8")
        main = root / "src/main.c"
        main.write_text(console_guard(console) + main.read_text("utf8"), "utf8")
        note += (
            "使用原生 USB Serial/JTAG 主控制台，无独立串口桥。"
            "若复用旧项目，请检查实际 sdkconfig，不能只启用辅助输出。"
            "未验证实物枚举、日志收发、下载或调试。\n"
        )
    note += (
        "按下为高电平的输入为 " + "、".join(high) + "，其余操作键按下为低电平。\n"
        if high
        else "操作键按下为低电平。\n"
    )
    (root / "README.txt").write_text(
        note + "bindings.json 和 controls.json 记录引脚与用途。复位和下载由硬件控制。\n"
        "可在此目录用 PlatformIO 的 pio run 编译。此处未烧录，未实测。请先复核电气和装配风险。\n",
        "utf8",
    )
    return {"status": "generated", **info}


def diagnostic_sources(spec):
    pins = bindings(spec)
    inputs, high = switch_inputs(spec, pins)
    keys = list(inputs.values())
    probes = []
    for address in spec["electrical_review"]["addresses"]:
        scl, sda, addr = address["scl"], address["sda"], address["address"]
        require(
            scl in pins
            and sda in pins
            and scl != sda
            and not {pins[scl], pins[sda]} & set(keys)
            and type(addr) is int
            and 8 <= addr <= 119,
            "控制总线地址或引脚不符",
        )
        probes.append(f"    probe(GPIO_NUM_{pins[scl]}, GPIO_NUM_{pins[sda]}, {addr});")
    unused, setup = idle_setup(spec)
    controls = {
        "input_gpio": keys,
        **({"active_high": high, "inputs": inputs} if high else {}),
        "hardware_only": electrical.study_controls(spec),
        "addresses": spec["electrical_review"]["addresses"],
        **unused,
    }
    source = (
        """// Input diagnostic only. No codec output, audio assets or flash commands.
#include <stdio.h>
#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
static const gpio_num_t keys[] = {"""
        + ", ".join("GPIO_NUM_" + str(k) for k in keys)
        + """};
static void __attribute__((unused)) probe(gpio_num_t scl, gpio_num_t sda, uint16_t address) {
    i2c_master_bus_config_t cfg = {
        .i2c_port = -1, .sda_io_num = sda, .scl_io_num = scl,
        .clk_source = I2C_CLK_SRC_DEFAULT, .glitch_ignore_cnt = 7
    };
    i2c_master_bus_handle_t bus;
    esp_err_t status = i2c_new_master_bus(&cfg, &bus);
    if (status == ESP_OK) {
        status = i2c_master_probe(bus, address, 100);
        ESP_ERROR_CHECK(i2c_del_master_bus(bus));
    }
    printf("I2C address 0x%02x: %s\\n", address, esp_err_to_name(status));
}
void app_main(void) {
"""
        + setup
        + "\n".join(probes)
        + (
            "\n" + key_inputs.setup(inputs, high)
            if high
            else """
    gpio_config_t config = {.mode = GPIO_MODE_INPUT, .pull_up_en = GPIO_PULLUP_ENABLE};
    for (size_t i=0; i<sizeof(keys)/sizeof(keys[0]); ++i)
        config.pin_bit_mask |= 1ULL << keys[i];
    ESP_ERROR_CHECK(gpio_config(&config));
"""
        )
        + """
    unsigned long long last = ~0ULL, previous = ~0ULL;
    for (;;) {
        unsigned long long pressed = 0;
        for (size_t i=0; i<sizeof(keys)/sizeof(keys[0]); ++i)
            if ("""
        + key_inputs.pressed(high, "i")
        + """) pressed |= 1ULL << keys[i];
        if (pressed == previous && pressed != last) {
            printf("pressed GPIO mask=%llx\\n", pressed);
            last = pressed;
        }
        previous = pressed;
        vTaskDelay(1);
    }
}
"""
    )
    return pins, controls, source


def diagnostic(spec, root):
    pins, controls, source = diagnostic_sources(spec)
    write_project(root, module(spec), "diagnostic", pins, controls)
    (root / "src/main.c").write_text(source, "utf8")
    return controls.get("active_high", [])
