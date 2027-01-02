"""A local, portable LCEDA design review. No release for ordering or power-up."""

import hashlib
import json
import re
import uuid
import zipfile
from html import escape
from io import BytesIO
from zlib import error as ZlibError

from . import (
    board_study,
    jlc_holes,
    jlc_smt,
    pcb_artwork,
    pcb_assembly,
    pcb_atlas,
    pcb_compare,
    pcb_contract,
    pcb_faces,
    pcb_guide,
    pcb_hole_guide,
    pcb_part_review,
    pcb_plane,
    pcb_ports,
    pcb_projection,
    pcb_repairs,
    pcb_silk,
    pcb_usb,
    sheet_index,
    sheet_labels,
    system_handoff,
    usb_routes,
)
from .circuit import require
from .eda.client import write
from .eda.native_pcb import documents
from .workflow import fingerprint, read

LEGACY = "alece.pcb-review/1"
DIMENSIONS = "alece.pcb-review/2"
USB = "alece.pcb-review/3"
PORTS = "alece.pcb-review/4"
ROUTES = "alece.pcb-review/5"
ATLAS = "alece.pcb-review/6"
PLANE = "alece.pcb-review/7"
LAYERS = "alece.pcb-review/8"
ARTWORK = "alece.pcb-review/9"
REPAIRS = "alece.pcb-review/10"
PARTS = "alece.pcb-review/11"
PROJECTION = "alece.pcb-review/12"
FACES = "alece.pcb-review/13"
INDEXED = "alece.pcb-review/14"
WIRE_LABELS = "alece.pcb-review/15"
SILK = "alece.pcb-review/16"
ASSEMBLY = "alece.pcb-review/17"
MATCHING = "alece.pcb-review/18"
PROCESS = "alece.pcb-review/19"
PRECISION = "alece.pcb-review/20"
SMT_LAYOUT = "alece.pcb-review/21"
HOLES = "alece.pcb-review/22"
DUAL_LAYER = "alece.pcb-review/23"
FORMAT = "alece.pcb-review/24"
WITH_ROUTING = (FORMAT,)
WITH_DUAL_LAYER = (DUAL_LAYER, *WITH_ROUTING)
WITH_HOLES = (HOLES, *WITH_DUAL_LAYER)
WITH_SMT_LAYOUT = (SMT_LAYOUT, *WITH_HOLES)
WITH_PRECISION = (PRECISION, *WITH_SMT_LAYOUT)
WITH_PROCESS = (PROCESS, *WITH_PRECISION)
WITH_MATCHING = (MATCHING, *WITH_PROCESS)
WITH_ASSEMBLY = (ASSEMBLY, *WITH_MATCHING)
WITH_SILK = (SILK, *WITH_ASSEMBLY)
WITH_LABELS = (WIRE_LABELS, *WITH_SILK)
WITH_INDEX = (INDEXED, *WITH_LABELS)
WITH_FACES = (FACES, *WITH_INDEX)
WITH_PROJECTION = (PROJECTION, *WITH_FACES)
WITH_PARTS = (PARTS, *WITH_PROJECTION)
WITH_REPAIRS = (REPAIRS, *WITH_PARTS)
WITH_ARTWORK = (ARTWORK, *WITH_REPAIRS)
WITH_LAYERS = (LAYERS, *WITH_ARTWORK)
WITH_PLANE = (PLANE, *WITH_LAYERS)
WITH_ATLAS = (ATLAS, *WITH_PLANE)
WITH_ROUTES = (ROUTES, *WITH_ATLAS)
WITH_PORTS = (PORTS, *WITH_ROUTES)
WITH_BOARD = (DIMENSIONS, USB, *WITH_PORTS)
WITH_USB = (USB, *WITH_PORTS)
INDEX = "manifest.json"
GUIDE = "先读我.html"
MAX_BYTES = 128_000_000
MAX_MEMBER = 64_000_000
NATIVE = re.compile(
    r"project/(?:ALECE-Design-[0-9a-f]{8}\.eprj3|pcb/PCB1\.epcb2"
    r"|sch/Schematic1/(?:P[1-9][0-9]*\.esch2|Schematic1\.ecfg)|panel/Panel1\.epan2)"
)
HASH = re.compile("[0-9a-f]{64}")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(obj):
    return (
        json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        + "\n"
    ).encode()


def name(version):
    require(type(version) is str and HASH.fullmatch(version), "PCB 版本无效")
    return f"ALECE-PCB-{version[:12]}-review.zip"


