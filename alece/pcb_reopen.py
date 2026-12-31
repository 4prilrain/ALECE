"""Re-open a verified delivery on a new machine, without the author's workspace."""

import json
import math
from datetime import datetime
from io import BytesIO
from pathlib import PurePosixPath
from zipfile import ZipFile

from . import (
    board_study,
    drill_review,
    jlc_holes,
    jlc_process,
    jlc_smt,
    layout_rules,
    pcb_assembly,
    pcb_compare,
    pcb_delivery,
    pcb_guide,
    pcb_part_review,
    pcb_plane,
    pcb_projection,
    pcb_readback,
    pcb_repairs,
    pcb_silk,
    usb_routes,
)
from .circuit import require
from .eda import project_index
from .eda.client import LCEDA, write
from .eda.fab_io import MIL
from .eda.native_pcb import documents, rows
from .workflow import single_writer


def _plan(manifest, read, docs, board):
    """Derive pad bindings from native records, including repeated land numbers."""
    components, _, _ = pcb_compare.components(manifest, read, docs, board)
    libraries = set()
    parts = []
    for ref, part in components.items():
        ((_, device),) = rows(docs["DEVICE", part["device"]], "META")
        ((_, package),) = rows(docs["FOOTPRINT", part["footprint"]], "META")
        source, _, library = package["source"].partition("|")
        libraries.add(library)
        props = device["attributes"]
        require(
            props["Footprint"] == part["footprint"] and source and library,
            ref + " 的封装来源未核实",
        )
        x, y, a = part["at"]
        parts.append(
            {
                **part,
                "pcb_mm": [x * MIL, y * MIL, a],
                "package_id": part["footprint"],
                "footprint": source,
                "package": props["Supplier Footprint"],
                "confirmedNC": [
                    n for n, (_, _, marked) in part["sheet_pins"].items() if marked
                ],
                **({"nominal": props["Value"]} if props.get("Value") else {}),
            }
        )
    require(len(libraries) == 1, "该版本的封装库不唯一")
    return {"system": True, "parts": parts, "library": libraries.pop()}


def _open_pins(manifest, sheets, obs, design):
    """Require the same individually reviewed ERC pin numbers, not just a count."""
    expected = {}
    for part in design["parts"]:
        uid = part["unique_id"]
        for side in ("schematic", "pcb"):
            item = obs[side]["components"][uid]
            props = item["props"]
            require(
                props["Unique ID"] == uid
                and props["Designator"] == part["ref"]
                and props["Device"] == part["device"]
                and props["Footprint"] == part["package_id"]
                and (
                    side == "pcb"
                    or (
                        props["Symbol"] == part["symbol_id"]
                        and all(
                            item["pinInfoMap"][n]["name"] == label
                            for n, (_, label, _) in part["sheet_pins"].items()
                        )
                    )
                ),
                "重开网表的原生器件标识、符号、封装或脚名不一致",
            )
        for n, (primitive, _, marked) in part["sheet_pins"].items():
            if part["pins"][n] is None and not marked:
                expected[part["ref"] + "." + n] = (part["sheet"], primitive)
    actual = []
    for group in obs["erc"]:
        require(
            group["type"] == "warn"
            and group["rule"] == "CHECKFLOATPIN"
            and group["primitives"],
            "独立重开出现其他 ERC 项",
        )
        for pin in group["primitives"]:
            terminal = pin["designator"] + "." + str(pin["name"])
            require(
                pin["sheet"] in sheets
                and expected.get(terminal) == (pin["sheet"], pin["primitiveId"]),
                "ERC 告警的图页或实际引脚标识与原生符号不符",
            )
            actual.append(terminal)
    require(
        len(set(actual)) == len(actual) == manifest["erc"]["floating"]
        and set(actual) == expected.keys(),
        "独立重开的 ERC 浮脚与逐脚复核清单不符",
    )
    return sorted(actual)


