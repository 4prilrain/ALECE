"""Start a new PCB in a verified copy of the original LCEDA schematic.

Only closed, ALECE-generated projects qualify. Keep the original file tree,
schematic pages, board IDs, physical layers and rules. Never edit a source file.
For a new outline, keep the original PCB instances and route in a new directory.
For thickness alone, preserve every byte except the core thickness number.
"""

import json
import re
from io import BytesIO
from zipfile import ZipFile

from . import (
    jlc_process,
    jlc_specs,
    pcb_delivery,
    pcb_guide,
    pcb_reopen,
    pcb_route_origin,
    pcb_stencil,
)
from .circuit import require
from .eda import project_index
from .eda.fab_io import MIL
from .eda.native_pcb import documents, rows
from .pcb_review import parse
from .workflow import fingerprint, read

ORIGINAL = "revision-origin.zip"
SEED = "revision-board.epcb2"
SETTINGS = {
    "DOCHEAD",
    "META",
    "CANVAS",
    "LAYER",
    "LAYER_PHYS",
    "RULE",
    "RULE_TEMPLATE",
    "PRIMITIVE",
    "ACTIVE_LAYER",
    "SILK_OPTS",
    "D3_ATTRIBUTE",
    "PREFERENCE",
    "PANELIZE",
}
BINDINGS = {"COMPONENT", "ATTR", "PAD_NET", "NET"}
GENERATED = BINDINGS | {
    "PAD",
    "LINE",
    "VIA",
    "POLY",
    "REGION",
    "STRING",
    "POUR",
    "POURED",
}


def _records(native, pcb):
    active = False
    seen = False
    for line in native.decode("utf-8-sig").splitlines():
        header, sep, value = line.removesuffix("|").partition("||")
        require(sep and header, "原板含有未知记录")
        meta = parse(header)
        kind = meta["type"]
        if kind == "DOCHEAD":
            doc = parse(value)
            active = doc["docType"] == "PCB"
            if active:
                require(not seen and doc["uuid"] == pcb, "原板文档身份不唯一或不符")
                seen = True
        if active:
            require(
                kind in SETTINGS or kind in GENERATED,
                "原板含有不支持自动改版的附加图元",
            )
            yield kind, meta, header, value
    require(seen, "原板 PCB 文档不存在")


def _rules(native, pcb):
    fields = []
    for kind, row, _, value in _records(native, pcb):
        if kind in ("RULE", "RULE_TEMPLATE"):
            fields.append(fingerprint(kind, row.get("id"), parse(value)))
    return sorted(fields)


def _dielectric(native, pcb, nominal):
    require(nominal in jlc_specs.SYSTEM_THICKNESS_MM, "改板厚度未核实")
    layers = jlc_process.persisted_stack(native.decode("utf-8-sig"), pcb)
    (core,) = [n for n, v in layers.items() if v["type"] == "SUBSTRATE"]
    skins = sum(v["thickness_mil"] for n, v in layers.items() if n != core)
    # LCEDA's default core can differ by a few thousandths of a mil from a
    # back-calculation using rounded skin records. Preserve the host's value
    # when the requested nominal already matches the same CAD stack.
    previous = layers[core]["thickness_mil"]
    thickness = (
        previous
        if abs((previous + skins) * MIL - nominal) < 0.001
        else round(nominal / MIL - skins, 3)
    )
    require(thickness > 0, "改板介质厚度不足")
    expected = {**layers, core: {**layers[core], "thickness_mil": thickness}}
    return core, thickness, expected