def checks(summary, review, spec):
    """Keep the design, manufacturing files, and physical verification separate."""
    proof = review.get("model_readback") or {}
    opened = proof.get("open_checks") or {}
    unresolved = []
    if not (
        review["status"] == "review"
        and review["order_ready"] is False
        and not review["failed"]
        and review.get("via_sources", {}).get("rule") == "requested"
        and summary["routing_complete"] is True
        and summary["drc_state"] == "passed"
        and summary["drc"] == summary["ratlines"] == summary["sheet_errors"] == 0
    ):
        unresolved.append("缺少当前版的布线规则、制造预审或独立重开记录")
    if (
        review["other_rules"]
        or opened.get("unassessed")
        or (
            review["float_count"] and opened.get("float_count") != review["float_count"]
        )
    ):
        unresolved.append("存在未复核的 ERC 项")
    if (
        not proof.get("checks")
        or proof.get("changed_after_review")
        or any(
            not item["ends"] or any(end["matches"] is not True for end in item["ends"])
            for item in proof.get("checks", [])
        )
    ):
        unresolved.append("验收项缺少实接引脚证据，或复核后发生了变化")
    electrical = spec["electrical_review"]
    if electrical["issues"] or electrical["implementation_gaps"]:
        unresolved.append("仍有电气冲突或未实现的要求")
    if (
        summary["board_mm"] != review.get("board_mm")
        or summary["parts"] != review.get("parts")
        or summary["pads"] != review.get("library", {}).get("pads")
        or summary["vias"] != review.get("drills", {}).get("via_subset")
    ):
        unresolved.append("板框、器件、焊盘或过孔数量与制造资料不一致")
    return unresolved


def facts(version, summary, review):
    process = review["pcb_process"]
    return {
        "format": LEGACY,
        "version": version,
        "order_ready": False,
        "physical_verified": False,
        "stock_verified": False,
        "scope": "pcb_review",
        "board": {
            k: summary[k]
            for k in (
                "board_mm",
                "parts",
                "pads",
                "traces",
                "vias",
                "pages",
                "ratlines",
                "drc",
                "sheet_errors",
            )
        },
        "process": {
            "source": process["source"],
            "layers": 2,
            "outer_oz": 1,
            "material": "FR-4",
            "nominal_mm": process["nominal_mm"],
            "thickness_range_mm": process["thickness_range_mm"],
            "outline_pm_mm": process["outline_pm_mm"],
        },
        "via_sources": review["via_sources"],
        "erc": {
            "floating": review["float_count"],
            "unassessed": 0,
            "other": len(review["other_rules"]),
        },
        "acceptance": [
            {
                "check": row["check"],
                "origin": row.get("origin", "unknown"),
                "extra": row.get("extra"),
                "terminals": [
                    {"pin": end["pin"], "net": end["actual"], "part": end["code"]}
                    for end in row["ends"]
                ],
            }
            for row in review["model_readback"]["checks"]
        ],
        "assembly": {mode: len(refs) for mode, refs in review["mounting"].items()},
        "materials": len(review["materials"]),
        "warnings": len(review["warnings"]),
    }


def inventory(source, root, summary, artifacts):
    """Explicit allowlist. Never archive raw decisions, transcripts or the workspace."""
    core = source / "core"
    original = core / "project"
    files = {"review/layout.png": core / "layout.png"}
    for i in range(1, summary["pages"] + 1):
        files[f"review/P{i}.png"] = core / f"schematic-{i}.png"
    for f in sorted(original.rglob("*")):
        if f.is_dir():
            continue
        key = f.relative_to(core).as_posix()
        if f.suffix.lower() in {".eprj3", ".epcb2", ".esch2", ".ecfg", ".epan2"}:
            require(
                NATIVE.fullmatch(key) and f.resolve() == f, "原生工程包含无法核实的文档"
            )
            files[key] = f
    for f in artifacts:
        files["manufacturing/" + f] = root / "files" / f
    return files


