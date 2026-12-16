"""Compare approved schematic footprints with both PCB records and reopened physical pads."""

import json
from collections import Counter, defaultdict
from math import isfinite

from .sheet import require
from .verify import netlist

# Local footprint IDs are not system-library IDs. META.source is the link between them.
BINDINGS = ("Unique ID", "Device", "Footprint", "FootprintName")


def document(project, suffix):
    matches = list(project.rglob("*" + suffix))
    require(
        len(matches) == 1 and matches[0].resolve() == matches[0], "工程文档不唯一。"
    )
    return matches[0]


def records(path):
    """Only read embedded footprints and the actual PCB, not pads of other documents."""
    with path.open(encoding="utf-8-sig") as f:
        mode = uid = None
        for line in f:
            if not line.strip():
                continue
            header, sep, text = line.rstrip("\r\n").partition("||")
            require(sep, "文档记录不完整。")
            head = json.loads(header)
            kind = head["type"]
            text = text.removesuffix("|")
            if kind == "DOCHEAD":
                doc = json.loads(text)
                mode, uid = doc["docType"], doc["uuid"]
            if mode in ("FOOTPRINT", "PCB"):
                yield (
                    mode,
                    uid,
                    kind,
                    head.get("id"),
                    json.loads(text) if text else None,
                )


def embedded(project, suffix, board_id=None):
    footprints = {}
    board = defaultdict(list)
    for mode, uid, kind, key, row in records(document(project, suffix)):
        if mode == "PCB":
            require(board_id and uid == board_id, "PCB 标识不符。")
            board[kind].append((key, row))
        elif kind == "DOCHEAD":
            require(uid and uid not in footprints, "封装定义重复。")
            footprints[uid] = {"pads": {}}
        elif kind == "META":
            fp = footprints[uid]
            require(
                "meta" not in fp and row["source"] and row["title"], "封装来源不明。"
            )
            fp["meta"] = (row["title"], row["source"])
        elif kind == "PAD":
            pads = footprints[uid]["pads"]
            num = row["num"]
            require(
                isinstance(num, str) and num and num not in pads and key,
                f"封装焊盘编号异常：{num}",
            )
            pads[num] = (key, row)
    if board_id:
        require(len(board["DOCHEAD"]) == 1, "PCB 文档不唯一。")
    return footprints, board


def _bindings(data):
    result = {}
    for component in data["components"].values():
        props = component["props"]
        ref = props["Designator"]
        require(ref and ref not in result, "位号重复。")
        result[ref] = tuple(props.get(k) for k in BINDINGS)
    return result


def _supported(pad):
    shape = pad["defaultPad"]
    hole = pad["hole"] or {}
    drill = hole.get("width", 0)
    dims = [shape["width"], shape["height"], pad["centerX"], pad["centerY"], drill]
    return (
        all(type(v) in (float, int) and isfinite(v) for v in dims)
        and min(dims[:2]) > drill >= 0
        and pad["padType"] == "NORMAL"
        and not pad["specialPad"]
        and pad["padAngle"] in (0, 90, 180, 270)
        and shape["padType"] in ("RECT", "OVAL", "ELLIPSE")
        and hole.get("height", 0) == drill
        and (
            (pad["layerId"] == 1 and not drill)
            or (
                pad["layerId"] == 12
                and drill
                and hole["holeType"] == "ROUND"
                and pad["plated"] is True
            )
        )
    )


def reference(project, design, source):
    """Reject a nonempty PCB and ambiguous pad mapping before any native write."""
    _, blank = embedded(project, ".epcb2", source["identity"]["pcb"])
    require(set(blank) == {"DOCHEAD", "META"}, "原始 PCB 不是空白文档。")
    footprints, _ = embedded(project, ".esch2")
    pins, parts = netlist(source["schematic"], source["identity"]["project"])
    bindings = _bindings(source["schematic"])
    devices = {}
    for part in design["parts"]:
        ref = part["ref"]
        uid, _, local, title = bindings[ref]
        fp = footprints[local]
        pads = fp["pads"]
        require(
            all(bindings[ref])
            and title == fp["meta"][0]
            and (
                not part.get("footprint")
                or fp["meta"][1].split("|")[0] == part["footprint"]
            )
            and parts[ref] == (part["code"], part["mpn"], part["package"])
            and set(pads) == part["pins"].keys()
            and len({pid for pid, _ in pads.values()}) == len(pads),
            f"{ref} 的封装或脚号不一致。",
        )
        nets = {}
        for num, (_, pad) in pads.items():
            ep = f"{ref}.{num}"
            require(_supported(pad), f"{ep} 的焊盘形状或孔型尚不支持。")
            nets[num] = pins[ep]
            require(
                nets[num] == (part["pins"][num] or "")
                and source["markers"][ep] is (not nets[num]),
                f"{ep} 网络或留空标记不一致。",
            )
        devices[ref] = {
            "code": part["code"],
            "footprint": local,
            "uid": uid,
            "nets": nets,
        }
    require(
        set(parts) == devices.keys()
        and len({b[0] for b in bindings.values()}) == len(parts),
        "位号或实例标识不唯一。",
    )
    return devices, footprints


