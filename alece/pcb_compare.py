"""Cross-check the portable files against one another, without a running EDA host."""

import math
import re
from collections import Counter, defaultdict

from . import (
    acceptance_review,
    control_panel,
    drill_review,
    electrical,
    jlc_holes,
    jlc_smt,
    panel_native,
    pcb_artwork,
    pcb_contract,
    pcb_enclosed,
    pcb_faces,
    pcb_part_review,
    pcb_plane,
    pcb_ports,
    pcb_probe,
    pcb_procurement,
    pcb_projection,
    pcb_repairs,
    pcb_sheets,
    pcb_usb,
)
from .circuit import require
from .eda import assembly_copper, assembly_tables, fab_io, project_index
from .eda.fab_io import MIL, NPTH, PTH
from .eda.native_pcb import documents, land, rows, terminal_bindings
from .layout_rules import right_angle
from .workflow import fingerprint


def project(manifest, read, docs):
    ids = project_index.verify(
        read(manifest["entry"]),
        lambda name: read("project/" + name),
        manifest["board"]["pages"],
    )
    board = docs["PCB", ids["pcb"]]
    ((_, meta),) = rows(board, "META")
    require(
        meta["board"] == ids["board"] and meta["title"] == "PCB1",
        "工程入口与原生板的身份或所属板不符",
    )


def outline(board, size, files):
    w, h = size
    layers = {o["layerId"]: o["layerType"] for _, o in rows(board, "LAYER") if o["use"]}
    require(
        layers.get(11) == "OUTLINE"
        and {
            n
            for n, t in layers.items()
            if t in {"TOP", "BOTTOM", "SIGNAL", "INNER", "PLANE"}
        }
        == {1, 2},
        "工程铜层或板框层不符",
    )
    edges = [
        p
        for kind in ("POLY", "LINE", "ARC", "RECT", "CIRCLE", "FILL")
        for _, p in rows(board, kind)
        if p["layerId"] == 11
    ]
    require(len(edges) == 1 and edges[0]["width"] == 6, "存在额外或未核实的板框图元")
    path = edges[0]["path"]
    expected = [0, 0, "L", 0, h, w, h, w, 0, 0, 0]
    require(
        len(path) == len(expected)
        and all(
            value == "L"
            if target == "L"
            else type(value) in (int, float)
            and abs(value * MIL - target) <= 0.0005 * MIL + 1e-8
            for value, target in zip(path, expected, strict=True)
        ),
        "原生板框的尺寸、形状或原点与清单不符",
    )
    fab_io._outline(files, w, h)


def tables(read):
    bom, codes = {}, set()
    for i, row in enumerate(
        assembly_tables._rows(read("manufacturing/bom.csv"), assembly_tables.BOM), 1
    ):
        refs = row["Designator"].split(",")
        code = row["Supplier Part"]
        require(
            row["No."] == str(i)
            and row["Quantity"] == str(len(refs))
            and re.fullmatch(r"C[1-9]\d+", code)
            and code not in codes
            and row["Supplier"] == "LCSC"
            and row["Manufacturer"].strip(),
            "物料分组、数量或立创料号无效",
        )
        codes.add(code)
        for ref in refs:
            require(ref and ref not in bom, "物料位号重复或缺失")
            bom[ref] = row
    placed = {}
    for row in assembly_tables._rows(
        read("manufacturing/pnp.csv"), assembly_tables.PNP
    ):
        ref = row["Designator"]
        require(ref not in placed and ref in bom, "贴装表位号重复或缺少物料")
        placed[ref] = row
    require(bom and bom.keys() == placed.keys(), "物料表与贴装表位号不一致")
    return bom, placed, len(codes)


