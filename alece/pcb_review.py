"""Read-only IPC between saved LCEDA evidence, the desk, and board rules."""

import argparse
import json
import sys
from hashlib import sha256
from pathlib import Path

from . import project_use
from .board_rules import BOARD_BYTES, JLC, check, evaluate, num, sequence, text

MAX_BOARD = BOARD_BYTES
MAX_RULES = 512_000


def unique(pairs):
    result = {}
    for k, v in pairs:
        check(k not in result, "JSON 包含重复字段。")
        result[k] = v
    return result


def invalid(_):
    raise ValueError("JSON 数值无效。")


def parse(raw):
    return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)


def mm(value):
    return round(num(value, signed=True) * 0.0254, 7)


def pad(n, shape, hole, plated, xy, centered=None):
    result = {"id": str(n), "xy": xy, "kind": "unknown"}
    if (
        shape
        and len(shape) >= 3
        and shape[0] in ("RECT", "ROUND", "ELLIPSE", "OVAL", "ROUNDRECT")
    ):
        result["size"] = [mm(shape[1]), mm(shape[2])]
    if hole is None:
        result["kind"] = "smd"
    elif type(plated) is bool and hole[0] == "ROUND" and len(hole) > 1:
        result.update(kind="pth" if plated else "npth", hole=mm(hole[1]))
        if centered is not None:
            result["centered"] = centered
    elif type(plated) is bool and hole[0] in ("SLOT", "OVAL") and len(hole) >= 3:
        result.update(
            kind="slot" if plated else "npth_slot",
            slot=sorted([mm(hole[1]), mm(hole[2])]),
        )
    return result


def identity(part, props):
    for key, prop in [
        ("mpn", "Manufacturer Part"),
        ("code", "Supplier Part"),
        ("package", "Supplier Footprint"),
    ]:
        if props.get(prop):
            check(key not in part or part[key] == props[prop], "器件回读与物料号冲突。")
            part[key] = props[prop]
    return part


def measured_pad(p, ref, gaps):
    if not isinstance(p, dict):  # Earlier station snapshots only stored [number, net].
        return {"id": str(p[0]), "kind": "unknown"}
    number = str(p["number"])
    unknown = {"id": number, "kind": "unknown"}
    if "hole" not in p:
        return unknown
    # On 4.1.128 getState_Hole can return a diameter on top-layer polygons
    # that LCEDA's own flying probe export classifies as SMD. Never invent a drill.
    valid_layer = (
        p.get("layer") in (1, 2) if p["hole"] is None else p.get("layer") == 12
    )
    if not valid_layer:
        gaps.append(
            f"{ref}.{number} 的层与孔信息不一致或不完整，请核对原生钻孔和飞针文件。"
        )
        return unknown
    centered = None
    if p.get("dx") is not None and p.get("dy") is not None:
        # Do not round an offset to zero or assume missing data is zero.
        centered = num(p["dx"], signed=True) == num(p["dy"], signed=True) == 0
    return pad(
        number,
        p.get("shape"),
        p["hole"],
        p.get("plated"),
        [mm(p["x"]), mm(p["y"])],
        centered,
    )


