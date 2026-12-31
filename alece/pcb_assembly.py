"""One-board material counts and matched placement candidates from LCEDA evidence."""

import csv
import io
import re
import unicodedata
from html import escape

from . import jlc_placement
from .circuit import require
from .system_handoff import MOUNTING
from .workflow import fingerprint

USAGE = "review/单板用料.csv"
BOM = "review/表贴候选-BOM.csv"
CPL = "review/表贴候选-坐标.csv"
FILES = (USAGE, BOM, CPL)

STYLE = """
#assembly .material{display:grid;grid-template-columns:minmax(12rem,1fr) 8rem minmax(0,1.6fr);
 align-items:center;gap:.65rem 1rem;padding:.8rem 0;border-top:1px solid var(--rule)}
#assembly .material small{display:block}
#assembly .material .tags{gap:.35rem}
#assembly .units,#assembly .batch{font-variant-numeric:tabular-nums}
#assembly .batch{font-size:1.05rem;font-weight:600;color:var(--ink)}
#assembly .quantity{display:flex;align-items:center;gap:.55rem 1rem;flex-wrap:wrap;
 margin:1.1rem 0;padding:1rem;border-radius:.55rem;background:#e1efe9}
#assembly .quantity input{width:6rem;max-width:100%;font:inherit;background:white;
 color:inherit;border:1px solid #72948a;border-radius:.35rem;padding:.3em .4em}
#assembly h3{margin:1.25rem 0 .5rem}
@media(max-width:700px){
 #assembly .material{grid-template-columns:minmax(0,1fr) minmax(5.5rem,auto);column-gap:.5rem}
 #assembly .material .tags{grid-column:1/-1}
}
"""


def order(ref):
    match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]?)", ref)
    require(match, "装配核对需要真实器件位号")
    return match[1], int(match[2])


def _csv(rows):
    """Use UTF-8 with BOM and quoted cells, never export evaluable text."""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
    for row in rows:
        for item in row:
            if isinstance(item, str):
                text = unicodedata.normalize("NFKC", item).lstrip()
                require(
                    len(item) <= 1024
                    and all(ch.isprintable() for ch in item)
                    and (
                        not text.startswith(("=", "+", "-", "@"))
                        or re.fullmatch(r"[+-][0-9]+(?:\.[0-9]+)?", item)
                    ),
                    "装配核对字段含不可用的电子表格文本",
                )
        writer.writerow(row)
    return stream.getvalue().encode("utf-8-sig")


def summarize(parts):
    """Count a mixed package once, using pad layers, never a model name."""
    groups = {}
    for ref in sorted(parts, key=order):
        row = parts[ref]
        code = row["code"]
        identity = {
            "code": code,
            "model": row["mpn"],
            "package": row["package"],
            "manufacturer": row["manufacturer"],
            "mode": row["mode"],
        }
        require(
            all(isinstance(t, str) and t.strip() for t in identity.values())
            and re.fullmatch(r"C[1-9][0-9]+", code)
            and row["mode"] in MOUNTING,
            "装配核对缺少立创料号、型号、品牌、封装或焊盘分类",
        )
        identity["value"] = row["value"]
        item = groups.setdefault(code, {**identity, "refs": []})
        require(
            isinstance(row["value"], str)
            and all(item[k] == v for k, v in identity.items()),
            "同一立创料号的型号、品牌、封装、数值或安装方式不一致",
        )
        item["refs"].append(ref)
    require(groups, "装配核对未找到板上器件")
    rows = list(groups.values())
    candidates = [g for g in rows if g["mode"] == "surface"]
    count = sum(len(g["refs"]) for g in candidates)
    return {
        "per_board": len(parts),
        "surface_candidates": count,
        "surface_codes": len(candidates),
        "confirm": len(parts) - count,
        "placement_approved": False,
        "groups": rows,
    }