def identity(ref, attr, docs, bom, placement):
    device = docs["DEVICE", attr["Device"]]
    footprint = docs["FOOTPRINT", attr["Footprint"]]
    ((_, meta),) = rows(device, "META")
    ((_, package),) = rows(footprint, "META")
    properties = {**meta["attributes"], **attr}
    comment = properties["Name"]
    if match := re.fullmatch(r"=\{([^{}]+)\}", comment):
        comment = properties[match[1]]
    require(
        properties["Add into BOM"] == properties["Convert to PCB"] == "yes"
        and all(
            properties.get(k, "") == bom[k]
            for k in (
                "Manufacturer Part",
                "Manufacturer",
                "Supplier",
                "Supplier Part",
                "Value",
            )
        )
        and meta["title"] == placement["Device"]
        and comment == bom["Comment"]
        and package["title"] == bom["Footprint"] == placement["Footprint"]
        and all(placement[k] == bom[k] for k in ("Comment", "Value", "Supplier")),
        "原生器件、物料表和坐标表的型号、数值或封装不符：" + ref,
    )
    return footprint


def check_placement(ref, c, pads, placement):
    numbers = [p["num"] for _, p in pads]
    first = min(
        numbers, key=lambda n: (not n.isdecimal(), int(n) if n.isdecimal() else n)
    )
    (pad,) = [p for _, p in pads if p["num"] == first]
    centre = [c["x"] * MIL, c["y"] * MIL]
    layers = {p["layerId"] for _, p in pads}
    mode = "through" if layers == {12} else "mixed" if 12 in layers else "surface"
    require(
        c["layerId"] in (1, 2)
        and layers <= {1, 2, 12}
        and placement["Layer"] == ("T" if c["layerId"] == 1 else "B")
        and right_angle(c["angle"]) == right_angle(int(placement["Rotation"]))
        and placement["SMD"] == ("Yes" if mode == "surface" else "No")
        and placement["Pins"] == str(len(pads))
        and all(
            math.dist(centre, assembly_tables._point(placement, k)) < 0.005
            for k in ("Mid", "Ref")
        )
        and math.dist(land(pad, c)["xy"], assembly_tables._point(placement, "Pad"))
        < 0.006,
        "原生器件与贴装表的板面、角度、坐标或焊盘不符：" + ref,
    )
    return first, mode


def plated_holes(ref, c, pads):
    for _, pad in pads:
        if pad["layerId"] != 12:
            continue
        tool = pad["hole"]
        w, h = tool["width"], tool["height"]
        require(
            pad["plated"] is True
            and tool["holeType"] == ("ROUND" if w == h else "SLOT"),
            "原生器件金属化孔定义有误",
        )
        if right_angle(c["angle"] + pad["padAngle"] + pad["relativeAngle"]) % 180:
            w, h = h, w
        x, y = land(pad, c)["xy"]
        yield ref + "." + pad["num"], drill_review.hole(x / MIL, y / MIL, w, h)


def nonplated_holes(ref, c, fp):
    for idx, row in rows(fp, "FILL"):
        if row["layerId"] != 12:
            continue
        path = row["path"]
        if len(path) == 1 and isinstance(path[0], list):
            path = path[0]
        require(
            len(path) == 4 and path[0] == "CIRCLE" and path[3] > 0, "未知封装孔形状"
        )
        dx, dy = panel_native.rotated_offset(path[1], path[2], right_angle(c["angle"]))
        yield (
            ref + "/" + idx,
            drill_review.hole(
                c["x"] + dx, c["y"] + (-dy if c["layerId"] == 2 else dy), 2 * path[3]
            ),
        )


def panel_geometry(panel, size, parts, mounts):
    switches = {r for r, p in parts.items() if p["mpn"] in electrical.SWITCHES}
    require(
        switches == set(panel["reserved"] if panel else ()),
        "操作键或维护键与原生位号不符",
    )
    if not switches:
        return
    pairs = panel.get("lamp_pairs", {})
    lamps = {row["lamp"]: key for key, row in pairs.items()}
    require(len(lamps) == len(pairs) and lamps.keys() <= parts.keys(), "灯位遗漏或重复")
    placed, planned = [], []
    for ref, p in parts.items():
        x, y, angle = p["at"]
        position = [x * MIL, y * MIL, angle]
        if ref in switches:
            info = panel["reserved"][ref]
            position = [*panel["centres_mm"][ref], 0]
            p = {
                **p,
                "service": info["service"],
                "keycap": {k: info[k] for k in ("shape", "size_mm")},
            }
        if ref in lamps:
            key = lamps[ref]
            position = [*pairs[key]["centre_mm"], angle]
            p = {**p, "control_key": key}
        placed.append(p)
        planned.append({**p, "pcb_mm": position})
    actual = control_panel.measured_locations(planned, size, placed, mounts)
    require(
        actual == {k: v for k, v in panel.items() if k != "reserved"},
        "操作面、灯位或键距与原生 PCB 实际位置不符",
    )


