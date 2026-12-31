"""Initialize only a fresh LCEDA board, from the installed host's own layer records."""

import json
import re
import time
from copy import deepcopy
from hashlib import sha256

from . import jlc_process, jlc_specs
from .circuit import require
from .eda import memory, project_index
from .eda.client import LCEDA, write
from .workflow import read

FILES = (project_index.PANEL, project_index.SHEET.format(1), project_index.SCHEMATIC)
PCB = project_index.PCB
FOLDERS = ("blank", "blank-retry")


class IncompleteTemplate(RuntimeError):
    """A confirmed closed, empty project never reached the drawing stage."""


def document(header, captured, nominal):
    """Change only the dielectric thickness. Use neither guesses nor a saved fixture."""
    require(nominal in jlc_specs.SYSTEM_THICKNESS_MM, "未核对这种板厚")
    identity = captured["identity"]
    lines = header.strip().rstrip("|").splitlines()
    require(len(lines) == 2, "只允许初始化新建的空白板")
    parsed = []
    for line in lines:
        key, value = line.rstrip("|").split("||", 1)
        parsed.append((json.loads(key)["type"], json.loads(value)))
    require(
        [k for k, _ in parsed] == ["DOCHEAD", "META"]
        and parsed[0][1]["docType"] == "PCB"
        and parsed[0][1]["uuid"] == identity["pcb"]
        and parsed[1][1]["board"] == identity["board"]
        and parsed[1][1]["title"] == "PCB1",
        "空白板与本次工程身份不符",
    )
    stack = captured["stack"]
    original = round(stack["totalThickness"] * 0.0254, 2)
    jlc_process.stack_thickness(captured, original)
    table = jlc_process.layer_table(stack)
    records = deepcopy(captured["records"])
    types = {}
    physical = {}
    tickets = set()
    canvas = []
    for header_row, body in records:
        kind = header_row["type"]
        ticket = header_row["ticket"]
        require(
            type(ticket) is int and ticket > 0 and ticket not in tickets,
            "空白板图层记录重复",
        )
        tickets.add(ticket)
        if kind == "CANVAS":
            canvas.append(body)
            continue
        require(kind in ("LAYER", "LAYER_PHYS"), "空白板包含图层以外的内容")
        label, idx = json.loads(header_row["id"])
        require(label == kind and type(idx) is int, "空白板图层编号异常")
        if kind == "LAYER":
            require(body["layerId"] == idx and idx not in types, "图层身份不符")
            types[idx] = body["layerType"]
        else:
            require(idx not in physical, "物理叠层记录重复")
            physical[idx] = body
    require(
        len(canvas) == 1
        and canvas[0]["unit"] == "mil"
        and set(physical) == set(table)
        and all(
            types[i] == r["type"]
            and physical[i]["material"] == r["material"]
            and physical[i]["thickness"] == r["thickness_mil"]
            and physical[i]["zIndex"] == r["order"]
            for i, r in table.items()
        ),
        "叠层来源与宿主读数不符",
    )
    (core,) = [i for i, r in table.items() if r["type"] == "SUBSTRATE"]
    skins = sum(v["thickness"] for k, v in physical.items() if k != core)
    physical[core]["thickness"] = round(nominal / 0.0254 - skins, 3)
    require(physical[core]["thickness"] > 0, "所需介质厚度不足")

    def encode(obj):
        return json.dumps(
            obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        )

    # The last record in an .epcb2 is not followed by a record separator.
    # A trailing separator can turn that physical layer into a deleted record.
    text = "|\n".join(
        [line.rstrip("|") for line in lines]
        + [encode(h) + "||" + encode(v) for h, v in records]
    )
    expected = deepcopy(table)
    expected[core]["thickness_mil"] = physical[core]["thickness"]
    require(
        jlc_process.persisted_stack(text, identity["pcb"]) == expected,
        "新板叠层生成时发生变化",
    )
    return text


def closed(base, name, sid):
    events = [
        json.loads(s) for s in (base / "events.jsonl").read_text("utf8").splitlines()
    ]
    require(
        sid
        and [
            (r["event"], r.get("stage") or r.get("operation"), r["session"])
            for r in events
        ]
        == [
            ("open", "blank", sid),
            ("invoke", "blank_stack", sid),
            ("closed", "blank", sid),
        ]
        and events[0]["project"] == name,
        "空白板未确认独立关闭，停止初始化",
    )


