"""Local, read-only comparison of two independently verified LCEDA deliveries."""

import json
from html import escape

from . import (
    pcb_artwork,
    pcb_delivery,
    pcb_plane,
    pcb_request,
    pcb_route_changes,
    pcb_stencil,
)
from .circuit import require
from .eda.fab_io import MIL
from .eda.native_pcb import rows
from .workflow import fingerprint


def connections(old, new):
    a, open_a = pcb_route_changes.groups(old)
    b, open_b = pcb_route_changes.groups(new)

    def unique(first, second):
        return {first[k]: list(k) for k in sorted(first.keys() - second.keys())}

    return {
        "before": unique(a, b),
        "after": unique(b, a),
        "renamed": [
            {"pins": list(k), "before": a[k], "after": b[k]}
            for k in sorted(a.keys() & b.keys())
            if a[k] != b[k]
        ],
        "no_longer_open": sorted(open_a - open_b),
        "newly_open": sorted(open_b - open_a),
    }


def _delta(a, b):
    return {
        key: {"before": a.get(key), "after": b.get(key)}
        for key in sorted(a.keys() | b.keys())
        if key not in a or key not in b or a[key] != b[key]
    }


def _identities(parts):
    return {
        ref: {
            **{
                k: p[k]
                for k in (
                    "code",
                    "mpn",
                    "manufacturer",
                    "value",
                    "package",
                    "device",
                    "footprint",
                    "pad_geometry",
                )
            },
            "pads": dict(p["pad_counts"]),
        }
        for ref, p in parts.items()
    }


def _source(doc):
    ((_, meta),) = rows(doc, "META")
    identity = meta.get("source", "")
    require(
        isinstance(identity, str) and all(identity.partition("|")),
        "缺少源库身份，无法跨工程对照",
    )
    return identity


def _geometry(footprint):
    # Ignore project-local primitive IDs, editor locks and display order.
    # Preserve repeated pin numbers and all physical fields, including masks.
    return fingerprint(
        sorted(
            fingerprint(
                {
                    k: v
                    for k, v in pad.items()
                    if k not in ("groupId", "locked", "zIndex")
                }
            )
            for _, pad in rows(footprint, "PAD")
        )
    )


def _design(path, expected):
    return from_verified(*pcb_delivery.verified_design(path, expected))


def from_verified(receipt, manifest, parts, docs):
    """Map native IDs only after the documents and cross-file checks have passed."""
    mapped = {}
    for ref, item in parts.items():
        footprint = docs["FOOTPRINT", item["footprint"]]
        mapped[ref] = {
            **item,
            "device": _source(docs["DEVICE", item["device"]]),
            "footprint": _source(footprint),
            "pad_geometry": _geometry(footprint),
        }
    routes = pcb_route_changes.collect(
        manifest, docs, parts, pcb_route_changes.groups(parts)[0]
    )
    # Older receipts do not include CAM agreement for the ground plane. Read
    # their native geometry for comparison without claiming a newer receipt.
    (board,) = [doc for (kind, _), doc in docs.items() if kind == "PCB"]
    native = pcb_plane.native(board, manifest["board"]["board_mm"])
    manifest = {
        **manifest,
        "native_construction": native,
        "native_stencils": pcb_stencil.definitions(docs, board),
        "native_openings_mm": pcb_artwork.expansion_rules(board),
    }
    return receipt, manifest, mapped, routes


def circuit_identity(design):
    """Freeze material, pad shape, every connection, open pin and schematic marking."""
    _, _, parts, _ = design
    return fingerprint(
        _identities(parts),
        {r: p["pins"] for r, p in parts.items()},
        {
            r: {n: [label, mark] for n, (_, label, mark) in p["sheet_pins"].items()}
            for r, p in parts.items()
        },
    )


def _placements(parts):
    return {
        ref: {"face": p["side"], "mil": p["at"][:2], "degrees": p["at"][2]}
        for ref, p in parts.items()
    }


def _printed(parts, evidence):
    """Compare actual GTO pen moves, irrespective of editor-local primitive IDs."""
    result = {}
    for ref, part in parts.items():
        marks = part["silk"]
        require(ref in marks, "未找到位号对应的制板文字")
        for text, moves in marks.items():
            # Convert back to integer Gerber coordinates. The verified native
            # origins and rotated font positions are floating point numbers.
            grid = [(round(x * 100000), round(y * 100000), op) for x, y, op in moves]
            x, y, _ = zip(*grid, strict=True)
            key = ref if text == ref else ref + " · 维护键"
            require(key not in result, "同一位置的丝印归属不明确")
            result[key] = {
                "text": text,
                "centre_mm": [(min(v) + max(v)) / 200000 for v in (x, y)],
                "stroke_mm": evidence["stroke_mm"],
                "geometry": fingerprint(grid),
            }
    require(
        len(result) == evidence["designators"] + evidence["legends"],
        "对照时缺少制板丝印记录",
    )
    return result


