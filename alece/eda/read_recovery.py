"""One new read after a rejected, explicitly closed observe. Never replay a write."""

import hashlib
import json
from datetime import datetime
from pathlib import Path

from ..circuit import require
from ..intent import strict_json
from .client import OBSERVE_STEPS, session_identity, write

FAILED = "failed-read"
FAILED_FILES = {"observe.js", "schematic.png", "layout.png"}


def _sha(path):
    require(path.is_file() and path.resolve() == path, "回读记录的文件路径发生变化")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(project):
    require(project.is_dir() and project.resolve() == project, "无法确认原生工程路径")
    return {
        p.relative_to(project).as_posix(): _sha(p)
        for p in project.rglob("*")
        if p.is_file()
    }


def _events(root):
    path = root / "events.jsonl"
    require(
        path.resolve() == path and path.stat().st_size < 120_000,
        "回读会话记录异常",
    )
    return [strict_json(s) for s in path.read_text("utf8").splitlines()]


def _event_shapes(events):
    fields = {
        "open": {"stage", "session", "project"},
        "invoke": {"operation", "session"},
        "closed": {"stage", "session"},
        "cli_error": {"operation", "category", "exit_code", "uncertain"},
    }
    for event in events:
        kind = event.get("event")
        require(kind in fields, "回读事件类别不符")
        keys = fields[kind] | {"time", "event"}
        if kind == "cli_error" and "observe_step" in event:
            keys = keys | {"observe_step", "observe_kind"}
        require(set(event) == keys, "回读事件字段不符")


def _check_failure(events, name, writer):
    """The writer must have closed first. A rejected check or unknown state stops."""
    require(len(events) >= 7, "缺少完整的写入和重开记录")
    _event_shapes(events)
    prefix = events[:-4]
    opened, invoked, rejected, closed = events[-4:]
    sid = opened.get("session")
    ops = [e.get("operation") for e in prefix[1:-1]]
    require(
        type(writer) is str
        and writer
        and type(sid) is str
        and sid
        and sid != writer
        and prefix[0]["event"] == "open"
        and prefix[0]["stage"] == "write"
        and prefix[0]["project"] == opened.get("project") == name
        and all(e.get("session") == writer for e in prefix)
        and all(e["event"] == "invoke" for e in prefix[1:-1])
        and ops
        in (
            ["compose"],
            ["compose", "graph_route"],
            ["compose", "graph_route", "refine_ground"],
            ["compose", "graph_route", "lettering"],
            ["compose", "graph_route", "refine_ground", "lettering"],
            ["compose", "graph_route", "align_corners"],
            ["compose", "graph_route", "align_corners", "lettering"],
            ["compose", "graph_route", "align_corners", "refine_ground"],
            ["compose", "graph_route", "align_corners", "refine_ground", "lettering"],
        )
        and prefix[-1]["event"] == "closed"
        and prefix[-1]["stage"] == "write"
        and opened["event"] == "open"
        and opened.get("stage") == closed.get("stage") == "read"
        and invoked["event"] == "invoke"
        and invoked.get("operation") == "observe"
        and invoked.get("session") == closed.get("session") == sid
        and rejected["event"] == "cli_error"
        and rejected.get("operation") == "invoke"
        and rejected.get("category") == "rejected"
        and type(rejected.get("exit_code")) is int
        and rejected["exit_code"] == 1
        and rejected.get("uncertain") is False
        and rejected.get("observe_kind", "host") == "host"
        and "compose_step" not in rejected
        and closed["event"] == "closed",
        "首次独立回读未确认关闭、状态不明或检查未通过，不重复操作。",
    )
    _times(events)
    return sid


def _times(events):
    times = [datetime.fromisoformat(e["time"]) for e in events]
    require(all(t.tzinfo for t in times) and times == sorted(times), "会话时间顺序不符")


def _confirm(client, writer, failed):
    rows = client.sessions()
    for sid in (writer, failed):
        item = session_identity(rows, sid, client.index)
        require(item and item["status"] == "closed", "未确认原工程的读写会话都已关闭")
    require(
        not any(
            row.get("status") != "closed"
            and isinstance(row.get("path"), str)
            and Path(row["path"]).is_absolute()
            and Path(row["path"]).resolve() == client.index
            for row in rows
        ),
        "该工程仍有打开的会话，已停止重新读取。",
    )


def _inputs(script):
    # Compare the prior inputs as data. Code always comes from the installed client.
    require(
        script.resolve() == script and script.stat().st_size < 120_000,
        "回读脚本路径或大小不符",
    )
    with script.open(encoding="utf8") as source:
        require(
            source.readline().rstrip() == "const result = await (async () => {",
            "回读脚本头部不符",
        )
        line = source.readline().rstrip()
    require(line.startswith("const input = ") and line.endswith(";"), "读取参数缺失")
    result = strict_json(line.removeprefix("const input = ")[:-1])
    require(type(result) is dict, "读取参数格式无效")
    return result


def _same(left, right):
    # Boolean flags must not compare equal to the numbers 0 and 1.
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(
        right, sort_keys=True, allow_nan=False
    )


def _confirm_request(script, request, original):
    previous = _inputs(script)
    require(
        _same(previous, {**request, "preview": original.as_posix()}),
        "重开对象或核对范围与上次不符",
    )