def snapshot(project, name):
    expected = {name, *FILES, PCB}
    files = {}
    for path in project.rglob("*"):
        require(path.resolve() == path and not path.is_symlink(), "空白板文件路径异常")
        if path.is_dir():
            continue
        key = path.relative_to(project).as_posix()
        require(
            path.is_file()
            and (
                key in expected
                or any(
                    re.fullmatch(re.escape(k) + r"\.\d+\.\d+\.tmp", key)
                    for k in expected
                )
            )
            and path.stat().st_size <= 4_000_000,
            "空白板含有额外文件或大小异常",
        )
        files[key] = path.read_bytes()
    missing = sorted(k for k in expected if not files.get(k))
    require(
        all(
            not files[k] and k.rsplit(".", 3)[0] in missing
            for k in files.keys() - expected
        ),
        "空白板仍含未确认的临时文件",
    )
    return files, missing


def validate(files, name, source, nominal):
    ids = project_index.verify(files[name], files.__getitem__, 1)
    require(
        all(source["identity"][k] == v for k, v in ids.items()),
        "新建工程与空白板身份不符",
    )
    return _empty(files, source, nominal)


def _empty(files, source, nominal):
    page = list(project_index.records(files[project_index.SHEET.format(1)]))
    components = [v for kind, v in page if kind == "COMPONENT"]
    require(
        len(components) == 1
        and components[0]["attrs"]["Footprints"] == "[]"
        and components[0]["attrs"]["Devices"] == "[]"
        and not any(k in ("WIRE", "BUS", "NET_FLAG", "NET_PORT") for k, _ in page),
        "原理图已含图框以外的器件或接线",
    )
    return document(files[PCB].decode("utf-8-sig"), source, nominal)


def incomplete(files, missing, name, source, nominal):
    """Classify only a known incomplete blank. Never invent a missing index entry."""
    if missing:
        return missing
    if project_index.unregistered_panel(
        files[name], files.__getitem__, source["identity"]
    ):
        _empty(files, source, nominal)
        return ["profile.panels"]
    return []


def hashes(files):
    return {
        k: sha256(v).hexdigest() for k, v in files.items() if not k.endswith(".tmp")
    }


def discarded_placeholder(root, path):
    """LCEDA may clean up an empty scratch file long after confirming close."""
    if path.suffix != ".tmp" or path.stat().st_size or path.resolve() != path:
        return False
    first = root / "blank"
    record = first / "incomplete.json"
    return (
        path.is_relative_to(first / "project")
        and record.is_file()
        and path.relative_to(first / "project").as_posix() in read(record)["empty_tmp"]
    )


def await_files(base, name, source, nominal, *, timeout=30):
    """Give LCEDA time to finish its initial multi-document save before close.

    This is only a readiness check. Accept documents solely from a closed
    session after verifying every identity and layer, even on a timeout.
    """
    project = base / "project"
    paths = [project / k for k in (name, *FILES, PCB)]
    start = time.monotonic()
    samples = []
    previous = previous_digest = None
    while True:
        remaining = start + timeout - time.monotonic()
        sizes = {}
        for path in paths:
            try:
                require(path.resolve() == path, "空白工程路径变化")
                size = path.stat().st_size
                require(0 <= size <= 4_000_000, "空白文档大小异常")
            except OSError:
                size = None
            sizes[path.name] = size
        digest = None
        if all(sizes.values()):
            try:
                files, missing = snapshot(project, name)
                if not missing:
                    validate(files, name, source, nominal)
                    digest = hashes(files)
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                IndexError,
            ):
                # A file can appear before its content or index entry. Only
                # observe here. Closed documents still face full verification.
                pass
        stable = digest is not None and digest == previous_digest and sizes == previous
        if sizes != previous or digest != previous_digest or stable or remaining <= 0:
            samples.append(
                {
                    "ms": round((time.monotonic() - start) * 1000),
                    "bytes": sizes,
                    "indexed": digest is not None,
                    "files": digest,
                }
            )
        if stable or remaining <= 0:
            write(base / "initial_save.json", {"samples": samples, "stable": stable})
            return stable
        previous, previous_digest = sizes, digest
        time.sleep(min(remaining, 0.5))