def documents(parts, *, size=None):
    """Called only after checking native identifiers, all-parts BOM, positions and pad layers."""
    plan = summarize(parts)
    usage = [
        [
            "立创料号",
            "厂商型号",
            "品牌",
            "封装",
            "单板用量",
            "表贴候选",
            "待确认装配",
            "安装方式",
            "位号",
        ]
    ]
    bom = [
        [
            "Comment",
            "Designator",
            "Footprint",
            "Quantity",
            "Manufacturer Part",
            "Manufacturer",
            "Supplier Part",
            "Supplier",
        ]
    ]
    cpl = [
        [
            "Designator",
            "Mid X",
            "Mid Y",
            "Layer",
            "Rotation",
            "Footprint",
            "Supplier Part",
        ]
    ]
    for group in plan["groups"]:
        code, model, refs = group["code"], group["model"], group["refs"]
        mode = group["mode"]
        first = parts[refs[0]]
        package = first["package"]
        require(
            all(parts[ref]["comment"] == first["comment"] for ref in refs),
            "同一立创料号的物料名称不一致",
        )
        for names in jlc_placement.split_refs(refs) if size is not None else (refs,):
            quantity = len(names)
            eligible = quantity if mode == "surface" else 0
            usage.append(
                [
                    code,
                    model,
                    first["manufacturer"],
                    package,
                    quantity,
                    eligible,
                    quantity - eligible,
                    MOUNTING[mode],
                    ",".join(names),
                ]
            )
        if mode == "surface" and size is None:
            bom.append(
                [
                    first["comment"],
                    ",".join(refs),
                    package,
                    len(refs),
                    model,
                    first["manufacturer"],
                    code,
                    "LCSC",
                ]
            )
            for ref in refs:
                # Preserve the exact LCEDA millimetre strings, side and rotation.
                x, y, layer, angle = parts[ref]["placement"]
                require(
                    all(re.fullmatch(r"[0-9]+(?:\.[0-9]+)?mm", v) for v in (x, y))
                    and layer in ("T", "B")
                    and re.fullmatch(r"-?(?:0|90|180|270|360)", angle),
                    "表贴候选缺少有效的毫米坐标、板面或角度：" + ref,
                )
                cpl.append([ref, x, y, layer, angle, package, code])
    if size is not None:
        plan["matching"], bom, cpl = jlc_placement.candidates(
            parts, plan["groups"], size
        )
    return plan, {USAGE: _csv(usage), BOM: _csv(bom), CPL: _csv(cpl)}


def verify(plan, parts, read, *, size=None):
    expected, files = documents(parts, size=size)
    require(
        fingerprint(expected) == fingerprint(plan),
        "单板用料或装配分类与原生器件不符",
    )
    for name, data in files.items():
        require(read(name) == data, "装配核对表与已复核的位号或坐标不符：" + name)


def reopened(plan, obs, *, parts=None, size=None):
    """Recount each side of the handoff on a separate, newly opened project."""
    try:
        rebuilt = _from_readback(obs)
        if size is not None:
            rebuilt["matching"], _, _ = jlc_placement.candidates(
                parts, rebuilt["groups"], size, observed=obs
            )
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("重开后的板上器件或入表属性不完整") from exc
    require(fingerprint(plan) == fingerprint(rebuilt), "重开后单板用量或装配分类已变化")
    return rebuilt


def _from_readback(obs):
    actual = {}
    for item in obs["placed"]:
        ref = item["ref"]
        layers = [pad["layer"] for pad in item["geometry"]]
        require(
            layers
            and all(type(v) is int and v in (1, 2, 12) for v in layers)
            and ref not in actual,
            "重开后的位号重复或缺少焊盘层",
        )
        actual[ref] = {
            "code": item["code"],
            "mode": "through"
            if set(layers) == {12}
            else "mixed"
            if 12 in layers
            else "surface",
        }
    for side in ("pcb", "schematic"):
        seen = set()
        for component in obs[side]["components"].values():
            props = component["props"]
            ref = props["Designator"]
            material = {
                "mpn": props["Manufacturer Part"],
                "package": props["FootprintName"],
                "manufacturer": props["Manufacturer"],
                "value": props.get("Value", ""),
            }
            require(
                ref in actual
                and ref not in seen
                and props["Add into BOM"] == props["Convert to PCB"] == "yes"
                and props["Supplier"] == "LCSC"
                and props["Supplier Part"] == actual[ref]["code"]
                and (
                    side == "pcb"
                    or all(actual[ref][k] == v for k, v in material.items())
                ),
                "重开后原理图与 PCB 的入表状态、料号、型号、数值、品牌或封装不一致："
                + ref,
            )
            actual[ref].update(material)
            seen.add(ref)
        require(actual.keys() == seen, "重开后缺少板上器件")
    return summarize(actual)