def _lettering(first, second, old, new):
    if not all("silk" in m for m in (first, second)):
        return None
    return _delta(_printed(old, first["silk"]), _printed(new, second["silk"]))


def _summary(document):
    receipt, manifest, _, _ = document
    board = manifest["board"]
    return {
        "sha256": receipt["sha256"],
        "version": receipt["version"],
        "format": manifest["format"],
        "board_mm": board["board_mm"],
        "nominal_mm": manifest["process"]["nominal_mm"],
        "constraints": pcb_request.describe(manifest["request"])
        if "request" in manifest
        else None,
        "parts": board["parts"],
        "materials": manifest["materials"],
        "pads": board["pads"],
        "traces": board["traces"],
        "vias": board["vias"],
        "floating": manifest["erc"]["floating"],
        "warnings": manifest["warnings"],
    }


def _originals(first, second):
    def same(prefix):
        a, b = (
            {k: v for k, v in m["files"].items() if k.startswith(prefix)}
            for m in (first, second)
        )
        require(a and b, "资料缺少待对照的原生文件")
        return a == b

    a, b = (m["native_construction"] for m in (first, second))
    return {
        "native_files_identical": same("project/"),
        "schematics_identical": same("project/sch/"),
        "panel_identical": same("project/panel/"),
        "mounts": _delta(a["mounts_mm"], b["mounts_mm"]),
        "ground": {
            "before": a["plane"],
            "after": b["plane"],
            "identical": a["plane"] == b["plane"],
            "both_cam_verified": all("construction" in m for m in (first, second)),
        },
    }


def compare(before, after):
    """Do not infer ancestry, functional equivalence, approval or an ordering decision."""
    _, first, old, old_routes = before
    _, second, new, new_routes = after
    common = old.keys() & new.keys()
    placements = _delta(_placements(old), _placements(new))
    keys = (
        "request",
        "process",
        "stack",
        "panel",
        "ports",
        "usb_pairs",
        "usb_routes",
        "construction",
        "artwork",
        "native_openings_mm",
        "via_sources",
        "assembly",
        "erc",
        "acceptance",
        "wire_labels",
        "sheet_index",
        "board",
        "warnings",
    )
    fields = _delta(
        {k: first[k] for k in keys if k in first},
        {k: second[k] for k in keys if k in second},
    )
    metrics = [
        {k: v for k, v in m["silk"].items() if k != "native"} if "silk" in m else None
        for m in (first, second)
    ]
    if metrics[0] != metrics[1]:
        fields["silk"] = dict(zip(("before", "after"), metrics, strict=True))
    return {
        "format": "alece.pcb-difference/5",
        "order_ready": False,
        "physical_verified": False,
        "before": _summary(before),
        "after": _summary(after),
        **_originals(first, second),
        "materials": _delta(_identities(old), _identities(new)),
        "stencils": _delta(first["native_stencils"], second["native_stencils"]),
        "placements": {r: row for r, row in placements.items() if r in common},
        "lettering": _lettering(first, second, old, new),
        "connections": connections(old, new),
        "routing": pcb_route_changes.compare(old_routes, new_routes),
        "records": fields,
        "files": _delta(first["files"], second["files"]),
    }


def _value(value):
    if value is None:
        return "未记录"
    if type(value) is list:
        return " · ".join(str(v) for v in value) or "无明确要求"
    return str(value)


def _table(labels, rows, *, highlight=False):
    head = "".join(f'<th scope="col">{escape(label)}</th>' for label in labels)
    content = []
    for row in rows:
        cells = "".join(
            f'<td data-label="{escape(label)}">{escape(_value(v))}</td>'
            for label, v in zip(labels, row, strict=True)
        )
        attr = ' class="changed"' if highlight and row[1] != row[2] else ""
        content.append(f"<tr{attr}>" + cells + "</tr>")
    if not content:
        return "<p>本项未发现差异。</p>"
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(content)}</tbody></table>"