def _tracks(manifest, board, obs):
    """Compare per-segment net, layer, width and both endpoints."""
    ignored = manifest.get("inside_pads", {})
    native = {
        key: row
        for key, row in rows(board, "LINE")
        if row["layerId"] in (1, 2) and key not in ignored
    }
    actual = obs["copper"]["lines"]
    require(
        len(native) == len(actual) == obs["traces"] == manifest["board"]["traces"] > 0,
        "重开走线数量变化",
    )
    for trace in actual:
        saved = native.pop(trace["primitiveId"], None)
        require(
            saved
            and trace["net"] == saved["netName"]
            and trace["layer"] == saved["layerId"]
            and trace["lineWidth"] == saved["width"]
            and all(
                math.isclose(trace[k], saved[k], rel_tol=0, abs_tol=1e-7)
                for k in ("startX", "startY", "endX", "endY")
            ),
            "重开走线的身份、网络、铜层、位置或宽度与原生板不符",
        )
    require(not native, "原生板有未回读的走线")


def _identity(manifest, read):
    index = read(manifest["entry"])
    ids = project_index.verify(
        index, lambda name: read("project/" + name), manifest["board"]["pages"]
    )
    profile = json.loads(index.decode("utf-8-sig"))["profile"]
    sheets = sorted(profile["sheets"], key=lambda k: profile["sheets"][k]["zIndex"])
    return ids, sheets


def verify(manifest, read, project, obs):
    """Use a real LCEDA readback. No drawing, routing, new model or original record."""
    ids, sheets = _identity(manifest, read)
    current = obs["identity"]
    require(
        current["project"]
        and all(current[k] == v for k, v in ids.items())
        and all(
            obs[k]["projectId"] == current["project"] for k in ("schematic", "pcb")
        ),
        "重开后的工程或图纸身份不一致",
    )
    drc, rat = obs["drc"], obs["rat"]
    require(
        drc["state"] == "passed"
        and drc["failedItems"] == drc["totalCount"] == 0
        and drc["violations"] == []
        and rat["total"] == 0
        and rat["items"] == []
        and rat["hasMore"] is False,
        "独立重开的 DRC 未通过或存在飞线",
    )
    docs, board = documents(read(pcb_guide.BOARD).decode("utf-8-sig"), symbols=True)
    design = _plan(manifest, read, docs, board)
    opened = _open_pins(manifest, sheets, obs, design)
    board_study.check_nets(design, obs)
    pcb_readback.verify(docs, board, obs)
    b = manifest["board"]
    if "silk" in manifest:
        keys = (manifest["panel"] or {}).get("reserved", {})
        items = pcb_silk.native(docs, board, b["board_mm"], keys)
        pcb_silk.measured(board, items, obs)
        require(
            all(manifest["silk"][k] == v for k, v in pcb_silk.summary(items).items()),
            "重开的位号或维护键标记与交付资料不符",
        )
    layout_rules.check_rectangle(obs["outline"], b["board_mm"])
    require(
        b["pads"]
        == sum(len(p["pads"]) for p in obs["placed"])
        == obs["pad_count"] - len(obs["mounts"])
        and len(obs["copper"]["vias"]) == b["vias"],
        "重开后焊盘、安装孔或过孔数量不符",
    )
    _tracks(manifest, board, obs)
    construction = pcb_plane.observed(board, b["board_mm"], obs)
    if "construction" in manifest:
        require(
            construction == manifest["construction"], "重开后的安装孔或地铜与原版不一致"
        )
    if "usb_routes" in manifest:
        usb_routes.verify(
            usb_routes.observed(manifest["usb_pairs"], docs, board, obs),
            manifest["usb_routes"],
        )
    holes = drill_review.reconstruct(project, design, obs)
    thickness = manifest["process"]["nominal_mm"]
    jlc_process.pcb_process(b["board_mm"], obs, nominal=thickness)
    require(
        jlc_process.layer_table(obs["stack"])
        == jlc_process.persisted_stack(
            read(pcb_guide.BOARD).decode("utf-8-sig"), current["pcb"]
        ),
        "独立重开的叠层与原生板不符",
    )
    return {
        "status": "review",
        "order_ready": False,
        "physical_verified": False,
        "stock_verified": False,
        "version": manifest["version"],
        "format": manifest["format"],
        "entry": manifest["entry"],
        "board_mm": b["board_mm"],
        "nominal_mm": thickness,
        "pages": len(sheets),
        **(
            {
                "assembly_plan": pcb_assembly.reopened(
                    manifest["assembly_plan"],
                    obs,
                    parts={p["ref"]: p for p in design["parts"]},
                    size=b["board_mm"]
                    if manifest["format"] in pcb_delivery.WITH_MATCHING
                    else None,
                )
            }
            if "assembly_plan" in manifest
            else {}
        ),
        **(
            {"smt_process": jlc_smt.reopened(manifest, obs)}
            if "smt_process" in manifest
            else {}
        ),
        **(
            {"hole_process": jlc_holes.summary(jlc_holes.reopened(manifest, obs))}
            if "hole_process" in manifest
            else {}
        ),
        **({"silk": manifest["silk"]} if "silk" in manifest else {}),
        **(
            {"wire_labels": manifest["wire_labels"]}
            if "wire_labels" in manifest
            else {}
        ),
        **(
            {"sheet_index": manifest["sheet_index"]}
            if "sheet_index" in manifest
            else {}
        ),
        "parts": len(design["parts"]),
        "terminals": sum(len(p["pins"]) for p in design["parts"]),
        "pads": b["pads"],
        "vias": b["vias"],
        "traces": obs["traces"],
        "erc_floating": opened,
        "drc": drc["failedItems"],
        "ratlines": rat["total"],
        "archived_cam_warnings": manifest["warnings"],
        **(
            {"usb_projection": pcb_projection.reopened(manifest, obs, holes)}
            if "usb_projection" in manifest
            else {}
        ),
        **(
            {"reviewed_parts": pcb_part_review.reopened(manifest["part_review"], obs)}
            if "part_review" in manifest
            else {}
        ),
        **(
            {"revised_pins": pcb_repairs.reopened(manifest["repairs"], obs)}
            if "repairs" in manifest
            else {}
        ),
        "construction": construction,
        **(
            {"archived_face_view": manifest["face_view"]}
            if "face_view" in manifest
            else {}
        ),
        **({"artwork": manifest["artwork"]} if "artwork" in manifest else {}),
        **({"usb_routes": manifest["usb_routes"]} if "usb_routes" in manifest else {}),
    }