def _pad_order(number):
    # Keep 2 before 10, without treating terminal names (e.g. A/B) as integers.
    return (0, int(number), number) if number.isdecimal() else (1, 0, number)


def _matches(measured, origin, pad):
    # The native component-pin API reports centres and sizes rounded to 0.1 mil.
    # Embedded pad definitions are compared exactly, without this tolerance.
    def near(a, b):
        return type(a) in (float, int) and abs(a - b) <= 0.051

    shape = measured["shape"]
    target = pad["defaultPad"]
    drill = (pad["hole"] or {}).get("width", 0)
    hole = measured["hole"]
    return (
        near(measured["x"], origin[0] + pad["centerX"])
        and near(measured["y"], origin[1] + pad["centerY"])
        and measured["layer"] == pad["layerId"]
        and measured["plated"] is pad["plated"]
        and abs((measured["rotation"] - pad["padAngle"] + 180) % 360 - 180) < 1e-5
        and shape[0] == target["padType"]
        and near(shape[1], target["width"])
        and near(shape[2], target["height"])
        and (
            hole is None
            if not drill
            else bool(hole) and hole[0] == "ROUND" and near(hole[1], drill)
        )
    )


def _board_map(board):
    attrs = defaultdict(dict)
    for _, row in board["ATTR"]:
        if row and row["key"] in ("Designator", "Device", "Footprint"):
            a = attrs[row["parentId"]]
            require(row["key"] not in a, "PCB 实例属性重复。")
            a[row["key"]] = row["value"]
    components = {}
    for primitive, row in board["COMPONENT"]:
        a = attrs[primitive]
        ref = a["Designator"]
        require(ref not in components and primitive, f"PCB 实例异常：{ref}。")
        components[ref] = (primitive, row, a)
    require(len(attrs) == len(components), "存在无归属的 PCB 属性。")
    networks = {}
    for key, row in board["PAD_NET"]:
        kind, primitive, num, pad_id = json.loads(key)
        require(
            kind == "PAD_NET" and (primitive, num) not in networks,
            f"重复的焊盘连接：{num}。",
        )
        networks[(primitive, num)] = (pad_id, row["padNet"])
    return components, networks