def _component(p):
    if not p:
        return "无此位号"
    return (
        f"{p['code']} · {p['value']} · {p['package']} · {p['manufacturer']} · {p['mpn']} · "
        f"{sum(p['pads'].values())} 盘"
    )


def _material_rows(changes):
    labels = {
        "code": "立创料号",
        "mpn": "型号",
        "value": "参数",
        "manufacturer": "厂商",
        "package": "封装名",
        "device": "源库器件",
        "footprint": "源库封装",
        "pads": "各脚焊盘数",
        "pad_geometry": "焊盘几何",
    }
    for ref, pair in sorted(changes.items()):
        a, b = pair["before"], pair["after"]
        if not (a and b):
            label = "新增" if b else "移除"
        else:
            label = "、".join(s for k, s in labels.items() if a[k] != b[k])
        yield ref + " · " + label, _component(a), _component(b)


def _jump(report):
    groups = report["connections"]
    stats = (
        ("parts", "物料及封装", f"{len(report['materials'])} 个位号"),
        (
            "nets",
            "端点组变化",
            f"前 {len(groups['before'])} · 后 {len(groups['after'])}",
        ),
        ("places", "摆放变化", f"{len(report['placements'])} 个位号"),
        ("routes", "走线及过孔", f"{len(report['routing'])} 组端点"),
    )
    return (
        '<nav aria-label="差异摘要">'
        + "".join(
            f'<a href="#{section}"><b>{value}</b>{label}</a>'
            for section, label, value in stats
        )
        + "</nav>"
    )


def _placement(p):
    side = "顶面" if p["face"] == 1 else "底面"
    xy = ", ".join(f"{x * MIL:.6f}" for x in p["mil"])
    return f"{side} · {xy} mm · {p['degrees']}°"


def _rows(changes, render):
    return [
        (key, render(pair["before"]), render(pair["after"]))
        for key, pair in sorted(changes.items())
    ]


def _physical(report):
    def mount(row):
        if row is None:
            return "没有此孔"
        x, y, diameter = row
        return f"X {x:.6f}　Y {y:.6f}　孔径 {diameter:.6f}"

    def state(key):
        return "逐字节相同" if report[key] else "有文件变化"

    ground = report["ground"]
    comparison = "记录相同" if ground["identical"] else "记录有变化"
    evidence = (
        "两份底层制造图均已与各自的原生板核对。"
        if ground["both_cam_verified"]
        else "有旧版资料未附地铜核对记录，此处仅比较原生板。"
    )
    keys = (
        ("regions", "实体"),
        ("cutouts", "内轮廓"),
        ("strokes", "轮廓及辐条段数"),
        ("arcs", "其中圆弧"),
        ("geometry", "图元摘要"),
    )
    rows = [(name, ground["before"][k], ground["after"][k]) for k, name in keys]
    return (
        '<section><h2 id="native">原理图、拼板与孔位</h2>'
        f"<p>原理图及配置{state('schematics_identical')}，拼板{state('panel_identical')}。</p>"
        f"<p>有 {len(report['mounts'])} 个非金属化安装孔发生变化。坐标以板框左下角为原点，单位为 mm。</p>"
        + _table(("孔号", "前一份", "后一份"), _rows(report["mounts"], mount))
        + f"<h2>底层地铜</h2><p>原生地铜图元{comparison}。{evidence}"
        "轮廓起点和记录精度也会影响摘要，回流连续性仍需单独验证。</p>"
        + _table(("核对项", "前一份", "后一份"), rows, highlight=True)
        + '<a href="#top">返回摘要</a></section>'
    )


def _stencils(report):
    if "stencils" not in report:
        return ""

    def describe(value):
        return f"{value['count']} 个 · {value['geometry']}" if value else "未绘制"

    items = _rows(report["stencils"], describe)
    return (
        '<section><h2 id="stencils">封装自定义锡膏开口</h2>'
        f"<p>有 {len(items)} 个位号的开口记录不同。按封装内的局部坐标、层和轮廓对照，"
        "整件移动或旋转不会改变这项结果。板级扩展量和制造图形计数另列在核对记录中。</p>"
        + _table(("位号", "前一份", "后一份"), items)
        + '<a href="#top">返回摘要</a></section>'
    )