def components(manifest, read, docs, board, *, notes=None):
    bom, placed, groups = tables(read)
    attrs = defaultdict(dict)
    for _, row in rows(board, "ATTR"):
        values = attrs[row["parentId"]]
        require(row["key"] not in values, "原生器件属性重复")
        values[row["key"]] = row["value"]
    parts, modes, holes, pad_keys = {}, Counter(), {NPTH: {}, PTH: {}}, {}
    by_owner = {}
    anchors = {}
    paste = set()
    count = 0
    for idx, c in rows(board, "COMPONENT"):
        attr = attrs[idx]
        ref = attr["Designator"]
        require(ref in bom and ref not in parts, "原生位号重复或不在物料表中")
        fp = identity(ref, attr, docs, bom[ref], placed[ref])
        by_owner[idx] = fp
        require(
            all(
                c["attrs"].get(k, "yes") == "yes"
                for k in ("Add into BOM", "Convert to PCB")
            ),
            "原生板上的器件已排除出物料表或 PCB：" + ref,
        )
        pads = list(rows(fp, "PAD"))
        count += len(pads)
        require(pads and count <= 100000, "焊盘数量超出核对范围")
        anchors[ref] = check_placement(ref, c, pads, placed[ref])
        modes[anchors[ref][1]] += 1
        holes[PTH].update(plated_holes(ref, c, pads))
        holes[NPTH].update(nonplated_holes(ref, c, fp))
        for local, pad in pads:
            pad_keys[idx, pad["num"], local] = ref + "." + pad["num"]
            if pad["layerId"] in (1, 2):
                paste.add(pad["layerId"] if c["layerId"] == 1 else 3 - pad["layerId"])
        parts[ref] = {
            "ref": ref,
            "code": bom[ref]["Supplier Part"],
            "mode": anchors[ref][1],
            "comment": bom[ref]["Comment"],
            "anchor": anchors[ref][0],
            "coordinates": [
                placed[ref][key] for key in ("Ref X", "Ref Y", "Pad X", "Pad Y")
            ],
            "pad_side_matches": all(p["layerId"] == 1 for _, p in pads),
            "placement": [
                placed[ref][key] for key in ("Mid X", "Mid Y", "Layer", "Rotation")
            ],
            "mpn": bom[ref]["Manufacturer Part"],
            "manufacturer": bom[ref]["Manufacturer"],
            "value": bom[ref]["Value"],
            "package": bom[ref]["Footprint"],
            "footprint": attr["Footprint"],
            "at": [c["x"], c["y"], right_angle(c["angle"])],
            "side": c["layerId"],
            "device": attr["Device"],
            "pad_counts": Counter(p["num"] for _, p in pads),
            "pins": {},
        }
        if "usb_pairs" in manifest:
            require(
                c.get("pinSwap") is False and c["attrs"]["Unique ID"],
                "存在未核实的换脚或缺少器件唯一标识",
            )
            parts[ref]["unique_id"] = c["attrs"]["Unique ID"]
    require(
        parts.keys() == bom.keys()
        and len(parts) == manifest["board"]["parts"]
        and type(manifest["materials"]) is int
        and groups == manifest["materials"]
        and count == manifest["board"]["pads"]
        and fingerprint({k: modes[k] for k in ("surface", "mixed", "through")})
        == fingerprint(manifest["assembly"]),
        "器件数、焊盘数、物料种类或贴装分类与原生板不符",
    )
    nets = {}
    for key, network in terminal_bindings(board, by_owner).items():
        terminal = pad_keys.pop(key, None)
        if terminal:
            value = network or None
            require(nets.setdefault(terminal, value) == value, "原生同号焊盘网络不一致")
    require(not pad_keys, "原生焊盘缺少明确网络记录")
    for terminal, net in nets.items():
        designator, number = terminal.split(".", 1)
        parts[designator]["pins"][number] = net
    if "ports" in manifest:
        pcb_ports.verify(manifest, docs, parts, attrs)
    if "usb_pairs" in manifest:
        pcb_usb.verify(manifest, docs, board, parts, attrs, nets)
        pcb_sheets.bind(manifest, read, docs, parts)
        if notes is not None:
            tables_used = pcb_procurement.tables(manifest, bom, placed, anchors)
            devices = pcb_procurement.verify(
                manifest, read, docs, parts, tables_used, notes
            )
            if "part_review" in manifest:
                pcb_part_review.verify(manifest["part_review"], notes, parts, devices)
    require(manifest["acceptance"], "缺少验收端点")
    for check in manifest["acceptance"]:
        require(check["terminals"], "验收项没有物理脚")
        for terminal in check["terminals"]:
            pin = terminal["pin"]
            require(
                nets[pin] == terminal["net"]
                and parts[pin.split(".")[0]]["code"] == terminal["part"],
                "验收项的端点、网络或立创料号与原生板不符",
            )
    mounts = []
    for idx, m in rows(board, "PAD"):
        t = m["hole"]
        require(
            m["layerId"] == 12
            and m["plated"] is False
            and t["holeType"] == "ROUND"
            and t["width"] == t["height"]
            and not m["netName"],
            "安装孔定义变更",
        )
        mounts.append({"x": m["centerX"], "y": m["centerY"]})
        holes[NPTH][idx] = drill_review.hole(m["centerX"], m["centerY"], t["width"])
    if "panel" in manifest:
        panel_geometry(manifest["panel"], manifest["board"]["board_mm"], parts, mounts)
    return parts, holes, paste