def _copy(root, manifest, read):
    for key in manifest["files"]:
        if not key.startswith("project/"):
            continue
        require(pcb_delivery.NATIVE.fullmatch(key), "不是原生工程文件")
        dest = root / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        require(dest.resolve() == dest, "重开目录已经变化")
        with dest.open("xb") as f:
            f.write(read(key))


def _unchanged(root, manifest):
    expected = {k: v for k, v in manifest["files"].items() if k.startswith("project/")}
    files = [p for p in (root / "project").rglob("*") if p.is_file()]
    require(
        len(files) == len(expected)
        and all(
            p.resolve() == p
            and expected.get(p.relative_to(root).as_posix())
            == pcb_delivery.digest(pcb_delivery._bytes(p, pcb_delivery.MAX_MEMBER))
            for p in files
        ),
        "原生副本出现文件增减或内容变化",
    )


def _unique(pairs):
    value = dict(pairs)
    require(len(value) == len(pairs), "复验记录中有重复字段")
    return value


def _recorded(root, manifest, read, expected, *, live=None):
    """Re-evaluate the actual on-disk readback, including its closed CLI session."""
    _unchanged(root, manifest)
    events = pcb_delivery._bytes(root / "events.jsonl", 64_000)
    rows = [json.loads(line, object_pairs_hook=_unique) for line in events.splitlines()]
    require(
        len(rows) == 3
        and [r["event"] for r in rows] == ["open", "invoke", "closed"]
        and rows[0]["project"] == PurePosixPath(manifest["entry"]).name
        and rows[0]["stage"] == rows[2]["stage"] == "read"
        and rows[1]["operation"] == "observe"
        and type(rows[0]["session"]) is str
        and rows[0]["session"]
        and all(r["session"] == rows[0]["session"] for r in rows),
        "未能确认单次只读重开、回读与关闭记录",
    )
    times = [datetime.fromisoformat(r["time"]) for r in rows]
    require(
        all(t.tzinfo for t in times) and times == sorted(times),
        "复验会话时间顺序异常",
    )
    raw = pcb_delivery._bytes(root / "observe.json")
    obs = json.loads(raw, object_pairs_hook=_unique)
    if live is not None:
        require(
            pcb_delivery.encode(obs) == pcb_delivery.encode(live),
            "复验记录与实际回读不符",
        )
    report = verify(manifest, read, root / "project", obs)
    report.update(
        sha256=expected,
        evidence={
            "events.jsonl": pcb_delivery.digest(events),
            "observe.json": pcb_delivery.digest(raw),
        },
    )
    return report