def capture(base, name, nominal):
    project = base / "project"
    project.mkdir(parents=True)
    seed = project / name
    write(seed, {})
    client = LCEDA(base, seed)
    with client.session("blank") as session:
        source = client.invoke("blank_stack", {"name": seed.stem})
        await_files(base, name, source, nominal)
    closed(base, name, session)
    require(read(base / "blank_stack.json") == source, "空白板回读不一致")
    files, missing = snapshot(project, name)
    missing = incomplete(files, missing, name, source, nominal)
    for delay in (1, 2, 4):
        if not missing:
            break
        time.sleep(delay)
        files, missing = snapshot(project, name)
        missing = incomplete(files, missing, name, source, nominal)
    receipt = {"session": session, "nominal_mm": nominal, "files": hashes(files)}
    if missing:
        empty = sorted(k for k in files if k.endswith(".tmp"))
        write(
            base / "incomplete.json",
            {**receipt, "missing": missing, "empty_tmp": empty},
        )
        return source, session, None
    text = validate(files, name, source, nominal)
    write(base / "receipt.json", receipt)
    return source, session, {**files, PCB: text.encode("utf8")}


def initialize(root, index, nominal, progress):
    """Capture a fresh seed under the writer lock, before any actual design write."""
    previous = None
    for folder in FOLDERS:
        require(not any(index.parent.iterdir()), "只允许初始化本次新建的工程")
        if previous:
            progress(
                {
                    "state": "building",
                    "stage": "design",
                    "message": "空白板未完整保存，正在另建一次空白工程。尚未开始正式绘图。",
                }
            )
            memory.defer(root, "design", progress)
        source, sid, files = capture(root / folder, index.name, nominal)
        if previous:
            require(
                sid != previous[0] and source["identity"]["project"] != previous[1],
                "不得复用已关闭的空白板工程",
            )
        if files is not None:
            break
        previous = sid, source["identity"]["project"]
    else:
        raise IncompleteTemplate(
            "嘉立创 EDA 未能完整保存空白板。已保留两次记录，尚未开始正式绘图。"
        )
    require(not any(index.parent.iterdir()), "正式工程已存在")
    for k, data in files.items():
        dest = index.parent / k
        dest.parent.mkdir(exist_ok=True, parents=True)
        require(dest.resolve() == dest, "正式工程路径已变化")
        with dest.open("xb") as f:
            f.write(data)
    return source["identity"]


def check(root, drawing, nominal, sessions):
    (index,) = (root / "project").glob("*.eprj3")
    used = set(sessions.values())
    projects = {drawing["identity"]["project"]}
    for folder in FOLDERS:
        base = root / folder
        files, missing = snapshot(base / "project", index.name)
        source = read(base / "blank_stack.json")
        missing = incomplete(files, missing, index.name, source, nominal)
        receipt = read(base / ("incomplete.json" if missing else "receipt.json"))
        original = source["identity"]
        sid = receipt["session"]
        closed(base, index.name, sid)
        require(
            sid not in used
            and original["project"] not in projects
            and receipt["nominal_mm"] == nominal
            and (
                receipt.get("files") == hashes(files)
                or (
                    not missing
                    and folder == "blank"
                    and set(receipt) == {"session", "nominal_mm"}
                )
            ),
            "初始化记录、来源文件或关闭证据不完整",
        )
        used.add(sid)
        projects.add(original["project"])
        if missing:
            require(
                folder == "blank"
                and not (base / "receipt.json").exists()
                and receipt["missing"] == missing,
                "空白板恢复记录有误",
            )
            continue
        require(
            not (base / "incomplete.json").exists()
            and (folder == "blank-retry" or not (root / "blank-retry").exists())
            and all(
                original[k] == drawing["identity"][k]
                for k in ("board", "sch", "page", "pcb")
            ),
            "初始化板厚的工程身份不符",
        )
        text = validate(files, index.name, source, nominal)
        require(
            jlc_process.persisted_stack(text)
            == jlc_process.layer_table(drawing["layout"]["stack"]),
            "实际叠层与新板初始化设置不一致",
        )
        return
    raise ValueError("没有完整的空白板初始化记录")


def evidence(root):
    # Older receipts predate per-file checksums. Preserve their version hash.
    receipt = root / "blank/receipt.json"
    if receipt.is_file() and "files" not in read(receipt):
        return []
    return [
        p
        for folder in FOLDERS
        for p in sorted((root / folder).rglob("*"))
        if p.is_file() and not discarded_placeholder(root, p)
    ]