def copper(
    manifest,
    docs,
    board,
    parts,
    holes,
    files,
    *,
    graphics=None,
    drill_entries=None,
    routed=None,
):
    count = manifest["board"]["vias"]
    footprints = {uid: rec for (kind, uid), rec in docs.items() if kind == "FOOTPRINT"}
    origins, drills, lands = [], {}, {}
    vias = []
    for idx, v, ref in drill_review.vias(board, footprints, {"parts": parts.values()}):
        vias.append(v)
        if drill_entries is not None:
            drill_entries.append((idx, v, ref))
        require(v["viaType"] == "NORMAL" and idx not in drills, "过孔类型或编号异常")
        outer, hole = v["viaDiameter"], v["holeDiameter"]
        origins.append((ref, outer, hole))
        drills[idx] = drill_review.hole(v["centerX"], v["centerY"], hole)
        lands[idx] = (drills[idx][0], "C", outer * MIL, outer * MIL)
    require(
        pcb_contract.via_summary(origins, "requested") == manifest["via_sources"],
        "原生布线过孔或封装过孔与来源清单不符",
    )
    pcb_contract.verify_vias(manifest["via_sources"], count, parts)
    if drills:
        holes[drill_review.VIA] = drills
        holes[PTH].update(drills)
    for filename, expected in holes.items():
        actual = assembly_copper._holes(
            files[filename].decode("utf-8-sig"),
            plated=filename != NPTH,
            via=filename == drill_review.VIA,
            horizontal_slots=True,
        )
        if graphics is not None and filename in (PTH, NPTH):
            actual = list(actual)
            graphics[filename] = actual
        assembly_copper._check_points(actual, expected, filename)
    covered = pcb_enclosed.verify(manifest, docs, board, files)
    if routed is not None:
        routed.extend(pcb_usb.native_lines(board, covered))
    lines = defaultdict(list)
    for idx, r in rows(board, "LINE"):
        if idx in covered:
            continue
        if r["layerId"] in (1, 2):
            lines[r["layerId"]].append(
                (
                    r["width"],
                    *(r[k] * MIL for k in ("startX", "startY", "endX", "endY")),
                )
            )
    require(
        not any(r["layerId"] in (1, 2) for _, r in rows(board, "ARC"))
        and sum(map(len, lines.values())) == manifest["board"]["traces"],
        "原生走线数量或类型与清单不符",
    )
    for layer, ext in ((1, "GTL"), (2, "GBL")):
        name = f"Gerber_{fab_io.LAYERS[ext]}.{ext}"
        text = files[name].decode("utf-8-sig")
        require(
            text.startswith(f"G04 Layer: {fab_io.LAYERS[ext]}*")
            and "%FSLAX45Y45*%" in text
            and "%MOMM*%" in text,
            "铜层名称、坐标格式或单位不符",
        )
        fab_io.exact_tracks(text, layer, lines[layer])
        if layer == 2:
            size = manifest["board"]["board_mm"]
            if "construction" in manifest:
                fills = pcb_plane.verify_gerber(
                    board,
                    size,
                    files[name],
                    parts,
                    vias,
                    len(lines[layer]),
                    manifest["construction"],
                )
                if "usb_projection" in manifest:
                    pcb_projection.native(
                        manifest, pcb_usb.native_lines(board, covered), fills, holes
                    )
            else:
                # Historical receipts have no portable ground/CAM comparison.
                # Still require actual named mounts and filled native contours.
                pcb_plane.native(board, size)
        if lands:
            flashes = assembly_copper._flashes(
                text, "Via", assembly_copper._tools(text)
            )
            assembly_copper._check_points(flashes, lands, name)
    return vias


