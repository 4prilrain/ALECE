"""One-shot, copy-only transfer from a reviewed local sheet into a blank LCEDA PCB."""

import json
from hashlib import sha256
from shutil import copyfile

from . import active_sheet, pad_check
from .eda.client import LCEDA, event, write
from .sheet import require
from .workflow import fingerprint, read

SCHEMA = "alece.pcb-import/1"


def _files(root):
    project = root / "project"
    paths = [
        root / f
        for f in ("transfer.json", "observe.json", "sessions.json", "review.json")
    ]
    paths.extend(p for p in project.rglob("*") if not p.is_dir())
    require(
        all(p.is_file() and p.resolve() == p for p in paths), "副本文件缺失或路径变化。"
    )
    return {
        p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
        for p in paths
    }


def _copy(root, dest, files):
    # Never copy arbitrary siblings, hidden editor state, CLI source or symlinks.
    dest.mkdir(parents=True, exist_ok=False)
    for name in files:
        src = root / name
        target = dest / name
        require(
            src.resolve() == src
            and src.is_relative_to(root)
            and src.is_file()
            and target.is_relative_to(dest)
            and target.resolve() == target,
            "源文件路径异常。",
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(src, target)
        require(
            sha256(target.read_bytes()).hexdigest() == files[name], "副本与原件不一致。"
        )


def conditions(wiring, design):
    """Separate signal coverage, declared external supplies and unproven performance."""
    graph = wiring["graph"]
    links = wiring["interfaces"]
    ports = graph["ports"]
    exposed = {}
    for p in design["parts"]:
        if p["ref"].startswith("J"):
            for n, net in p["pins"].items():
                exposed.setdefault(net, []).append(p["ref"] + "." + n)
    require(
        set(exposed) == set(ports) | set(graph["rails_mv"]),
        "排针没有完整承接外引网络。",
    )
    tasks = []

    def add(kind, status, text, names=()):
        tasks.append(
            {
                "kind": kind,
                "status": status,
                "text": text,
                "ports": [[k, exposed[k]] for k in names],
            }
        )

    if graph.get("controller"):
        resources = "、".join(
            dict.fromkeys(link["resource"] for link in graph["links"])
        )
        add(
            "主控",
            "connected",
            f"{graph['controller']} · {resources} 已分配 {links['connected']} 根信号。仅核对连接，未验证固件。",
        )
    else:
        digits = [
            k
            for k, v in ports.items()
            if v in ("bus", "input", "output") and not k.endswith("_CLKIN")
        ]
        if links["pending"]:
            add(
                "主控",
                "missing",
                f"{len(links['pending'])} 根信号仍待接入读出端。排针不是主控。",
                links["pending"],
            )
        else:
            add(
                "主控",
                "external",
                "按选择留给板外主控，需核实电平、脚序和读出能力。",
                digits,
            )
    rails = graph["rails_mv"]
    voltages = "、".join(f"{k} {v / 1000:g} V" for k, v in rails.items() if v)
    add(
        "供电",
        "external",
        voltages + "，共地。尚缺电源来源、峰值电流、压降和回流路径的核对。",
        rails,
    )
    for chip in graph["chips"]:
        ref = chip["ref"]
        analog = [
            k for k, v in ports.items() if v == "analog" and k.startswith(ref + "_")
        ]
        if analog:
            need = (
                "核对外部分流器的压降、功耗、开尔文取样和校准。"
                if chip["mode"] == "i2c"
                else "核对输入范围、共模、保护、驱动与抗混叠滤波。"
            )
            add(ref + " 输入", "external", need, analog)
    clocks = [k for k in ports if k == "MCLK" or k.endswith("_CLKIN")]
    if clocks:
        hz = wiring["settings"].get("controller", {}).get("clk_in_hz")
        add(
            "主时钟",
            "external",
            (f"计划外接 {hz / 1e6:g} MHz。" if hz else "尚未确定时钟源。")
            + "需验证与 SPI 时钟的同步、抖动和走线。",
            clocks,
        )
    if any(c["mode"] == "i2c" for c in graph["chips"]):
        add(
            "I²C 时序",
            "unverified",
            "按实际总线电容、上拉和目标速率核对上升时间、灌电流及地址。",
        )
    for r in links["rates"]:
        rate = r["wire_bps"]
        detail = f"至少 {rate:,.0f} bit/s。" if rate else "每路采样率未确定。"
        if rate and r["clock_hz"]:
            detail += f"完整帧占 SPI 名义带宽 {rate / r['clock_hz']:.1%}。"
        add(
            r["ref"] + " 吞吐",
            "unverified",
            detail + "尚未验证读出时序、缓冲和持续传输。",
        )
    return tasks


def io_conditions(io, design, devices):
    """Check the pre-drawing contract against reopened pins, not part placement."""
    labels = io["assignments"]
    state = io["check"]["state"]
    require(
        state in ("pending", "crossed", "matched")
        and state == design["io"]["state"]
        and labels == design["io"]["labels"]
        and len(labels) == io["keys"],
        "按键用途或对端约束已变化。",
    )
    expected = {p["ref"]: p for p in io["components"]}
    require(
        len(expected) == len(io["components"]) and expected.keys() == devices.keys(),
        "操作板器件数量变化。",
    )
    for ref, part in expected.items():
        require(
            devices[ref]["nets"] == part["pins"]
            and devices[ref]["code"] == part["code"],
            f"{ref} 与接线试算不一致。",
        )
    port = io["port"]
    pins = {str(i): p["net"] for i, p in enumerate(port["pins"], 1)}
    require(
        port["mv"] == 3300 and pins == devices["J1"]["nets"],
        "控制板电平或接口脚序不一致。",
    )
    header = {net: "J1." + n for n, net in pins.items()}
    require(
        len(header) == len(pins) and pins["1"] == "VIO" and pins["2"] == "GND",
        "控制板电源脚序异常。",
    )
    peer = {
        "pending": "还没有控制板接线资料，不能判断能否直插。",
        "crossed": "两端脚序不同，必须按信号转接，不能直插。",
        "matched": "所填脚序和电平匹配，仍需核实实物方向和驱动能力。",
    }[state]
    tasks = [
        {
            "kind": "控制板",
            "status": "external",
            "text": "外接 3.3 V、共地。" + peer,
            "ports": [[net, ["J1." + n]] for n, net in pins.items()],
        }
    ]
    for i, label in enumerate(labels, 1):
        net = f"KEY{i}"
        require(
            expected[f"SW{i}"]["pins"] == {"A": net, "B": "GND"} and net in header,
            f"SW{i} 的信号与用途不匹配。",
        )
        tasks.append(
            {
                "kind": f"SW{i} · {label}",
                "status": "unverified",
                "text": f"{net} → {header[net]}，按下为低。用途由板外程序实现。",
                "ports": [],
            }
        )
    for i in range(1, io["lights"] + 1):
        ref = f"D{i}"
        net = f"LED{i}"
        require(
            net in header
            and expected[ref]["pins"] == {"1": ref + "_A", "2": "GND"}
            and expected[f"R{len(labels) + i}"]["pins"] == {"1": net, "2": ref + "_A"},
            f"{ref} 限流支路不符。",
        )
        require(
            expected[ref]["labels"] == {"1": "A", "2": "K"}, f"{ref} 极性标记不符。"
        )
        tasks.append(
            {
                "kind": f"{ref} · 指示灯",
                "status": "unverified",
                "text": f"{net} → {header[net]}，高电平点亮。{ref}.1 为阳极 A，{ref}.2 为阴极 K。亮度和驱动电流待实测。",
                "ports": [],
            }
        )
    return tasks


def proposal(root, card, brief):
    # Replay the original receipt every time, including just before the first write.
    approved = active_sheet.restore(root, card, brief["approval"])
    require(not approved["warnings"], "请先处理原理图警告。")
    receipt = read(root / "receipt.json")
    design = read(root / "design.json")
    source = read(root / "observe.json")
    devices, footprints = pad_check.reference(root / "project", design, source)
    return {
        "approval": fingerprint(SCHEMA, brief["digest"], brief["source"], receipt),
        "parts": len(devices),
        "pads": approved["terminals"],
        "nc": approved["nc"],
        "footprints": len(footprints),
        "conditions": io_conditions(card["io_trial"], design, devices)
        if "io" in design
        else conditions(card["wiring"], design),
    }


def _proof(root, index, operation="transfer"):
    events = [
        json.loads(s) for s in (root / "events.jsonl").read_text("utf8").splitlines()
    ]
    require(
        [e["event"] for e in events]
        == ["approved", "open", "invoke", "closed", "open", "invoke", "closed"],
        "会话记录不完整。",
    )
    ids = []
    for i, step in ((1, operation), (4, "observe")):
        a, b, c = events[i : i + 3]
        require(
            a["project"] == index.name
            and b["operation"] == step
            and a["session"] == b["session"] == c["session"]
            and a["session"],
            "读写记录不一致。",
        )
        ids.append(fingerprint(a["session"]))
    require(ids[0] != ids[1], "不是独立回读。")
    return {"approval": events[0]["sha256"], "sessions": ids}


def review(path, proposal):
    root = path / "core"
    origin = path / "origin"
    project = root / "project"
    source = read(origin / "observe.json")
    design = read(origin / "design.json")
    devices, footprints = pad_check.reference(origin / "project", design, source)
    obs = read(root / "observe.json")
    transfer = read(root / "transfer.json")
    proof = read(root / "sessions.json")
    require(
        proof["approval"] == proposal["approval"]
        and len(set(proof["sessions"])) == len(proof["sessions"]) == 2
        and all(isinstance(s, str) and len(s) == 64 for s in proof["sessions"]),
        "缺少独立会话依据。",
    )
    require(
        transfer["identity"] == obs["identity"] and transfer["parts"] == len(devices),
        "导入和回读工程不一致。",
    )
    require(
        pad_check.document(project, ".eprj3").name
        == pad_check.document(origin / "project", ".eprj3").name,
        "入口已改变。",
    )
    for ext in (".esch2", ".ecfg", ".epan2"):
        require(
            pad_check.document(project, ext).read_bytes()
            == pad_check.document(origin / "project", ext).read_bytes(),
            "导入期间原理图或配套文档变化。",
        )
    result = pad_check.inspect(design, source, devices, footprints, project, obs)
    return {**result, "conditions": proposal["conditions"], "schema": SCHEMA}


def create(path, source, card, brief, progress):
    require(
        path.resolve() == path and not path.is_relative_to(source), "请选择独立目录。"
    )
    origin, root = path / "origin", path / "core"
    receipt = read(source / "receipt.json")
    require(
        brief["pad_approval"]
        == fingerprint(SCHEMA, brief["digest"], brief["source"], receipt),
        "原版在确认后变化。",
    )
    # Only whitelisted, verified files are used even if another process edits the project.
    require(receipt["files"] == active_sheet._files(source), "原件已变化。")
    _copy(source, origin, receipt["files"])
    write(origin / "receipt.json", receipt)
    plan = proposal(origin, card, brief)
    require(plan["approval"] == brief["pad_approval"], "确认已失效。")
    _copy(
        origin,
        root,
        {k: v for k, v in receipt["files"].items() if k.startswith("project/")},
    )
    index = pad_check.document(root / "project", ".eprj3")
    before = read(origin / "observe.json")
    devices, _ = pad_check.reference(
        origin / "project", read(origin / "design.json"), before
    )
    client = LCEDA(root, index)
    event(root, "approved", sha256=plan["approval"])
    progress("design", "正在副本中将原理图导入空白 PCB，不创建板框或走线。")
    with client.session("import") as writer:
        saved = client.invoke(
            "transfer",
            {"name": index.stem, "documents": before["identity"], "devices": devices},
        )
    progress("audit", "正在独立重开副本，比对实际焊盘、封装和逐脚网络。")
    with client.session("read") as reader:
        require(writer != reader, "没有独立回读会话。")
        client.invoke(
            "observe",
            {"name": index.stem, "expected": saved["identity"], "pad_check": True},
        )
    write(root / "sessions.json", _proof(root, index))
    result = review(path, plan)
    write(root / "review.json", result)
    write(root / "receipt.json", {"approval": plan["approval"], "files": _files(root)})
    return result


def restore(path, card, brief):
    root = path / "core"
    plan = proposal(path / "origin", card, brief)
    require(
        brief["pad_approval"] == plan["approval"]
        and read(root / "receipt.json")
        == {"approval": plan["approval"], "files": _files(root)},
        "PCB 副本或回读记录已变化。",
    )
    report = review(path, plan)
    require(report == read(root / "review.json"), "焊盘复算与回读结果不一致。")
    return report