def observed(o):
    check(
        isinstance(o, dict) and "placed" in o and "pcb" in o,
        "需要 LCEDA observe.json、.epcb2 或 alece.pcb/1 数据。",
    )
    current = "pad_geometry_version" in o
    if current:
        check(
            type(o["pad_geometry_version"]) is int and o["pad_geometry_version"] == 1,
            "无法识别此版本的焊盘测量。",
        )
        check(
            {"stack", "enabled", "pad_count", "mounts"} <= o.keys(), "原生回读不完整。"
        )
    props = {}
    parts = []
    gaps = []
    b = {"schema": "alece.pcb/1", "units": "mm", "components": parts, "gaps": gaps}
    for comp in o["pcb"]["components"].values():
        a = comp["props"]
        ref = text(a["Designator"])
        check(ref not in props, "回读位号重复。")
        props[ref] = a
    for c in sequence(o["placed"]):
        ref = c["ref"]
        check(ref in props, "放置记录缺少对应器件。")
        part = {"ref": ref, "pads": []}
        if c.get("code"):
            part["code"] = c["code"]
        parts.append(identity(part, props.pop(ref)))
        pins = sequence(c["pads"])
        if "geometry" in c:
            geometry = sequence(c["geometry"])
            check(
                pins == [[p["number"], p["net"]] for p in geometry],
                "焊盘测量与原生引脚网络不一致。",
            )
            pins = geometry
        if current:
            check(all(type(p) is dict for p in pins), "原生焊盘测量缺失。")
        part["pads"] = [measured_pad(p, ref, gaps) for p in pins]
    check(not props, "器件清单与放置数量不一致。")
    if "mounts" in o:
        b["mounts"] = []
        for p in o["mounts"]:
            if p.get("plated") is False and p.get("hole") and p["hole"][0] == "ROUND":
                b["mounts"].append(mm(p["hole"][1]))
            else:
                gaps.append("有非圆形或未识别的独立孔。")
    if "pad_count" in o:
        check(
            o["pad_count"]
            == sum(len(c["pads"]) for c in parts) + len(o.get("mounts", [])),
            "焊盘总数不符。",
        )
    layers = [
        x["layerId"]
        for x in o.get("stack", {}).get("layers", [])
        if x.get("kind") == "copper"
    ]
    if current:
        check(layers, "未能确认工程铜层。")
    if layers:
        check(
            len(set(layers)) == len(layers)
            and set(o.get("enabled", layers)) == set(layers),
            "叠层记录不一致。",
        )
        b["layers"] = len(layers)
    copper = o.get("copper", {})
    if "lines" in copper:
        b["tracks"] = [mm(line["lineWidth"]) for line in copper["lines"]]
        check(
            o.get("traces", len(b["tracks"])) == len(b["tracks"]),
            "走线回读数量不一致。",
        )
    elif o.get("traces") == 0:
        b["tracks"] = []
    if "vias" in copper:
        check(
            o.get("vias", len(copper["vias"])) == len(copper["vias"]),
            "过孔回读数量不一致。",
        )
        b["vias"] = [
            [mm(v["holeDiameter"]), mm(v["diameter"])]
            for v in copper["vias"]
            if v.get("viaType") == 0
        ]
        if len(b["vias"]) != len(copper["vias"]):
            gaps.append("非普通通孔过孔待核对。")
    elif o.get("vias") == 0:
        b["vias"] = []
    return b


def review(raw, config=None, *, candidate=False, name=None):
    check(
        isinstance(raw, bytes) and 0 < len(raw) <= MAX_BOARD, "文件为空或超过 12 MB。"
    )
    data = raw.decode("utf-8-sig")
    source = "alece.pcb/1"
    testing = False
    if "||" in data.partition("\n")[0] and "DOCHEAD" in data.partition("\n")[0]:
        from .eda.native_pcb import decode

        b = decode(data)
        testing = project_use.marked_board(raw)
        source = "LCEDA .epcb2"
    else:
        b = parse(data)
        testing = project_use.is_test_project(b)
        if type(b) is not dict or "schema" not in b:
            b = observed(b)
            source = "LCEDA observe"
    report = _report(b, raw, source, config, candidate, name)
    return project_use.mark_report(report) if testing else report