def inspect(
    design,
    source,
    devices,
    footprints,
    board_project,
    obs,
    *,
    placed_board=False,
    routed=False,
):
    """Fail closed on malformed data. Report every locatable mismatch by endpoint."""
    problems = []

    def check(ok, kind, obj):
        if not ok:
            problems.append({"source": kind, "object": obj})

    original = source["identity"]
    identity = obs["identity"]
    require(
        identity["project"]
        and all(original[k] == identity[k] for k in ("board", "page", "sch", "pcb")),
        "副本中的文档身份变化。",
    )
    actual_fp, board = embedded(board_project, ".epcb2", identity["pcb"])
    components, nets = _board_map(board)
    refs = set(devices)
    require(type(obs["ratlines"]) is int and obs["ratlines"] >= 0, "缺少飞线回读。")
    # Placement performs a separate geometric audit of every outline and free pad.
    check(
        (routed or not any(board.get(k) for k in ("LINE", "VIA", "POUR", "POURED")))
        and (placed_board or not (board.get("POLY") or board.get("PAD")))
        and obs["outlines"] == int(placed_board)
        and obs["vias"] == 0
        and (
            obs["traces"] > 0 and placed_board and not board.get("VIA")
            if routed
            else obs["traces"] == 0
        ),
        "scope",
        "PCB",
    )
    check(obs["erc"] == [], "sheet", "ERC")
    for ep in sorted(obs["markers"].keys() | source["markers"].keys()):
        check(
            ep in obs["markers"]
            and ep in source["markers"]
            and obs["markers"][ep] is source["markers"][ep],
            "nc",
            ep,
        )
    wanted, codes = netlist(source["schematic"], original["project"])
    binding = _bindings(source["schematic"])
    for stage in ("schematic", "pcb"):
        actual, parts = netlist(obs[stage], identity["project"])
        names = _bindings(obs[stage])
        for ref in sorted(refs | parts.keys()):
            check(
                codes.get(ref) == parts.get(ref) and binding.get(ref) == names.get(ref),
                stage + "_part",
                ref,
            )
        for key in sorted(wanted.keys() | actual.keys()):
            check(wanted.get(key) == actual.get(key), stage + "_net", key)
    placed = {}
    for c in obs["placed"]:
        require(c["ref"] not in placed, "重复的实物位号。")
        placed[c["ref"]] = c
    for ref in sorted((refs ^ components.keys()) | (refs ^ placed.keys())):
        check(False, "part", ref)
    items = []
    smd = pth = 0
    for part in design["parts"]:
        ref = part["ref"]
        if ref not in placed or ref not in components:
            continue
        c = placed[ref]
        pid, component, attr = components[ref]
        uid, device, local, title = binding[ref]
        before, after = footprints[local], actual_fp.get(local, {})
        check(
            c["id"] == pid
            and c["code"] == part["code"]
            and attr.get("Footprint") == local
            and attr.get("Device") == device
            and component["attrs"]["Unique ID"] == uid
            and before["meta"] == after.get("meta"),
            "footprint",
            ref,
        )
        check(
            c["side"] == component["layerId"] == 1
            and c["at"][2] == component["angle"] == 0
            and not component["pinSwap"]
            and all(
                abs(c["at"][i] - component[key]) < 0.001
                for i, key in enumerate(("x", "y"))
            ),
            "pose",
            ref,
        )
        measured = {}
        for row in c["pads"]:
            n = row["number"]
            check(n not in measured, "duplicate", f"{ref}.{n}")
            measured[n] = row
        pads = []
        saved = after.get("pads", {})
        for n in sorted((measured.keys() | saved.keys()) - before["pads"].keys()):
            check(False, "extra", f"{ref}.{n}")
        for n in sorted(before["pads"], key=_pad_order):
            key = f"{ref}.{n}"
            prim, pad = before["pads"][n]
            check(saved.get(n) == (prim, pad), "embedded_pad", key)
            check(nets.pop((pid, n), None) == (prim, wanted[key]), "pad_net", key)
            m = measured.get(n)
            if m is None:
                check(False, "missing", key)
                continue
            check(m["net"] == wanted[key], "physical_net", key)
            check(_matches(m, c["at"], pad), "geometry", key)
            thru = m["layer"] == 12
            pth += int(thru)
            smd += int(not thru)
            pads.append(
                {
                    "number": n,
                    "net": m["net"],
                    "x": round(m["x"] - c["at"][0], 3),
                    "y": round(m["y"] - c["at"][1], 3),
                    "shape": m["shape"][:3],
                    "rotation": round(m["rotation"]),
                    "hole": m["hole"][1] if m["hole"] else None,
                }
            )
        items.append(
            {
                "ref": ref,
                "code": part["code"],
                "mpn": part["mpn"],
                "package": part["package"],
                "title": title,
                "pads": pads,
            }
        )
    check(not nets, "extra_pad_net", "PCB")
    counts = Counter(n for n in wanted.values() if n)
    check(
        obs["ratlines"] == (0 if routed else sum(k - 1 for k in counts.values())),
        "ratlines",
        "PCB",
    )
    return {
        "state": "failed" if problems else "review",
        "errors": problems,
        "parts": len(placed),
        "pads": smd + pth,
        "smd": smd,
        "pth": pth,
        "nc": sum(not n for n in wanted.values()),
        "nets": len(counts),
        "ratlines": obs["ratlines"],
        "footprints": len({v[2] for v in binding.values()}),
        "items": items,
        "layout_done": False,
        "production_ready": False,
    }