def _print_table(report):
    if "lettering" not in report:
        return ""
    title = '<section><h2 id="silk">顶层位号与维护键文字</h2>'
    if report["lettering"] is None:
        return title + "<p>至少一份旧资料没有逐笔核对记录，无法比较丝印。</p></section>"

    def describe(row):
        if not row:
            return "没有此标记"
        x, y = row["centre_mm"]
        return f"{row['text']} · X {x:.6f}　Y {y:.6f} · 线宽 {row['stroke_mm']} mm"

    items = _rows(report["lettering"], describe)
    return (
        title + f"<p>两份制板图中有 {len(items)} 处文字、位置或笔画发生变化。"
        "表中坐标取文字笔画外框中心，以板框左下角为原点，单位为 mm。"
        "即使中心相同，笔画也可能不同。封装装饰线另行核对。</p>"
        + _table(("标记", "前一份", "后一份"), items)
        + '<a href="#top">返回摘要</a></section>'
    )


def render(report):
    """Self-contained local report, including the full source of each difference."""
    labels = {
        "board_mm": "板框宽、高 (mm)",
        "nominal_mm": "标称板厚 (mm)",
        "constraints": "明确的制板要求",
        "parts": "板上器件",
        "materials": "物料种类",
        "pads": "焊盘",
        "traces": "走线段",
        "vias": "过孔",
        "floating": "已复核的浮脚",
        "warnings": "制造提示",
        "format": "资料格式",
        "version": "工程版本",
        "sha256": "整包 SHA-256",
    }
    fields = {
        "request": "原始制板要求",
        "process": "加工条件",
        "stack": "叠层",
        "panel": "操作件与维护键",
        "ports": "接口位置和插入方向",
        "usb_pairs": "USB 分网统计",
        "usb_routes": "USB 正反插路径",
        "construction": "独立安装孔与底层地铜",
        "artwork": "铜焊盘、阻焊与锡膏图形计数",
        "native_openings_mm": "板级阻焊与锡膏默认扩展量（mm）",
        "via_sources": "过孔来源",
        "assembly": "安装形式",
        "erc": "电气规则",
        "acceptance": "验收端点",
        "wire_labels": "原理图导线标注",
        "sheet_index": "原理图跨页接线索引",
        "silk": "制板丝印尺寸与间距",
        "board": "板框与布线统计",
        "warnings": "提示数量",
    }
    columns = ("核对项", "前一份", "后一份")
    summary = _table(
        columns,
        (
            (v, report["before"][k], report["after"][k])
            for k, v in labels.items()
            if k not in ("sha256", "version", "format")
        ),
        highlight=True,
    )
    proofs = _table(
        columns,
        (
            (labels[k], report["before"][k], report["after"][k])
            for k in ("format", "version", "sha256")
        ),
    )
    material_proofs = ""
    if report["materials"]:
        raw = json.dumps(
            report["materials"], ensure_ascii=False, indent=2, sort_keys=True
        )
        material_proofs = f"<details><summary>源库身份、脚号和焊盘摘要</summary><pre>{escape(raw)}</pre></details>"
    pins = report["connections"]
    changes = []
    for stage, label in (("before", "前一份"), ("after", "后一份")):
        changes.extend(
            (label, net, terminals) for net, terminals in sorted(pins[stage].items())
        )
    for name, label in (("no_longer_open", "前一份"), ("newly_open", "后一份")):
        if pins[name]:
            changes.append((label, "独有的空脚记录", pins[name]))
    for row in pins["renamed"]:
        changes.append(("端点相同", row["before"] + " → " + row["after"], row["pins"]))
    details = []
    for k, row in sorted(report["records"].items()):
        raw = json.dumps(row, ensure_ascii=False, indent=2, sort_keys=True)
        details.append(
            f"<details><summary>{escape(fields[k])}</summary><pre>{escape(raw)}</pre></details>"
        )
    native = (
        "原生工程文件逐字节相同"
        if report["native_files_identical"]
        else "原生工程文件有变化"
    )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<title>ALECE · 两份 PCB 的差异</title>
