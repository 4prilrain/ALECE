"""Editable board, net-labelled schematic, assembly and CAM from one pad table."""

import csv
from collections import defaultdict


def board(panel, parts, paths, vias):
    nets = {
        n: i + 1
        for i, n in enumerate(
            sorted({p["net"] for c in parts for p in c["pads"] if p["net"]})
        )
    }
    out = [
        """(kicad_pcb (version 20221018) (generator alece)
(general (thickness 1.6)) (paper "A4")
(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (35 "F.Paste" user) (36 "B.SilkS" user) (37 "F.SilkS" user) (38 "B.Mask" user) (39 "F.Mask" user) (44 "Edge.Cuts" user) (49 "F.Fab" user))
(setup (pad_to_mask_clearance 0.05)) (net 0 "")"""
    ]
    out.extend(f'(net {i} "{n}")' for n, i in nets.items())
    for c in parts:
        x, y = c["x"], c["y"]
        out.append(f'(footprint "ALECE:{c["footprint"]}" (layer "F.Cu") (at {x} {y})')
        for key, kind, dy in [("ref", "reference", 0), ("value", "value", 1.3)]:
            out.append(
                f'(fp_text {kind} "{c[key]}" (at 0 {dy}) (layer "F.Fab") (effects (font (size 0.8 0.8) (thickness 0.12))))'
            )
        for p in c["pads"]:
            n = p["net"]
            d = p["drill"]
            slot = p["sx"] or p["sy"]
            drill = (
                f"(drill oval {d + p['sx']} {d + p['sy']})"
                if slot
                else f"(drill {d})"
                if d
                else ""
            )
            mode = (
                "smd rect"
                if not d
                else "thru_hole rect"
                if p["number"]
                else "np_thru_hole circle"
            )
            layers = '"F.Cu" "F.Mask" "F.Paste"' if not d else '"*.Cu" "*.Mask"'
            label = f'(net {nets[n]} "{n}")' if n else ""
            out.append(
                f'(pad "{p["number"]}" {mode} (at {p["x"] - x:.3f} {p["y"] - y:.3f}) (size {p["w"]} {p["h"]}) {drill} (layers {layers}) {label})'
            )
        out.append(")")
    out.append(
        f'(gr_rect (start 0 0) (end {panel["width"]} {panel["height"]}) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts"))'
    )
    for n, z, (x, y), (u, v) in paths:
        out.append(
            f'(segment (start {x / 2} {y / 2}) (end {u / 2} {v / 2}) (width 0.24) (layer "{"FB"[z]}.Cu") (net {nets[n]}))'
        )
    for n, x, y in vias:
        out.append(
            f'(via (at {x / 2} {y / 2}) (size 0.7) (drill 0.3) (layers "F.Cu" "B.Cu") (net {nets[n]}))'
        )
    return "\n".join(out + [")"])