def restack(native, pcb, nominal):
    """Substitute a single, uniquely identified value in the PCB document."""
    core, thickness, expected = _dielectric(native, pcb, nominal)
    ((header, value),) = [
        (header, value)
        for kind, row, header, value in _records(native, pcb)
        if kind == "LAYER_PHYS" and parse(row["id"]) == ["LAYER_PHYS", core]
    ]
    original = parse(value)
    revised, n = re.subn(
        r'("thickness"\s*:\s*)[0-9]+(?:\.[0-9]+)?(?=\s*[,}])',
        lambda match: match[1] + str(thickness),
        value,
    )
    key = (header + "||" + value).encode()
    require(
        n == 1
        and original["thickness"] != thickness
        and parse(revised) == {**original, "thickness": thickness}
        and native.count(key) == 1,
        "原板介质记录不唯一或板厚没有变化",
    )
    result = native.replace(key, (header + "||" + revised).encode(), 1)
    require(
        jlc_process.persisted_stack(result.decode("utf-8-sig"), pcb) == expected,
        "复制后原生板层或板厚不符",
    )
    return result


def seed(native, pcb, nominal, *, bindings=False):
    """Reconstruct old blank revisions or retain the linked instances of a new one."""
    core, thickness, expected = _dielectric(native, pcb, nominal)
    lines, seen = [], set()
    for kind, row, header, value in _records(native, pcb):
        if kind not in SETTINGS and not (bindings and kind in BINDINGS):
            continue
        key = kind, row.get("id")
        require(key not in seen and value, "原板配置记录重复或不完整")
        seen.add(key)
        if kind == "LAYER_PHYS" and parse(row["id"]) == ["LAYER_PHYS", core]:
            original = parse(value)
            if original["thickness"] != thickness:
                value = json.dumps(
                    {**original, "thickness": thickness},
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                )
        lines.append(header + "||" + value)
    result = "|\n".join(lines)
    require(
        {"DOCHEAD", "META", "CANVAS"} <= {k for k, _ in seen}
        and jlc_process.persisted_stack(result, pcb) == expected,
        "改板初始化的叠层、板号或配置不完整",
    )
    return result.encode("utf8")


def component_ids(native):
    _, board = documents(native.decode("utf-8-sig"))
    components = dict(rows(board, "COMPONENT"))
    refs = {}
    for _, attr in rows(board, "ATTR"):
        uid = attr["parentId"]
        require(uid in components, "原板属性没有对应的器件")
        if attr["key"] == "Designator":
            ref = attr["value"]
            require(ref and ref not in refs, "原板位号重复或为空")
            refs[ref] = uid
    require(
        refs
        and len(refs) == len(components)
        and set(refs.values()) == components.keys(),
        "原板位号和器件身份没有一一对应",
    )
    return refs


def attached_geometry(native):
    """Enumerate exactly the pads and vias owned by embedded footprints."""
    docs, board = documents(native.decode("utf-8-sig"), symbols=True)
    owners = dict(rows(board, "COMPONENT"))
    footprints = {}
    for _, attr in rows(board, "ATTR"):
        if attr["key"] == "Footprint":
            owner = attr["parentId"]
            require(owner in owners and owner not in footprints, "器件封装关联不唯一")
            footprints[owner] = docs["FOOTPRINT", attr["value"]]
    require(owners and owners.keys() == footprints.keys(), "板上器件缺少封装")
    result = {"pads": [], "vias": []}
    for owner, footprint in footprints.items():
        for kind, key in (("PAD", "pads"), ("VIA", "vias")):
            result[key].extend(owner + uid for uid, _ in rows(footprint, kind))
    ids = result["pads"] + result["vias"]
    require(result["pads"] and len(ids) == len(set(ids)), "封装焊盘或过孔身份重复")
    return {k: sorted(values) for k, values in result.items()}


def instances(native, pcb):
    """Bind each editable instance, its schematic association and every pad-net row."""
    refs = component_ids(native)
    data = {kind: {} for kind in BINDINGS}
    for kind, row, _, value in _records(native, pcb):
        if kind not in BINDINGS:
            continue
        uid = row["id"]
        require(uid not in data[kind] and value, "原板器件或网络记录重复或缺失")
        fields = parse(value)
        # Only placement and the positions of lettering follow the new outline.
        if kind in ("COMPONENT", "ATTR"):
            for key in ("x", "y", "angle"):
                fields.pop(key)
        data[kind][uid] = fields
    require(
        all(data.values())
        and {parse(key)[1] for key in data["PAD_NET"]} == set(refs.values()),
        "原板器件和焊盘网络关联不完整",
    )
    return fingerprint(data)