<style>
body{{margin:auto;max-width:960px;padding:4vw;font:16px/1.6 system-ui,'Microsoft YaHei',sans-serif;color:#183e38;background:#fffcf5}}
h1,h2{{line-height:1.3}}h2{{margin-top:2em}}small{{color:#007257;font-weight:bold;letter-spacing:.08em}}
p{{max-width:48em}}table{{width:100%;table-layout:fixed;border-collapse:collapse;font-size:14px}}
th,td{{vertical-align:top;text-align:left;padding:.65em;border-bottom:1px solid #cbded2;overflow-wrap:anywhere}}
th{{background:#e7f3eb}}th:first-child{{width:21%}}
summary{{cursor:pointer;font-weight:bold;padding:.65em 0}}details{{border-bottom:1px solid #cbded2}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px}}strong{{color:#924415}}
nav,.route-pair,.route-info{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:1em}}
nav{{margin:1.5em 0;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}}
a{{color:#016047;text-underline-offset:.2em}}
nav a{{display:block;padding:1em;background:#e7f3eb;border-top:3px solid #08765e;font-size:14px}}
nav a:hover,nav a:focus-visible{{background:#d1ebe0}}nav b{{display:block;font-size:1.35em}}
.changed td{{background:#fff0d9;font-weight:600}}.changed td:first-child::before{{content:"变化 · ";color:#914615}}
figure{{margin:0}}figcaption{{font-size:14px;margin-bottom:.5em}}
svg{{box-sizing:border-box;width:100%;border:1px solid #91b4aa;background:white;stroke-linecap:round;fill:none}}
circle{{stroke:#183e38}}.layer-1{{stroke:#008058}}.layer-2{{stroke:#cf5415}}
h2{{scroll-margin-top:12px}}summary,p,main{{overflow-wrap:anywhere}}section>a{{display:inline-block;margin-top:1em}}
@media(max-width:650px){{
 nav{{grid-template-columns:repeat(2,minmax(0,1fr))}}nav a{{padding:.7em}}
 .route-pair,.route-info{{grid-template-columns:1fr;gap:.4em}}.route-info p{{margin:.35em 0}}
 table,tbody,tr,td{{display:block}}thead{{position:absolute;clip-path:inset(100%);height:1px;width:1px;overflow:hidden}}
 td{{padding:.3em .5em;border:none;display:grid;grid-template-columns:5em minmax(0,1fr)}}
 td:first-child{{display:block;background:#e7f3eb;font-weight:600;margin-top:.5em}}
 td+td::before{{content:attr(data-label);color:#445c54;font-weight:500}}
}}
@media print{{body{{padding:0}}tr,figure{{break-inside:avoid}}section>a{{display:none}}}}
</style><main id="top"><small>ALECE　/　嘉立创 EDA 专业版</small>
<h1>两份 PCB 的差异</h1><p><strong>{native}。</strong>两份资料均已按独立回执离线核对。
文件变化可能来自工程编号或重新导出。请逐项判断是否符合改板意图。</p>
{_jump(report)}
<details><summary>核对两份资料的版本和整包摘要</summary>{proofs}</details>
<h2>制板要求与实际读数</h2>{summary}
{_physical(report) if "ground" in report else ""}
{_print_table(report)}
{_stencils(report)}
<section><h2 id="parts">物料与封装</h2>{_table(columns, _material_rows(report["materials"]))}
{material_proofs}<a href="#top">返回摘要</a></section>
<section><h2 id="nets">逐脚连接</h2><p>按位号和脚号核对整组端点。改名但端点未变的网络单列。
位号改变、器件增减或原脚位改为连接都会影响对照，请结合物料一起看。</p>
{_table(("出现位置", "网络", "端点"), changes)}<a href="#top">返回摘要</a></section>
<section><h2 id="places">同位号的摆放变化</h2><p>坐标使用原生 PCB 的器件原点，角度为工程旋转角。</p>
{_table(columns, _rows(report["placements"], _placement))}
<a href="#top">返回摘要</a></section>
<section><h2 id="routes">逐网走线与过孔</h2>{pcb_route_changes.render(report)}
<a href="#top">返回摘要</a></section>
<h2>其他记录</h2>{"".join(details) or "<p>本项未发现差异。</p>"}
<details><summary>文件摘要的变化</summary>{_table(columns, _rows(report["files"], _value))}</details>
<p>对照只描述两份资料所记录的事实。未推定版本先后关系、功能等价性或生产许可。
没有启动 EDA、调用模型或下单。实物功能仍须验证。</p></main></html>"""


def run(first, first_hash, second, second_hash, out):
    if out.exists():
        raise FileExistsError("请选择新的对照目录")
    a = _design(first, first_hash)
    b = _design(second, second_hash)
    report = compare(a, b)
    return save(report, out)


def save(report, out):
    """Save an independent report without modifying either source."""
    text = render(report)
    out.mkdir(parents=True, exist_ok=False)
    with (out / "changes.json").open("xb") as f:
        f.write(pcb_delivery.encode(report))
    with (out / "index.html").open("xb") as f:
        f.write(text.encode("utf-8"))
    return report