def printed_checks(manifest, data):
    """Keep the independent manufacturing note aligned with the portable guide."""
    lines = data.decode("utf-8-sig").splitlines()
    erc = manifest["erc"]
    b = manifest["board"]
    process = manifest["process"]
    lo, hi = process["thickness_range_mm"]
    expected = (
        f"共 {b['parts']} 件，{manifest['materials']} 种物料。"
        f"原始 ERC 浮脚 {erc['floating']} 个，其余规则 {erc['other']} 项。"
    )
    start = lines.index("原始预审警告") + 1
    end = lines.index(pcb_repairs.TITLE, start)
    warnings = lines[start : end - 1]
    require(
        expected in lines
        and lines[end - 1] == ""
        and type(manifest["warnings"]) is int
        and manifest["warnings"]
        == (0 if warnings == ["未报告制造层警告，仍需实物验证。"] else len(warnings))
        and any(
            line.startswith(f"板厚 {process['nominal_mm']} mm，范围 {lo}–{hi} mm。")
            for line in lines
        ),
        "制造说明与资料清单的数量、ERC、预审警告或板厚不符",
    )
    checks = []
    for n, row in enumerate(manifest["acceptance"], 1):
        require(type(row["check"]) is int and row["check"] == n, "验收项编号缺失或乱序")
        if row["origin"] != "unknown":
            extra = "含未实现的附加设想，详见本机复核记录。" if row["extra"] else ""
            checks.append(
                f"第 {n} 项依据 · {acceptance_review.ORIGINS[row['origin']]}。{extra}实物表现未验证。"
            )
        pins = "、".join(f"{p['pin']}={p['net'] or 'NC'}" for p in row["terminals"])
        checks.append(f"验收项 {n} · {pins}")
    require(
        checks
        and checks
        == [
            line
            for line in lines
            if re.match(r"^(?:第 \d+ 项依据|验收项 \d+) · ", line)
        ],
        "制造说明与验收项的来源、顺序或实接端点不一致",
    )
    return lines