def _report(b, raw, source, config, candidate, name):
    if config is None:
        config = {}
    check(type(config) is dict, "规则须为 JSON 对象。")
    # A custom process has an applicability domain, not evidence of the stack.
    # Only explicitly stated input assumptions may fill missing construction data.
    config = config.copy()
    supplied = config.pop("assume", {})
    check(
        type(supplied) is dict
        and supplied.keys() <= {"material", "outer_oz", "thickness"},
        "可补充板材、铜厚和板厚；不可覆盖板层。",
    )
    check(not candidate or not supplied, "预设工艺与手填板材参数不能混用。")
    check(not (supplied.keys() & b.keys()), "不能覆盖已有的板材或厚度。")
    b.update(supplied)
    assumptions = supplied.copy()
    if candidate:
        check("process" not in config, "不能同时使用自定义工艺和预设工艺。")
        config = config | {"process": "jlc-2l"}
        for k in ("material", "thickness", "outer_oz"):
            if k not in b:
                b[k] = assumptions[k] = JLC[k]
    result = evaluate(b, config)
    if config.get("process") is not None and not result["process"]:
        assumptions = {}
    if name:
        result["board"] = text(name)
    return result | {
        "input_sha256": sha256(raw).hexdigest(),
        "source": source,
        "assumptions": assumptions,
    }


def load(path, limit):
    check(path.is_file() and 0 < path.stat().st_size <= limit, "文件为空或过大。")
    with path.open("rb") as f:
        raw = f.read(limit + 1)
    check(len(raw) <= limit, "文件过大。")
    return raw


def review_project(core, config=None, *, candidate=False, name=None):
    """Only for versions already authenticated by the workbench. Never start CAD here."""
    roots = (core, core / "execution")
    boards = [(r, f) for r in roots for f in (r / "project").rglob("*.epcb2")]
    snapshots = [r / "observe.json" for r in roots if (r / "observe.json").exists()]
    check(
        len(boards) <= 1 and len(snapshots) <= 1, "找到多块 PCB，请单独选择一份板文件。"
    )
    check(boards or snapshots, "此版本没有可核对的 PCB。")
    if snapshots:
        snapshot = snapshots[0]
        check(
            not boards or boards[0][0] == snapshot.parent,
            "回读与板文件不属于同一版本。",
        )
        check(snapshot.resolve() == snapshot, "请选择本地原件。")
        raw = load(snapshot, MAX_BOARD)
        data = parse(raw)
        check(type(data) is dict and {"pcb", "placed"} <= data.keys(), "不是工程回读。")
        # Older versions recorded either net pairs alone or pads without a stack.
        # A current snapshot that fails verification must not trigger fallback.
        if "pad_geometry_version" in data or not boards:
            return project_use.test_project_status(data, core) | _report(
                observed(data),
                raw,
                "LCEDA CLI · 已保存的工程回读",
                config,
                candidate,
                name,
            )
    board = boards[0][1]
    check(board.resolve() == board, "请选择本地原件。")
    result = review(load(board, MAX_BOARD), config, candidate=candidate, name=name)
    return (
        result
        | {"source": "LCEDA .epcb2 · 旧版工程缺少完整回读"}
        | project_use.test_project_status(path=core)
    )


def run(argv=None):
    parser = argparse.ArgumentParser(description="只读 PCB 图纸与工艺核对；不会下单。")
    parser.add_argument("file", type=Path)
    parser.add_argument("--rules", type=Path)
    parser.add_argument(
        "--jlc-2l", action="store_true", help="按双层 FR4 1 oz / 1.6 mm 候选工艺筛查"
    )
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    try:
        cfg = parse(load(args.rules, MAX_RULES)) if args.rules else {}
        result = review(
            load(args.file, MAX_BOARD), cfg, candidate=args.jlc_2l, name=args.file.name
        )
        result.update(project_use.test_project_status(path=args.file.parent))
        output = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        if args.out:
            with args.out.open("x", encoding="utf8", newline="\n") as out:
                out.write(output + "\n")
        else:
            print(output)
        return {"checked": 0, "pending": 3, "blocked": 2}[result["state"]]
    except (
        KeyError,
        IndexError,
        AttributeError,
        ValueError,
        TypeError,
        RecursionError,
        OSError,
        OverflowError,
    ) as exc:
        print(
            "核对失败："
            + (
                str(exc)
                if type(exc) is ValueError
                else "请检查文件格式、大小和输出路径（不能覆盖已有文件）。"
            ),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(run())