def schematic(root, parts):
    # Legacy Eeschema's companion cache keeps all pins editable without a global library.
    lib = ["EESchema-LIBRARY Version 2.4", "#encoding utf-8"]
    doc = [
        "EESchema Schematic File Version 4",
        "LIBS:panel-cache",
        "EELAYER 29 0",
        "EELAYER END",
        "$Descr A2 23386 16535",
        "Sheet 1 1",
        "$EndDescr",
    ]
    for i, c in enumerate(parts):
        ref = c["ref"]
        name = "ALECE_" + ref
        pads = [p for p in c["pads"] if p["number"]]
        # Place the 40-pin module in a separate column.
        x, y = (
            (2300, 6200)
            if ref == "U1"
            else (6500 + 3500 * (i % 5), 1600 + 2200 * (i // 5))
        )
        top = len(pads) * 75
        lib.extend(
            [
                "#",
                f"DEF {name} {ref.rstrip('0123456789')} 0 40 Y Y 1 F N",
                f'F0 "{ref}" 0 {top + 200} 50 H V C CNN',
                f'F1 "{name}" 0 {top + 100} 50 H V C CNN',
                "DRAW",
                f"S -550 {top} 550 {-top} 0 1 10 f",
            ]
        )
        doc.extend(
            [
                "$Comp",
                f"L {name} {ref}",
                f"U 1 1 {0x61000000 + i:X}",
                f"P {x} {y}",
                f'F 0 "{ref}" H {x} {y - top - 200} 50  0000 C CNN',
                f'F 1 "{c["value"]}" H {x} {y - top - 100} 50  0000 C CNN',
                f'F 2 "ALECE:{c["footprint"]}" H {x} {y} 50  0001 C CNN',
                f"\t1    {x} {y}",
                "\t1    0    0    -1",
                "$EndComp",
            ]
        )
        for j, p in enumerate(pads):
            delta = top - j * 150 - 75
            n = p["net"]
            lib.append(f"X {n or 'NC'} {p['number']} 750 {delta} 200 L 50 50 1 1 P")
            if n:
                doc.extend(
                    [
                        "Wire Wire Line",
                        f"\t{x + 750} {y - delta} {x + 1000} {y - delta}",
                        f"Text Label {x + 1000} {y - delta} 0    50   ~ 0",
                        n,
                    ]
                )
            else:
                doc.append(f"NoConn ~ {x + 750} {y - delta}")
        lib.extend(["ENDDRAW", "ENDDEF"])
    (root / "panel.sch").write_text("\n".join(doc + ["$EndSCHEMATC", ""]), "ascii")
    (root / "panel-cache.lib").write_text(
        "\n".join(lib + ["#", "#End Library", ""]), "ascii"
    )


def cam(root, panel, parts, paths, vias):
    root.mkdir()
    w, h = panel["width"], panel["height"]
    pads = [p for c in parts for p in c["pads"]]

    def coord(x, y):
        return f"X{round(x * 1000000)}Y{round((h - y) * 1000000)}"

    for layer in ["GTL", "GBL", "GTS", "GBS", "GKO"] + (
        ["GTP"] if any(p["smd"] for p in pads) else []
    ):
        defs = {}
        commands = []

        def aperture(shape, defs=defs, commands=commands):
            code = defs.setdefault(shape, 10 + len(defs))
            commands.append(f"D{code}*")

        if layer == "GKO":
            aperture("C,0.05")
            commands.append(coord(0, 0) + "D02*")
            for x, y in [(w, 0), (w, h), (0, h), (0, 0)]:
                commands.append(coord(x, y) + "D01*")
        else:
            for p in pads:
                if (
                    not p["number"]
                    or (p["smd"] and layer[1] == "B")
                    or (layer == "GTP" and not p["smd"])
                ):
                    continue
                margin = 0.1 if layer.endswith("S") else 0
                aperture(f"R,{p['w'] + margin:.3f}X{p['h'] + margin:.3f}")
                commands.append(coord(p["x"], p["y"]) + "D03*")
            if layer.endswith("L"):
                aperture("C,0.24")
                for _, z, (x, y), (a, b) in paths:
                    if z == int(layer == "GBL"):
                        commands.extend(
                            [coord(x / 2, y / 2) + "D02*", coord(a / 2, b / 2) + "D01*"]
                        )
                aperture("C,0.7")
                for _, x, y in vias:
                    commands.append(coord(x / 2, y / 2) + "D03*")
        lines = (
            ["%FSLAX46Y46*%", "%MOMM*%", "%LPD*%"]
            + [f"%ADD{i}{shape}*%" for shape, i in defs.items()]
            + ["G01*", *commands, "M02*", ""]
        )
        (root / ("panel." + layer)).write_text("\n".join(lines), "ascii")
    for plated in (True, False):
        drills = defaultdict(list)
        for p in pads:
            if p["drill"] and bool(p["number"]) == plated:
                x, y = p["x"], h - p["y"]
                a, b = p["sx"] / 2, p["sy"] / 2
                cmd = f"X{x - a:.4f}Y{y - b:.4f}"
                if a or b:
                    cmd += f"G85X{x + a:.4f}Y{y + b:.4f}"
                drills[p["drill"]].append(cmd)
        if plated:
            drills[0.3].extend(f"X{x / 2:.4f}Y{h - y / 2:.4f}" for _, x, y in vias)
        lines = (
            ["M48", "METRIC"]
            + [f"T{i:02d}C{d:.3f}" for i, d in enumerate(drills, 1)]
            + ["%", "G90", "G05"]
        )
        for i, hits in enumerate(drills.values(), 1):
            lines.extend([f"T{i:02d}", *hits])
        (root / ("PTH.drl" if plated else "NPTH.drl")).write_text(
            "\n".join(lines + ["M30", ""]), "ascii"
        )


def generate(root, panel, parts, paths, vias):
    root.mkdir()
    (root / "panel.kicad_pcb").write_text(board(panel, parts, paths, vias), "ascii")
    mounted = [c for c in parts if c["footprint"] != "NPTH"]
    schematic(root, mounted)
    cam(root / "CAM-review", panel, parts, paths, vias)
    with (root / "BOM.csv").open("w", newline="", encoding="utf-8-sig") as dest:
        rows = csv.writer(dest)
        rows.writerow(["Designator", "Comment", "Footprint", "Process"])
        for c in mounted:
            rows.writerow(
                [
                    c["ref"],
                    c["value"],
                    c["footprint"],
                    "SMT" if c["pads"][0]["smd"] else "THT",
                ]
            )
    with (root / "placement.csv").open("w", newline="", encoding="utf-8-sig") as dest:
        rows = csv.writer(dest)
        rows.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        for c in mounted:
            rows.writerow([c["ref"], c["x"], panel["height"] - c["y"], "Top", 0])