def reframe(native, pcb, nominal):
    """Keep local symbols, devices and footprints, never the old outline or copper."""
    base = seed(native, pcb, nominal, bindings=True)
    header, sep, _ = base.partition(b"\n")
    start = native.find(header)
    require(
        sep and start > 0 and native.count(header) == 1,
        "原板没有唯一的 PCB 文档或内嵌器件库",
    )
    result = native[:start] + base
    old, _ = documents(native.decode("utf-8-sig"), symbols=True)
    new, _ = documents(result.decode("utf-8-sig"), symbols=True)
    require(
        old.keys() == new.keys()
        and all(
            k == ("PCB", pcb)
            or (k[0] in ("SYMBOL", "DEVICE", "FOOTPRINT") and old[k] == new[k])
            for k in old
        )
        and instances(native, pcb) == instances(result, pcb),
        "改板副本中的库、器件或接线与原版不符",
    )
    return result


def retained(step):
    return "instances" in step.get("native", {})


def sheets(manifest):
    return fingerprint(
        {
            k: v
            for k, v in manifest["files"].items()
            if k.startswith(("project/sch/", "project/panel/"))
        }
    )


def plan(path, archive, old, request):
    receipt, manifest, _, _ = old
    raw = pcb_delivery._bytes(archive, pcb_delivery.MAX_BYTES)
    require(pcb_delivery.digest(raw) == receipt["sha256"], "原版在预览期间发生改变")
    drawn = read(path / "core/compose.json")
    with ZipFile(BytesIO(raw)) as src:
        ids, pages = pcb_reopen._identity(manifest, src.read)
        require(
            all(drawn["identity"][k] == v for k, v in ids.items())
            and drawn["sheetIds"] == pages,
            "原工程图页身份发生改变",
        )
        keep = manifest["board"]["board_mm"] == [
            request["width_mm"],
            request["height_mm"],
        ]
        prepare = restack if keep else reframe
        base = prepare(src.read(pcb_guide.BOARD), ids["pcb"], request["nominal_mm"])
    return {
        "project": drawn["identity"]["project"],
        "sheets": sheets(manifest),
        "seed": pcb_delivery.digest(base),
        **(
            {"routing": fingerprint(pcb_route_origin.capture(path, receipt))}
            if keep
            else {"instances": instances(base, ids["pcb"])}
        ),
    }


def _reconstruct(raw, step, nominal):
    pcb_delivery.verify(raw, step["sha256"])
    with ZipFile(BytesIO(raw)) as src:
        manifest = json.loads(src.read(pcb_delivery.INDEX))
        require(
            manifest["version"] == step["version"]
            and manifest["format"] in pcb_delivery.WITH_ROUTES
            and sheets(manifest) == step["native"]["sheets"],
            "原工程回执、图页或版本不一致",
        )
        ids, pages = pcb_reopen._identity(manifest, src.read)
        files = {k: src.read(k) for k in manifest["files"] if k.startswith("project/")}
        original = files[pcb_guide.BOARD]
        keep = pcb_route_origin.inherited(step)
        reuse = retained(step)
        require(not (keep and reuse), "板厚改版和重新布局的记录冲突")
        prepare = restack if keep else reframe if reuse else seed
        initial = prepare(original, ids["pcb"], nominal)
        if reuse:
            require(
                instances(initial, ids["pcb"]) == step["native"]["instances"],
                "原版器件和焊盘关联与预览不符",
            )
        require(
            pcb_delivery.digest(initial) == step["native"]["seed"],
            "原板初始化或板厚与预览不符",
        )
        files[pcb_guide.BOARD] = initial
    return (
        manifest,
        files,
        {
            "source": step["native"]["project"],
            "ids": ids,
            "pages": pages,
            **({"keepRouting": True} if keep else {}),
            **(
                {
                    "components": component_ids(initial),
                    "attached": attached_geometry(initial),
                }
                if reuse
                else {}
            ),
        },
    )


