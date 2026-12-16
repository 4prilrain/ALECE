"""One-shot, local manufacture preflight. A successful audit never authorizes an order."""

import json
from hashlib import sha256

from . import io_route, pad_check, pcb_import, placement
from .eda.client import LCEDA, write
from .eda.fab_io import inspect_gerber, inspect_tables
from .sheet import require
from .workflow import fingerprint, read

SCHEMA = "alece.fab-review/1"
OUTPUTS = {"gerber.zip": 4_000_000, "bom.csv": 1_000_000, "pnp.csv": 1_000_000}
NOTE = "先读我-仅供核对.txt"
SCOPE = "嘉立创 EDA · 双层 · 全量物料和坐标 · 仅本地复核"


def proposal(route, source, decision, report):
    receipt = read(route / "core/receipt.json")
    require(
        report["routed"]
        and report["ratlines"]
        == report["erc_count"]
        == report["drc_count"]
        == report["vias"]
        == 0
        and receipt["approval"] == decision["approval"],
        "请先排除布线、飞线或规则检查问题。",
    )
    return {
        "kind": "fab",
        "description": decision["description"],
        "source": source,
        "approval": fingerprint(SCHEMA, SCOPE, source, decision, receipt, report),
    }


def snapshot(path, source, decision, base, plan):
    # Keep the route root flat: Windows has a tight path budget for the underlying
    # board review. The route, layout, schematic and chosen conditions stay replayable.
    io_route.snapshot(path, source / "layout" / decision["source"], base, plan)
    write(path / "route-decision.json", decision)
    receipt = read(source / "core/receipt.json")
    require(
        receipt["files"] == placement.files(source / "core", "route"),
        "布线依据已改变。",
    )
    pcb_import._copy(source / "core", path / "core", receipt["files"])
    write(path / "core/receipt.json", receipt)


def _project(root):
    files = read(root / "core/receipt.json")["files"]
    return {name: sha for name, sha in files.items() if name.startswith("project/")}


def _proof(folder, index):
    events = [
        json.loads(line)
        for line in (folder / "events.jsonl").read_text(encoding="utf8").splitlines()
    ]
    require(
        [e["event"] for e in events] == ["open", "invoke", "closed"]
        and len({e["session"] for e in events}) == 1
        and events[0]["session"]
        and events[0]["stage"] == events[2]["stage"] == "assembly"
        and events[0]["project"] == index.name
        and events[1]["operation"] == "assembly",
        "制造导出会话未正常结束，请检查工程，勿重复提交。",
    )
    return {
        "session": events[0]["session"],
        "project": index.name,
        "operation": "assembly",
        "closed": True,
    }


def _load(folder, name, limit):
    file = folder / name
    require(
        file.resolve() == file and file.is_file() and 0 < file.stat().st_size <= limit,
        "制造文件缺失、过大或路径有变。",
    )
    return file.read_bytes()


def _note(report):
    board = report["board"]
    modes = report["assembly"]["mounting"]
    return "\r\n".join(
        [
            "ALECE · 仅供核对，不是下单授权",
            report["source"],
            f"{board['width_mm']} × {board['height_mm']} mm · 器件通孔 {board['drilled']} · 非金属安装孔 {board['mounts']}",
            "gerber.zip 是嘉立创原始制板导出。bom.csv 和 pnp.csv 为原始全量表，含插件，不是纯贴片清单。",
            "顶面贴片：" + "、".join(modes["surface"]),
            "插件（需另行装配）：" + "、".join(modes["through"]),
            *(
                f"{d['ref']}：1 脚为正极，2 脚为负极；装配前对照实物标记。"
                for d in report["assembly"]["diodes"]
            ),
            "尚不能下单：",
            *("· " + line for line in report["pending"]),
            "SHA-256（回到 ALECE 重新打开本版以复核）：",
            *(f"{v}  {k}" for k, v in report["sha256"].items()),
            "",
        ]
    ).encode("utf-8-sig")