def _verify_inputs(root, index, same_directory):
    """Pin both reads to the original drawing and complete, identical checks."""
    from ..board_study import compose, observe_request

    first = _inputs(root / FAILED / "observe.js")
    second = _inputs(root / "observe.js")
    paths = [Path(item["preview"]) for item in (first, second)]
    # Archived or copied studies can move. Never open a path read from a script.
    require(
        all(
            p.is_absolute()
            and ".." not in p.parts
            and p.name == root.name
            and p.parent.name == root.parent.name
            for p in paths
        )
        and (paths[0] == paths[1]) is same_directory,
        "两次回读的预览目录不符",
    )
    spec = strict_json((root.parent / "decision.json").read_text("utf8"))["spec"]
    drawing = strict_json((root / "compose.json").read_text("utf8"))
    expected = observe_request(
        root, index.stem, compose(spec), drawing, {"checkPour": True}
    )
    require(
        all(
            _same(item, {**expected, "preview": p.as_posix()})
            for item, p in zip((first, second), paths, strict=True)
        ),
        "两次回读的图页、工程身份或核对范围不符",
    )


def _reason(error, *, same_directory):
    # A live retry requires a positive, bounded diagnosis from observe.js.
    # An archived pre-diagnostic rejection can only be audited in a new folder.
    require(
        (
            error.get("observe_kind") == "host"
            and error.get("observe_step") in OBSERVE_STEPS
        )
        or (
            not same_directory
            and "observe_kind" not in error
            and "observe_step" not in error
        ),
        "首次回读中断原因无法确认，未重复操作。",
    )


def recover(client, writer, request, baseline, progress):
    """Recheck the inventory, keep the rejected outputs and use a different reader."""
    root = client.root
    previous = root / FAILED
    require(
        not client.uncertain
        and not client.sid
        and request["module_map"] is True
        and request["verifyMarkers"]
        and request["name"] == client.index.stem
        and request["preview"] == root.as_posix()
        and not any(
            (root / f).exists() for f in (FAILED, "observe.json", "sessions.json")
        )
        and not any(
            (root.parent / f).exists()
            for f in ("study.json", "reviewed.json", "pending-review.json")
        ),
        "不允许重复回读已有结果或状态不明的工程。",
    )
    events = _events(root)
    sid = _check_failure(events, client.index.name, writer)
    _reason(events[-2], same_directory=client.index.parent == root / "project")
    _confirm_request(root / "observe.js", request, client.index.parent.parent)
    _confirm(client, writer, sid)
    require(
        baseline
        and baseline == snapshot(root / "project") == snapshot(client.index.parent),
        "首次回读后原生文件发生变化，未重新读取。",
    )
    progress(
        {
            "state": "building",
            "stage": "verify",
            "message": "首次读取中断。已确认工程未变、会话已关闭，正在重新读取一次，不会重新绘图。",
        }
    )
    previous.mkdir()
    originals = {}
    for key in sorted(FAILED_FILES):
        source, dest = root / key, previous / key
        if source.exists():
            originals[key] = _sha(source)
            require(
                dest.resolve() == dest and not dest.exists(), "首次回读存档路径不符"
            )
            source.rename(dest)
    proof = {
        "initial_reader": sid,
        "events": events,
        "native": baseline,
        "files": originals,
        "same_directory": client.index.parent == root / "project",
    }
    write(previous / "record.json", proof)
    with client.session("read") as reader:
        require(reader and reader not in (sid, writer), "不能复用先前的会话")
        client.invoke("observe", request)
    require(
        baseline == snapshot(client.index.parent) == snapshot(root / "project"),
        "重读后原生文件已变化，已停止。",
    )
    return {"reader": reader, "writer": writer, "initial_reader": sid}


def verify(root, events, sessions, index):
    """Validate the entire failed attempt before comparing the successful sequence."""
    prior = root / FAILED
    require(
        ("initial_reader" in sessions) == prior.exists(),
        "首次回读记录缺失或与会话不符",
    )
    if not prior.exists():
        return events
    _times(events)
    status = prior / "record.json"
    require(
        prior.resolve() == prior and status.resolve() == status and status.is_file(),
        "首次回读记录路径无效",
    )
    proof = strict_json(status.read_text("utf8"))
    _event_shapes(events)
    sid = _check_failure(events[:-3], index.name, sessions["writer"])
    _reason(events[-5], same_directory=proof["same_directory"])
    require(
        set(sessions) == {"initial_reader", "writer", "reader"}
        and type(sessions["reader"]) is str
        and sessions["reader"]
        and sessions["writer"] != sessions["reader"]
        and sessions["reader"]
        != sid
        == sessions["initial_reader"]
        == proof["initial_reader"]
        and type(proof["same_directory"]) is bool
        and set(proof)
        == {"initial_reader", "events", "native", "files", "same_directory"}
        and _same(events[:-3], proof["events"])
        and proof["native"] == snapshot(root / "project")
        and {"observe.js"} <= proof["files"].keys() <= FAILED_FILES
        and {p.name for p in prior.iterdir()} == {"record.json", *proof["files"]}
        and all(_sha(prior / k) == v for k, v in proof["files"].items()),
        "首次回读记录、重开会话或工程原件不符。",
    )
    _verify_inputs(root, index, proof["same_directory"])
    return [*events[:-7], *events[-3:]]