def verify(
    manifest,
    native,
    read,
    *,
    collect_artwork=None,
    graphics=None,
    collect_silk=None,
    collect_smt=None,
    collect_holes=None,
):
    """Only the original review runs live ERC/DRC. Here we compare saved files."""
    from . import pcb_delivery

    summary = manifest["board"]
    require(
        all(
            type(summary[k]) is int and summary[k] == 0
            for k in ("drc", "ratlines", "sheet_errors")
        )
        and manifest["erc"]["unassessed"] == manifest["erc"]["other"] == 0
        and type(summary["parts"]) is int
        and 1 <= summary["parts"] <= 180,
        "清单中有未解决的设计检查项或数量异常",
    )
    notes = printed_checks(manifest, read("manufacturing/评审说明.txt"))
    docs, board = documents(native.decode("utf-8-sig"), symbols="usb_pairs" in manifest)
    project(manifest, read, docs)
    parts, holes, paste = components(manifest, read, docs, board, notes=notes)
    pcb_repairs.verify(manifest, notes, parts)
    files = fab_io._archive(
        read("manufacturing/gerber.zip"),
        True,
        vias=bool(summary["vias"]),
        paste=1 in paste,
        bottom_paste=2 in paste,
    )
    outline(board, summary["board_mm"], files)
    contacts = pcb_probe.verify(files, docs, board, parts)
    if "smt_process" in manifest or collect_smt is not None:
        smt = jlc_smt.review(
            summary["board_mm"],
            manifest["process"]["nominal_mm"],
            contacts,
            manifest["ports"],
        )
        if manifest["format"] in pcb_delivery.WITH_PRECISION:
            jlc_smt.add_precision(
                smt, contacts, parts, docs, manifest["process"]["nominal_mm"]
            )
        if collect_smt is not None:
            collect_smt.update(smt)
        if "smt_process" in manifest:
            jlc_smt.verify(manifest["smt_process"], smt)
    with_holes = "hole_process" in manifest or collect_holes is not None
    if ("face_view" in manifest or with_holes) and graphics is None:
        graphics = {}
    # copper() also registers vias in the master PTH table. Preserve the
    # original component-only set, including connector retention slots.
    component_drills = dict(holes[PTH]) if with_holes else None
    entries = [] if with_holes else None
    routed = [] if manifest["format"] in pcb_delivery.WITH_ROUTING else None
    vias = copper(
        manifest,
        docs,
        board,
        parts,
        holes,
        files,
        graphics=graphics,
        drill_entries=entries,
        routed=routed,
    )
    if "construction" in manifest:
        production = {} if manifest["format"] in pcb_delivery.WITH_DUAL_LAYER else None
        artwork = pcb_artwork.verify(
            files,
            docs,
            board,
            parts,
            contacts,
            vias,
            graphics=graphics,
            production=production,
        )
        if with_holes:
            holes_report = jlc_holes.review(
                files,
                graphics,
                entries,
                component_drills,
                production=production,
                board_mm=summary["board_mm"],
            )
            if routed is not None:
                from . import jlc_routing

                holes_report["routing"] = jlc_routing.review(
                    manifest, production, parts, routed
                )
            if "hole_process" in manifest:
                jlc_holes.verify(manifest["hole_process"], holes_report)
            if collect_holes is not None:
                collect_holes.update(holes_report)
        if "face_view" in manifest:
            require(
                fingerprint(pcb_faces.summary(graphics))
                == fingerprint(manifest["face_view"]),
                "正反面图形、钻孔或槽孔数量与制造文件不符",
            )
        if "artwork" in manifest:
            require(
                fingerprint(artwork) == fingerprint(manifest["artwork"]),
                "焊盘、阻焊或锡膏开口与交付记录不符",
            )
        if collect_artwork is not None:
            collect_artwork.update(artwork)
        if "silk" in manifest or collect_silk is not None:
            from . import silk_artwork

            silk = silk_artwork.verify(
                files,
                docs,
                board,
                summary["board_mm"],
                (manifest["panel"] or {}).get("reserved", {}),
                graphics,
                parts,
            )
            if collect_silk is not None:
                collect_silk.update(silk)
            else:
                require(
                    fingerprint(silk) == fingerprint(manifest["silk"]),
                    "丝印文字、线宽、字高或开窗间距与清单不符",
                )
    return parts, docs