def guide(manifest):
    plan = manifest.get("assembly_plan")
    if not plan:
        return ""
    pending = "、".join(
        f"{escape(ref)}（{MOUNTING[g['mode']]}）"
        for g in plan["groups"]
        if g["mode"] != "surface"
        for ref in g["refs"]
    )
    matching = plan.get("matching")
    info = ""
    if matching:
        exceptions = matching["without_pin_one"]
        missing = (
            (
                "下列位号未找到编号为 1 的焊盘，候选坐标表的 Pad X/Y 留空："
                + "、".join(map(escape, exceptions))
                + "。"
            )
            if exceptions
            else ""
        )
        info = (
            '<p><a href="review/逐脚对照.html#assembly">按料号和位号核对用料</a>　'
            + jlc_placement.summary(matching)
            + missing
            + "</p>"
        )
    return info + (
        f"<p>每板共 {plan['per_board']} 件。其中 {plan['surface_candidates']} 件为纯表贴候选，"
        f"涉及 {plan['surface_codes']} 种立创料号。另有 {plan['confirm']} 件需确认焊接方式。"
        + (f"请逐件核对 {pending}。" if pending else "")
        + "混合封装只计一件。未计损耗、备件、起购量和板外配件。</p>"
        f'<p><a href="{USAGE}">单板用料</a>　<a href="{BOM}">表贴候选 BOM</a>　'
        f'<a href="{CPL}">表贴候选坐标</a><br>'
        "两张候选表的位号一一对应。坐标沿用专业版导出的毫米值、板面与角度。"
        "仅供核对，实际贴装前须确认器件方向、工艺和可贴资格。以下为原始全件资料。</p>"
    )


def atlas(plan, refs, chip):
    if not plan:
        return ""
    rows = [
        '<section id="assembly" style="scroll-margin-top:6rem"><h2>单板用料与装配方式</h2>',
        (
            f"<p>每板 {plan['per_board']} 件 · 表贴候选 {plan['surface_candidates']} 件 · "
            f"待确认装配 {plan['confirm']} 件。选择位号可查看原理图和板上位置。</p>"
        ),
        "<p>按立创料号合并。混合封装只计一件。未计损耗、备件、起购量或板外配件。库存、可贴资格与实际方向待核实。</p>",
    ]
    if plan.get("matching"):
        rows.append(f"<p><small>{jlc_placement.summary(plan['matching'])}</small></p>")
    for mode, label in (
        ("mixed", "混合封装 · 确认贴片与插件工序"),
        ("through", "通孔器件 · 确认插件焊接方式"),
        ("surface", "纯表贴候选 · 核对方向与可贴资格"),
    ):
        groups = [g for g in plan["groups"] if g["mode"] == mode]
        if not groups:
            continue
        rows.append(f"<h3>{label}</h3>")
        for group in groups:
            count = len(group["refs"])
            links = "".join(chip(refs[r], r) for r in group["refs"])
            value = ""
            if (
                plan.get("matching")
                and group["value"]
                and group["value"] != group["model"]
            ):
                value = " · " + escape(group["value"])
            rows.append(
                f'<div class="material" data-mode="{mode}" data-count="{count}">'
                f"<div><b>{escape(group['code'])}</b>{value}<small>{escape(group['model'])}</small>"
                f"<small>{escape(group['manufacturer'])} · {escape(group['package'])}</small></div>"
                f'<div class="units">{count} 件 / 板</div><div class="tags">{links}</div></div>'
            )
    return "".join(rows) + "</section>"