def audit(path, base, report, record):
    folder = path / "export"
    dest = path / "files"
    index = pad_check.document(folder / "project", ".eprj3")
    original = _project(path)
    require(
        {
            p.relative_to(folder).as_posix()
            for p in (folder / "project").rglob("*")
            if not p.is_dir()
        }
        == original.keys()
        and all(
            (folder / k).resolve() == folder / k
            and sha256((folder / k).read_bytes()).hexdigest() == v
            for k, v in original.items()
        ),
        "导出副本与已核对的布线工程不一致。",
    )
    session = read(folder / "session.json")
    require(
        session
        == {
            "session": session["session"],
            "project": index.name,
            "operation": "assembly",
            "closed": True,
        }
        and session["session"]
        and session["session"] not in read(path / "core/sessions.json")["sessions"],
        "制造导出不是独立会话。",
    )
    obs = read(path / "core/observe.json")
    export = read(folder / "assembly.json")
    raw = {name: _load(dest, name, limit) for name, limit in OUTPUTS.items()}
    require(
        all(
            export["identity"][key] == obs["identity"][key]
            for key in ("board", "sch", "page", "pcb")
        )
        and export["files"] == {name: len(data) for name, data in raw.items()},
        "制造文件与导出记录、工程或版本不匹配。",
    )
    board = inspect_gerber(raw["gerber.zip"], report, obs)
    tables = inspect_tables(
        raw["bom.csv"], raw["pnp.csv"], read(base / "origin/design.json"), report, obs
    )
    require(
        board["pads"] == report["pads"]
        and sum(board["tracks"]) == report["traces"]
        and tables["parts"] == report["parts"],
        "制造资料与工程总数不符。",
    )
    return {
        "schema": SCHEMA,
        "source": record["source"],
        "approval": record["approval"],
        "scope": SCOPE,
        "board": board,
        "assembly": tables,
        "sha256": {name: sha256(data).hexdigest() for name, data in raw.items()},
        "proof": fingerprint(export, session, original),
        "files_verified": True,
        "factory_reviewed": False,
        "production_ready": False,
        "pending": [
            *report["missing"],
            "用实物尺寸和安装图确认板框、孔位、排针方向与插拔空间。",
            "确认板厂、板厚和装配方式，核对元件方向与插件焊接安排。",
            "尚未提交板厂审核。请人工核对制板预览、工艺和物料替代后再决定是否打样。",
        ],
    }


def create(path, base, report, record, update):
    folder = path / "export"
    dest = path / "files"
    pcb_import._copy(path / "core", folder, _project(path))
    dest.mkdir(exist_ok=False)
    index = pad_check.document(folder / "project", ".eprj3")
    client = LCEDA(folder, index)
    update(
        {
            "state": "building",
            "stage": "design",
            "message": "正在独立副本导出制板包、物料和坐标，不上传或下单。",
        }
    )
    with client.session("assembly"):
        client.invoke(
            "assembly",
            {
                "name": index.stem,
                "documents": read(path / "core/observe.json")["identity"],
                "dest": dest.as_posix(),
                "gerber": True,
            },
        )
    write(folder / "session.json", _proof(folder, index))
    update(
        {
            "state": "building",
            "stage": "audit",
            "message": "正在从导出文件核对铜层、钻孔、物料、贴装位置和极性。",
        }
    )
    result = audit(path, base, report, record)
    with (dest / NOTE).open("xb") as f:
        f.write(_note(result))
    write(path / "preflight.json", result)


def restore(path, base, report, record):
    dest = path / "files"
    require(
        {p.name for p in dest.iterdir()} == set(OUTPUTS) | {NOTE},
        "制造目录内的文件已变化。",
    )
    result = audit(path, base, report, record)
    require(
        result == read(path / "preflight.json")
        and _load(dest, NOTE, 100_000) == _note(result),
        "制造文件或记录变化，请勿沿用。",
    )
    return result