def paths(manifest):
    n = manifest["board"]["pages"]
    require(type(n) is int and n > 0, "图纸页数异常")
    index = manifest["entry"]
    require(
        type(index) is str and index.endswith(".eprj3") and NATIVE.fullmatch(index),
        "原生工程入口异常",
    )
    return {
        index,
        "project/pcb/PCB1.epcb2",
        "project/sch/Schematic1/Schematic1.ecfg",
        "project/panel/Panel1.epan2",
        "review/layout.png",
        GUIDE,
        *((pcb_atlas.FILE,) if manifest["format"] in WITH_ATLAS else ()),
        *(pcb_assembly.FILES if manifest["format"] in WITH_ASSEMBLY else ()),
        *((pcb_hole_guide.FILE,) if manifest["format"] in WITH_HOLES else ()),
        "manufacturing/bom.csv",
        "manufacturing/pnp.csv",
        "manufacturing/gerber.zip",
        "manufacturing/评审说明.txt",
        "manufacturing/" + system_handoff.FILE,
        *(f"review/P{i}.png" for i in range(1, n + 1)),
        *(f"project/sch/Schematic1/P{i}.esch2" for i in range(1, n + 1)),
    }


def render(manifest):
    b = manifest["board"]
    s = manifest["process"]
    m = manifest["assembly"]
    w, h = b["board_mm"]
    origins = {
        "user": "用户要求",
        "design": "设计选择",
        "test": "验证条件",
        "unknown": "来源未分类",
    }
    endpoints = []
    for item in manifest["acceptance"]:
        pins = "　".join(
            escape(f"{p['pin']} → {p['net']} · {p['part']}") for p in item["terminals"]
        )
        extra = " · 含未实现的附加设想" if item["extra"] else ""
        endpoints.append(
            f"<li><b>第 {item['check']} 项 · {origins[item['origin']]}{extra}</b><br>{pins}</li>"
        )
    vias = "".join(
        f"<li>{escape(s)}</li>"
        for s in pcb_contract.describe_vias(manifest["via_sources"])
    )
    sheets = " ".join(
        f'<a href="review/P{i}.png">第 {i} 页</a>' for i in range(1, b["pages"] + 1)
    )
    atlas = (
        f'<p><a href="{pcb_atlas.FILE}">打开原理图与 PCB 逐脚对照</a>　按键、接口和验收项都可以追到物理脚、焊盘位置与走线。</p>'
        if manifest["format"] in WITH_ATLAS
        else ""
    )
    if "part_review" in manifest:
        count, items = len(manifest["repairs"]), len(manifest["part_review"])
        atlas += (
            f'<p><a href="{pcb_atlas.FILE}#repairs">查看原模型复核</a>'
            f"　{count} 处引脚改线，{items} 条物料变动。点击位号查看实际焊盘。</p>"
        )
    elif "repairs" in manifest:
        count = len(manifest["repairs"])
        atlas += (
            f'<p><a href="{pcb_atlas.FILE}#repairs">原模型复核 · {count} 处接线修订</a>'
            "　可对照接线初稿，查看修订后的实际焊盘。</p>"
            if count
            else "<p>原模型完成复核，本轮没有逐脚改线。</p>"
        )
    production = pcb_hole_guide.guide(manifest) + jlc_smt.guide(manifest)
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src 'self' file:; base-uri 'none'">
<title>ALECE · PCB 交付核对</title>
<style>body{{max-width:780px;margin:auto;padding:clamp(16px,5vw,54px);background:#f6f8f6;color:#173c35;font:16px/1.65 system-ui,sans-serif;overflow-wrap:anywhere}}h1{{font-size:1.7rem}}h2{{font-size:1.15rem}}section{{padding:1rem 1.25rem;background:#fff;border:1px solid #d4e0db;border-radius:12px;margin:1rem 0}}a{{color:#00665c;text-underline-offset:4px;display:inline-block;padding:.2em .4em .2em 0}}img{{width:100%;max-height:440px;object-fit:contain}}ul{{padding-left:1.3em}}li{{margin:.5em 0}}.warn{{background:#fff3dc;color:#744108;border-left:4px solid #ba671d;padding:.75rem}}small{{color:#49655d}}@media print{{section{{break-inside:avoid}}}}</style>
<main><small>ALECE　/　嘉立创 EDA 专业版　/　{manifest["version"][:12]}</small>
<h1>PCB 设计资料核对</h1>
<p class="warn">评审稿 · 暂勿下单或上电。保留 {manifest["warnings"]} 条制造预审提示。先读 <a href="manufacturing/评审说明.txt">评审说明</a>，再核对板厂处理方式、极性、供电和实物功能。</p>
<section><h2>打开可编辑工程</h2>
<p>完整解压到新文件夹，保留目录结构。用嘉立创 EDA 专业版打开 <b>{escape(manifest["entry"])}</b>。修改后请重新核对并导出，旧资料只对应本版。</p>
{atlas}<a href="review/layout.png"><img alt="独立重开后的 PCB" src="review/layout.png"></a>
<p>原理图预览　{sheets}</p>
<p>{b["parts"]} 个器件 · {b["pads"]} 个焊盘 · {b["traces"]} 段走线 · {b["vias"]} 个过孔</p>
<p>独立重开后 DRC {b["drc"]} 项，飞线 {b["ratlines"]} 条，图纸错误 {b["sheet_errors"]} 项。ERC 保留 {manifest["erc"]["floating"]} 个浮脚，均已交原模型复核。仍须核对上电和闲置输入状态。</p></section>
<section><h2>核对制板条件</h2><p>{w} × {h} mm · 双面 FR-4 · 外层 1 oz · 标称板厚 {s["nominal_mm"]} mm。板厚公差范围 {"–".join(map(str, s["thickness_range_mm"]))} mm，普锣外形 ±{s["outline_pm_mm"]} mm。改变工艺、铜厚或叠层后需重新检查。</p>
<ul>{vias}</ul><p>制造层和钻孔保存在 manufacturing/gerber.zip。请勿把整个资料包提交给板厂。</p></section>
{sheet_index.guide(manifest)}{pcb_silk.guide(manifest)}{pcb_plane.render(manifest)}{pcb_artwork.render(manifest)}{pcb_faces.guide(manifest)}{pcb_guide.render(manifest) if manifest["format"] in WITH_BOARD else ""}{pcb_ports.render(manifest) if manifest["format"] in WITH_PORTS else ""}{usb_routes.render(manifest.get("usb_routes", {}))}{pcb_usb.render(manifest.get("usb_pairs")) if manifest["format"] in WITH_USB else ""}{pcb_projection.render(manifest)}<section><h2>核对采购和装配</h2>
<p>{manifest["materials"]} 种立创物料，表贴 {m["surface"]} 件、通孔 {m["through"]} 件、混合 {m["mixed"]} 件。全件坐标含通孔或混合器件，须确认装配方式。未核实实时库存、代贴资格或实物方向。</p>
{pcb_assembly.guide(manifest)}<a href="manufacturing/{system_handoff.FILE}">按位号查找物料</a>　<a href="manufacturing/bom.csv">物料表</a>　<a href="manufacturing/pnp.csv">全件坐标</a></section>
{production}<section><h2>从验收项查到引脚</h2><p>以下编号对应原工程的验收表，仅列出已核实的实接端点。请回到原工程查看需求原文，逐项验证实际效果。</p>
<ul>{"".join(endpoints)}</ul></section>
<small>本地 PCB 资料包内含设计文件。未附原始模型收发记录、用户配置、外壳或固件。分享前请核查隐私和授权。<a href="manifest.json">文件校验清单</a></small></main></html>""".encode()


def _bytes(f, limit=MAX_MEMBER):
    require(
        f.resolve() == f and f.is_file() and 0 < f.stat().st_size <= limit,
        "交付资料缺失、过大或路径变更",
    )
    data = f.read_bytes()
    require(0 < len(data) <= limit, "文件大小异常")
    return data


def contents(
    source,
    root,
    version,
    summary,
    review,
    receipt,
    *,
    edition=FORMAT,
    magnify=True,
    desk_parts=None,
):
    manifest = facts(version, summary, review)
    if "board" in summary.get("layout_checks", {}):
        manifest.update(pcb_guide.evidence(source, summary, review), format=DIMENSIONS)
        if edition in WITH_USB:
            decision = read(source / "decision.json")
            spec = decision["spec"]
            obs = read(source / "core/observe.json")
            manifest.update(format=edition, usb_pairs=pcb_usb.observed(spec, obs))
            if edition in WITH_REPAIRS:
                manifest["repairs"] = pcb_repairs.observed(
                    decision["system_record"], review["model_readback"]
                )
            if edition in WITH_PARTS:
                manifest["part_review"] = pcb_part_review.observed(
                    review["model_readback"]
                )
            if edition in WITH_PROJECTION:
                report = read(root / "native/review.json")
                require(report["version"] == version, "USB 预审版本不符")
                manifest["usb_projection"] = pcb_projection.recorded(
                    manifest["usb_pairs"], report["usb_copper"]
                )
            if edition in WITH_PORTS:
                design = board_study.compose(spec)
                manifest["ports"] = pcb_ports.observed(design, obs)
                if edition in WITH_INDEX:
                    manifest["sheet_index"] = sheet_index.summary(design)
                if edition in WITH_LABELS:
                    manifest["wire_labels"] = sheet_labels.summary(design)
            if edition in WITH_ROUTES:
                saved = source / "core" / pcb_guide.BOARD
                docs, board = documents(_bytes(saved).decode("utf-8-sig"))
                manifest["usb_routes"] = usb_routes.observed(
                    manifest["usb_pairs"], docs, board, obs
                )
                if edition in WITH_PLANE:
                    manifest["construction"] = pcb_plane.observed(
                        board, summary["board_mm"], obs
                    )
    files = inventory(source, root, summary, receipt["printable"])
    entries = [k for k in files if k.endswith(".eprj3")]
    require(len(entries) == 1, "嘉立创原生工程入口不唯一")
    manifest["entry"] = entries[0]
    pieces = {}
    make_atlas = manifest["format"] in WITH_ATLAS
    expected = set(files) | {GUIDE}
    if make_atlas:
        expected.add(pcb_atlas.FILE)
    if manifest["format"] in WITH_ASSEMBLY:
        expected.update(pcb_assembly.FILES)
    if manifest["format"] in WITH_HOLES:
        expected.add(pcb_hole_guide.FILE)
    require(expected == paths(manifest), "工程、图页或制造资料清单不完整")
    total = 0
    for key, f in files.items():
        data = _bytes(f)
        total += len(data)
        require(total <= MAX_BYTES, "交付资料总量超过本地核对限额")
        if key.startswith("manufacturing/"):
            require(digest(data) == receipt["files"][f.name], "预审文件与核对清单不符")
        pieces[key] = data
    if make_atlas:
        artwork = {}
        silk = {} if manifest["format"] in WITH_SILK else None
        smt = {} if manifest["format"] in WITH_PROCESS else None
        holes = {} if manifest["format"] in WITH_HOLES else None
        graphics = {} if manifest["format"] in WITH_FACES else None
        parts, docs = pcb_compare.verify(
            manifest,
            pieces[pcb_guide.BOARD],
            pieces.__getitem__,
            collect_artwork=artwork,
            graphics=graphics,
            collect_silk=silk,
            collect_smt=smt,
            collect_holes=holes,
        )
        if holes is not None:
            manifest["hole_process"] = holes
            jlc_holes.reopened(manifest, obs)
            diagram = pcb_hole_guide.drawing(manifest)
            require(len(diagram) <= MAX_MEMBER, "钻孔定位图超过核对限额")
            pieces[pcb_hole_guide.FILE] = diagram
            total += len(diagram)
        if smt is not None:
            manifest["smt_process"] = smt
            jlc_smt.reopened(manifest, obs)
        if desk_parts is not None:
            desk_parts.update(parts)
        if silk is not None:
            checked = summary["layout_checks"]["silk"]
            require(
                checked and checked == {k: silk[k] for k in checked},
                "制板丝印与原工程独立回读不符",
            )
            manifest["silk"] = silk
        if manifest["format"] in WITH_ARTWORK:
            require(set(artwork) == {"T", "B"}, "缺少双面制造图形对照")
            manifest["artwork"] = artwork
        if graphics is not None:
            manifest["face_view"] = pcb_faces.summary(graphics)
        if manifest["format"] in WITH_ASSEMBLY:
            size = manifest["board"]["board_mm"] if edition in WITH_MATCHING else None
            manifest["assembly_plan"], tables = pcb_assembly.documents(parts, size=size)
            pcb_assembly.reopened(
                manifest["assembly_plan"], obs, parts=parts, size=size
            )
            pieces.update(tables)
            total += sum(map(len, tables.values()))
        page = pcb_atlas.render(
            manifest, parts, docs, magnify=magnify, graphics=graphics
        )
        require(
            len(page) <= MAX_MEMBER and total + len(page) <= MAX_BYTES,
            "逐脚对照超出核对限额",
        )
        pieces[pcb_atlas.FILE] = page
        total += len(page)
    pieces[GUIDE] = render(manifest)
    require(total + len(pieces[GUIDE]) <= MAX_BYTES, "交付资料总量超过本地核对限额")
    manifest["files"] = {k: digest(v) for k, v in pieces.items()}
    pieces[INDEX] = encode(manifest)
    require(
        board_study.digest(source, summary) == version
        and read(source / "study.json") == {"version": version, "summary": summary},
        "生成交付包时工程已变化",
    )
    return pieces


def _zip(pieces):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        for key in sorted(pieces):
            out.writestr(
                zipfile.ZipInfo(key), pieces[key], compress_type=zipfile.ZIP_DEFLATED
            )
    return buf.getvalue()


def _manifest_fields(manifest):
    """Bind fields to the receipt edition. Unknown release claims are never valid."""
    edition = manifest["format"]
    if edition not in (LEGACY, *WITH_BOARD):
        return False
    fields = {
        "format",
        "version",
        "entry",
        "files",
        "scope",
        "order_ready",
        "physical_verified",
        "stock_verified",
        "assembly",
        "board",
        "erc",
        "materials",
        "process",
        "via_sources",
        "acceptance",
        "warnings",
    }
    if edition in WITH_BOARD:
        fields.update(("stack", "request", "panel"))
    if "inside_pads" in manifest:
        fields.add("inside_pads")
    for key, versions in (
        ("usb_pairs", WITH_USB),
        ("ports", WITH_PORTS),
        ("usb_routes", WITH_ROUTES),
        ("construction", WITH_PLANE),
        ("artwork", WITH_ARTWORK),
        ("repairs", WITH_REPAIRS),
        ("part_review", WITH_PARTS),
        ("usb_projection", WITH_PROJECTION),
        ("face_view", WITH_FACES),
        ("sheet_index", WITH_INDEX),
        ("wire_labels", WITH_LABELS),
        ("silk", WITH_SILK),
        ("assembly_plan", WITH_ASSEMBLY),
        ("smt_process", WITH_PROCESS),
        ("hole_process", WITH_HOLES),
    ):
        if edition in versions:
            fields.add(key)
    return manifest.keys() == fields


def verify(raw, expected, *, pieces=None):
    """Inspect in memory without extracting or running files. Require a trusted outer hash."""
    return _verified(raw, expected, pieces=pieces)[0]


def _verified(raw, expected, *, pieces=None):
    require(
        type(expected) is str
        and HASH.fullmatch(expected)
        and len(raw) <= MAX_BYTES
        and digest(raw) == expected,
        "PCB 资料包摘要与原始回执不符",
    )
    try:
        with zipfile.ZipFile(BytesIO(raw)) as src:
            members = src.infolist()
            names = {i.filename for i in members}
            require(
                len(names) == len(members)
                and INDEX in names
                and all(
                    0 < i.file_size <= MAX_MEMBER
                    and i.orig_filename == i.filename
                    and i.compress_type == zipfile.ZIP_DEFLATED
                    and not i.flag_bits & 1
                    and i.external_attr >> 28 in (0, 8)
                    for i in members
                )
                and sum(i.file_size for i in members) <= MAX_BYTES
                and src.getinfo(INDEX).file_size < 2_000_000,
                "资料包项重复、类型异常或大小超限",
            )
            original = src.read(INDEX)
            manifest = json.loads(original.decode("utf-8"))
            require(
                _manifest_fields(manifest)
                and manifest["scope"] == "pcb_review"
                and manifest["order_ready"]
                is manifest["stock_verified"]
                is manifest["physical_verified"]
                is False
                and HASH.fullmatch(manifest["version"])
                and original == encode(manifest)
                # Bound expansion by what the archive actually contains. Each
                # page must have both a native sheet and a corresponding PNG.
                and type(manifest["board"]["pages"]) is int
                and 0 < manifest["board"]["pages"] <= (len(names) - 1) // 2
                and paths(manifest) == set(manifest["files"]) == names - {INDEX},
                "PCB 文件清单、用途或验收状态不符",
            )
            if pieces is not None:
                require(original == pieces[INDEX], "资料清单与本次工程或预审不符")
            for key, checksum in manifest["files"].items():
                require(digest(src.read(key)) == checksum, "资料包内文件已变化")
            native = src.read(pcb_guide.BOARD)
            if manifest["format"] == LEGACY:
                require(manifest["process"]["nominal_mm"] == 1.6, "与旧版资料清单不符")
            pcb_guide.check(manifest, native)
            graphics = {} if manifest["format"] in WITH_FACES else None
            parts, docs = pcb_compare.verify(
                manifest, native, src.read, graphics=graphics
            )
            if "hole_process" in manifest:
                require(
                    src.read(pcb_hole_guide.FILE) == pcb_hole_guide.drawing(manifest),
                    "钻孔定位图与过孔、槽孔和无铜孔记录不符",
                )
            if "assembly_plan" in manifest:
                size = (
                    manifest["board"]["board_mm"]
                    if manifest["format"] in WITH_MATCHING
                    else None
                )
                pcb_assembly.verify(
                    manifest["assembly_plan"], parts, src.read, size=size
                )
            if manifest["format"] in WITH_ATLAS:
                page = src.read(pcb_atlas.FILE)
                require(
                    page == pcb_atlas.render(manifest, parts, docs, graphics=graphics)
                    or (
                        manifest["format"] == ATLAS
                        and page
                        == pcb_atlas.render(manifest, parts, docs, magnify=False)
                    ),
                    "逐脚对照与原生网络、焊盘或已复核端点不一致",
                )
            require(
                src.read(GUIDE) == render(manifest),
                "资料包中的说明或尺寸与清单不符",
            )
    except (
        zipfile.BadZipFile,
        ZlibError,
        EOFError,
        RuntimeError,
        RecursionError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
        ArithmeticError,
    ) as exc:
        raise ValueError("无法完整核对 PCB 资料包") from exc
    receipt = {
        **({"format": manifest["format"]} if manifest["format"] in WITH_USB else {}),
        "version": manifest["version"],
        "sha256": expected,
        "files": len(members),
        "status": "verified",
        "order_ready": False,
        "bytes": len(raw),
    }
    return receipt, manifest, parts, docs


def verified_design(path, expected):
    """Return only facts checked against this exact in-memory copy of the package."""
    return _verified(_bytes(path.resolve(strict=True), MAX_BYTES), expected)


def inspect_file(path, expected):
    return verify(_bytes(path.resolve(strict=True), MAX_BYTES), expected)


def location(root, *, fresh=False):
    """A repair gets its own directory. Never replace a broken receipt."""
    folder = root / "pcb-delivery"
    last = 1 if folder.exists() else 0
    for sub in root.glob("pcb-delivery-*"):
        if match := re.fullmatch(r"pcb-delivery-([1-9]\d{0,5})", sub.name):
            last = max(last, int(match[1]))
    index = last + int(fresh)
    require(index < 1_000_000, "资料包目录编号异常")
    if index > 1:
        folder = root / f"pcb-delivery-{index}"
    require(folder.resolve() == folder, "交付目录变更")
    return folder


def _stored(folder, key, pieces):
    require(
        {p.name for p in folder.iterdir()} == {key, "receipt.json"},
        "交付目录有文件增减",
    )
    saved = json.loads(_bytes(folder / "receipt.json", 4096))
    verified = verify(_bytes(folder / key, MAX_BYTES), saved["sha256"], pieces=pieces)
    require(verified == saved, "交付包版本与工程不一致")
    return {**verified, "filename": key}


def _publish(root, folder, key, pieces):
    """Make a locally rechecked archive visible only when both files are complete."""
    raw = _zip(pieces)
    result = verify(raw, digest(raw), pieces=pieces)
    temp = root / (".pcb-review-" + uuid.uuid4().hex + ".partial")
    temp.mkdir()
    with (temp / key).open("xb") as f:
        f.write(raw)
    write(temp / "receipt.json", result)
    require(_stored(temp, key, pieces)["sha256"] == result["sha256"], "打包未完成")
    require(not folder.exists() and folder.resolve() == folder, "资料包目录已占用")
    temp.rename(folder)


def _check_paths(source, spec):
    """An unmeasurable saved route cannot be resolved by repeating packaging."""
    obs = read(source / "core/observe.json")
    pairs = pcb_usb.observed(spec, obs)
    if any(p.get("sections") for p in pairs.values()):
        docs, board = documents(
            _bytes(source / "core" / pcb_guide.BOARD).decode("utf-8-sig")
        )
        usb_routes.observed(pairs, docs, board, obs)


def package(source, root, version, review, *, create=False, explorer=None):
    """A damaged bundle never hides an intact board or its local preflight."""
    try:
        folder = location(root)
        study = read(source / "study.json")
        decision = read(source / "decision.json")
        spec = decision["spec"]
        require(study["version"] == version, "工程版本已变化")
        blockers = checks(study["summary"], review, spec)
        if blockers:
            return {"status": "blocked", "issues": blockers, "order_ready": False}
        if not create and not folder.exists():
            # Re-evaluate from original evidence on reopening the workbench.
            # Do not write anything or trust an earlier failure message.
            _check_paths(source, spec)
            return None
        receipt = read(root / "receipt.json")
        require(
            receipt["version"] == version
            and receipt.pop("digest") == fingerprint(receipt),
            "预审版本不符",
        )
        receipt["printable"] = [
            "gerber.zip",
            "bom.csv",
            "pnp.csv",
            system_handoff.FILE,
            "评审说明.txt",
        ]
        # Regenerate the exact bytes of earlier receipts on read. Explicit
        # rebuilds publish any changed format in a new directory.
        edition = (
            (FORMAT if spec.get("silk_version") else WIRE_LABELS)
            if create
            else json.loads(_bytes(folder / "receipt.json", 4096)).get(
                "format", DIMENSIONS
            )
        )
        require(edition in WITH_BOARD, "未知 PCB 资料包版本")
        require(
            ("silk_version" in spec) == (edition in WITH_SILK),
            "PCB 资料包版本与丝印复核版本不符",
        )
        desk_parts = {} if explorer is not None and not create else None
        pieces = contents(
            source,
            root,
            version,
            study["summary"],
            review,
            receipt,
            edition=edition,
            desk_parts=desk_parts,
        )
        if edition == ATLAS:
            # The first sixth-edition preview shipped without the magnifier.
            # Select a renderer by the receipt, then verify the complete bundle
            # against the chosen local reconstruction as for every other edition.
            saved = json.loads(_bytes(folder / "receipt.json", 4096))
            _, previous, _, _ = verified_design(folder / name(version), saved["sha256"])
            if digest(pieces[pcb_atlas.FILE]) != previous["files"][pcb_atlas.FILE]:
                pieces = contents(
                    source,
                    root,
                    version,
                    study["summary"],
                    review,
                    receipt,
                    edition=edition,
                    magnify=False,
                )
        if "pcb_revision" in decision:
            from . import pcb_changes, pcb_request, pcb_revision

            pcb_request.bind(decision, board_study.compose(spec))
            data = _zip(pieces)
            checked = _verified(data, digest(data), pieces=pieces)
            try:
                pcb_revision.locked(
                    decision["pcb_revision"], pcb_changes.from_verified(*checked)
                )
            except ValueError as exc:
                return {"status": "blocked", "issues": [str(exc)], "order_ready": False}
        key = name(version)
        result = None
        if create and folder.exists():
            try:
                result = _stored(folder, key, pieces)
            except (ValueError, OSError, TypeError, KeyError, RecursionError):
                folder = location(root, fresh=True)
        if create and result is None:
            _publish(root, folder, key, pieces)
        if result is None:
            result = _stored(folder, key, pieces)
        if explorer is not None and not create and edition in WITH_ATLAS:
            # Only the page freshly generated by ALECE may enter the desk.
            # The archive must also match the full local reconstruction.
            from . import acceptance_review, pcb_actions

            manifest = json.loads(pieces[INDEX])
            explorer.update(
                version=version,
                sha256=result["sha256"],
                page=pieces[pcb_atlas.FILE],
                silk=manifest.get("silk"),
                checks=acceptance_review.desk_checks(decision, manifest),
                actions=pcb_actions.desk_actions(decision, manifest, desk_parts),
                panel=manifest.get("panel"),
                ports=manifest.get("ports", {}),
                size=manifest["board"]["board_mm"],
            )
        if edition in WITH_PROCESS:
            # Keep the on-disk receipt compact. Only report a fresh reconstruction
            # once every byte has been checked against the native project.
            manifest = json.loads(pieces[INDEX])
            result["smt_process"] = manifest["smt_process"]
            if edition in WITH_HOLES:
                result["hole_process"] = jlc_holes.summary(manifest["hole_process"])
        return result
    except usb_routes.OpenEnds as exc:
        reason = (
            "有数据焊盘未接入走线路径" if exc.missing else "走线中心线存在未闭合的端点"
        )
        return {
            "status": "blocked",
            "issues": [
                (
                    f"USB 数据路径无法核实，{reason}。已保留原生工程和预审资料。"
                    "需要检查布线，重复打包无法解决。"
                )
            ],
            "order_ready": False,
        }
    except (
        ValueError,
        OSError,
        TypeError,
        RuntimeError,
        KeyError,
        AttributeError,
        IndexError,
        ArithmeticError,
        zipfile.BadZipFile,
        ZlibError,
    ):
        return {"status": "incomplete" if create else "changed", "order_ready": False}