def _new(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    require(path.resolve() == path, "改板副本路径变化")
    with path.open("xb") as out:
        out.write(data)


def initialize(root, index, step, nominal):
    from . import pcb_revision

    parent = root.parent.parent / step["source"]
    require(parent.resolve() == parent and parent != root.parent, "改板来源路径无效")
    _, _, archive, _ = pcb_revision.source(parent, step["version"])
    raw = pcb_delivery._bytes(archive, pcb_delivery.MAX_BYTES)
    manifest, files, request = _reconstruct(raw, step, nominal)
    require(
        not any(index.parent.iterdir())
        and read(parent / "core/compose.json")["identity"]["project"]
        == request["source"],
        "改板目标已占用或原工程身份改变",
    )
    _new(root / ORIGINAL, raw)
    _new(root / SEED, files[pcb_guide.BOARD])
    if pcb_route_origin.inherited(step):
        pcb_route_origin.store(root, parent, step)
    for key, data in files.items():
        require(pcb_delivery.NATIVE.fullmatch(key), "原生改板文件路径异常")
        _new(index if key == manifest["entry"] else root / key, data)
    return request


def verify_stencils(original, actual):
    require(
        pcb_stencil.definitions(*documents(original.decode("utf-8-sig")))
        == pcb_stencil.definitions(*documents(actual.decode("utf-8-sig"))),
        "仅修改尺寸时，封装自定义锡膏开口发生了变化",
    )


def verify(root, step, nominal, drawing):
    raw = pcb_delivery._bytes(root / ORIGINAL, pcb_delivery.MAX_BYTES)
    manifest, files, request = _reconstruct(raw, step, nominal)
    identity = drawing["identity"]
    pcb = identity["pcb"]
    require(
        drawing["reusedSheets"] is True
        and identity["project"] != request["source"]
        and drawing["sheetIds"] == request["pages"]
        and all(identity[k] == v for k, v in request["ids"].items())
        and not (root / "blank").exists()
        and not (root / "blank-retry").exists(),
        "改板未采用独立工程或原生图页身份已变化",
    )
    for key, data in files.items():
        if key not in (manifest["entry"], pcb_guide.BOARD):
            require(data == pcb_delivery._bytes(root / key), "原理图或拼板发生变化")
    (index,) = (root / "project").glob("*.eprj3")
    ids = project_index.verify(
        pcb_delivery._bytes(index),
        lambda key: pcb_delivery._bytes(root / "project" / key),
        len(request["pages"]),
    )
    base = files[pcb_guide.BOARD]
    actual = pcb_delivery._bytes(root / pcb_guide.BOARD)
    keep = pcb_route_origin.inherited(step)
    reuse = retained(step)
    require(
        (drawing.get("keptRouting") is True) == keep and (not keep or base == actual),
        "仅改板厚时原生 PCB 出现介质厚度以外的变化",
    )
    require(
        (drawing.get("reusedComponents") is True) == reuse
        and (
            not reuse
            or (
                instances(actual, pcb) == step["native"]["instances"]
                and component_ids(actual) == request["components"]
                and attached_geometry(actual)
                == drawing.get("reusedGeometry")
                == request["attached"]
            )
        ),
        "改板后器件身份、原理图关联或焊盘网络发生改变",
    )
    if not keep:
        with ZipFile(BytesIO(raw)) as src:
            verify_stencils(src.read(pcb_guide.BOARD), actual)
    require(
        ids == request["ids"]
        and base == pcb_delivery._bytes(root / SEED)
        and jlc_process.persisted_stack(base.decode("utf-8-sig"), pcb)
        == jlc_process.layer_table(drawing["layout"]["stack"])
        and _rules(base, pcb) == _rules(actual, pcb),
        "原工程索引、改板叠层或布线规则发生意外变化",
    )
    return {
        "sheets": len(request["pages"]),
        "source_sha256": step["sha256"],
        "unchanged": True,
        **({"only_dielectric_changed": True} if keep else {}),
        **({"retained_components": len(request["components"])} if reuse else {}),
    }