def audit_record(raw, verified, root):
    """Compare a previously saved session with an independently verified ZIP. No EDA."""
    receipt, manifest, _, _ = verified
    require(
        root.resolve() == root
        and root.is_dir()
        and not (root / "failed.json").exists(),
        "请选择完整、成功的复验目录",
    )
    require(
        manifest["format"] in pcb_delivery.WITH_USB
        and pcb_delivery.digest(raw) == receipt["sha256"],
        "复验所用资料包不一致或缺少逐脚证据",
    )
    try:
        stored = json.loads(
            pcb_delivery._bytes(root / "reopen.json", 2_000_000),
            object_pairs_hook=_unique,
        )
        with ZipFile(BytesIO(raw)) as z:
            actual = _recorded(root, manifest, z.read, receipt["sha256"])
        # Earlier readbacks predate file digests. Recompute all their fields too.
        if "evidence" not in stored and not (root / "receipt.json").exists():
            del actual["evidence"]
        else:
            saved = json.loads(
                pcb_delivery._bytes(root / "receipt.json", 64_000),
                object_pairs_hook=_unique,
            )
            require(
                pcb_delivery.encode(saved) == pcb_delivery.encode(receipt),
                "复验目录的回执不符",
            )
        require(
            pcb_delivery.encode(stored) == pcb_delivery.encode(actual),
            "保存的复验结论与原生副本或回读记录不符",
        )
        return actual
    except (
        AttributeError,
        KeyError,
        IndexError,
        ArithmeticError,
        RecursionError,
        TypeError,
    ) as exc:
        raise ValueError("复验记录不完整或格式不符") from exc


def audit(archive, expected, root):
    raw = pcb_delivery._bytes(archive.resolve(strict=True), pcb_delivery.MAX_BYTES)
    report = audit_record(raw, pcb_delivery._verified(raw, expected), root.resolve())
    return {
        "status": "verified",
        "reopened": False,
        "order_ready": False,
        "saved_report": report,
    }


def reopen(archive, expected, root):
    """Read only trusted local project files in a fresh, path-verified CLI session."""
    raw = pcb_delivery._bytes(archive.resolve(strict=True), pcb_delivery.MAX_BYTES)
    return reopen_bytes(raw, expected, root)


def reopen_bytes(raw, expected, root):
    """The command line and the confirmed workbench action use the same checks."""
    root = root.resolve()
    require(not root.exists(), "重开需要全新的输出目录，未覆盖已有资料")
    receipt = pcb_delivery.verify(raw, expected)
    with ZipFile(BytesIO(raw)) as z:
        manifest = json.loads(z.read(pcb_delivery.INDEX))
        require(
            manifest["format"] in pcb_delivery.WITH_USB,
            "此历史版本缺少逐脚重开所需的证据，请使用离线核对",
        )
        _, sheets = _identity(manifest, z.read)
        root.mkdir(parents=True, exist_ok=False)
        write(root / "receipt.json", receipt)
        _copy(root, manifest, z.read)
        _unchanged(root, manifest)
        index = root / manifest["entry"]
        with single_writer(wait=180):
            cli = LCEDA(root, index)
            with cli.session("read"):
                obs = cli.invoke(
                    "observe",
                    {
                        "name": index.stem,
                        "studyPages": len(sheets),
                        "module_map": True,
                        "lettering": "silk" in manifest,
                        "checkPour": True,
                        "verifyMarkers": sheets,
                        "preview": root.as_posix(),
                    },
                )
        result = _recorded(root, manifest, z.read, receipt["sha256"], live=obs)
        write(root / "reopen.json", result)
        return result
