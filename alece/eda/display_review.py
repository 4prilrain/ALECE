"""Stage and independently validate display-only changes to new native files."""

from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from ..circuit import require
from ..intent import strict_json
from ..workflow import fingerprint, read
from . import format_review, native_display, project_index, read_recovery
from .client import write

FOLDER = "native-display"
LOG = "changes.json"
REPORT = "alece.lceda-display/1"


def enabled(card):
    spec = card["spec"]
    steps = card.get("pcb_revision", {}).get("steps", [])
    if "display_version" not in spec:
        return False
    require(
        type(spec["display_version"]) is int
        and spec["display_version"] == 1
        and spec.get("connection_source") == "system"
        and spec.get("silk_version") == 1,
        "未知的原生显示校验版本",
    )
    # Every byte of a thickness-only revision other than the core is locked.
    # Copies also retain the original schematic and panel without reformatting.
    return not steps


def _snapshot(project, drawing):
    from .. import pcb_delivery

    sheets = drawing["sheetIds"]
    require(
        isinstance(sheets, list)
        and 1 <= len(sheets) <= 16
        and all(isinstance(uid, str) and uid for uid in sheets)
        and len(set(sheets)) == len(sheets)
        and project.resolve() == project,
        "显示校验的工程路径或原理图页身份异常",
    )
    (index,) = project.glob("*.eprj3")
    snapshot = read_recovery.snapshot(project)
    expected = {
        index.name,
        project_index.PCB,
        project_index.PANEL,
        project_index.SCHEMATIC,
        *(project_index.SHEET.format(i + 1) for i in range(len(sheets))),
    }
    require(
        snapshot.keys() == expected
        and all(pcb_delivery.NATIVE.fullmatch("project/" + name) for name in expected)
        and all(p.resolve() == p for p in project.rglob("*")),
        "原生显示校验的工程文件或目录不符",
    )
    ids = project_index.verify(
        pcb_delivery._bytes(index),
        lambda name: pcb_delivery._bytes(project / name),
        len(sheets),
        sheet_ids=sheets,
    )
    require(
        all(drawing["identity"][k] == v for k, v in ids.items())
        and project_index.metadata(
            pcb_delivery._bytes(project / project_index.PCB),
            "PCB",
            "PCB1",
            board=ids["board"],
        )
        == ids["pcb"],
        "显示校验的原理图或板图身份不一致",
    )
    return snapshot


def _issues(folder, key):
    raw = format_review._read(
        folder / (Path(key).name + ".json"), format_review.DETAIL_LIMIT
    )
    return strict_json(raw.decode("utf-8-sig"))["value"]["problems"]


def _complete(result):
    return not result["unavailable"] and all(
        item["omitted"] == 0 for item in result["files"].values()
    )


def _differences(original, before, drawing, report):
    from .. import pcb_delivery

    replacements = {}
    entries = {}
    if not _complete(report):
        return replacements, entries
    docs = {
        project_index.PCB: ("PCB", drawing["identity"]["pcb"]),
        **{
            project_index.SHEET.format(n): ("SCH_PAGE", uuid)
            for n, uuid in enumerate(drawing["sheetIds"], 1)
        },
    }
    for key, (doc, uuid) in docs.items():
        if not report["files"]["project/" + key]["error"]:
            continue
        raw = pcb_delivery._bytes(original / key)
        issues = _issues(before, key)
        data, changes = native_display.render(raw, doc, uuid, issues)
        if changes:
            replacements[key] = data
            entries[key] = {
                "doc": doc,
                "uuid": uuid,
                "before": pcb_delivery.digest(raw),
                "after": pcb_delivery.digest(data),
                "records": changes,
            }
    return replacements, entries


def _diagnostics(folder, report, fixes):
    # A byte offset can move as earlier lines gain display attributes.
    # Preserve every other part of every unrelated diagnostic.
    remaining = Counter()
    for key in report["files"]:
        for row in _issues(folder, key):
            token = (
                key,
                row["severity"],
                row["code"],
                row.get("docType"),
                row.get("docUuid"),
                row.get("type"),
                row.get("id"),
                row.get("fileLine"),
                row.get("field"),
            )
            if fixes[token]:
                fixes[token] -= 1
            else:
                remaining[
                    key, fingerprint({k: v for k, v in row.items() if k != "offset"})
                ] += 1
    return remaining


def _cleared(folder, entries, before, after):
    """Accept only removal of the exact addressed errors, including record IDs."""
    if not _complete(before) or not _complete(after):
        return False
    fixes = Counter(
        (
            "project/" + key,
            "error",
            "SCHEMA_REQUIRED",
            data["doc"],
            data["uuid"],
            record["type"],
            record["id"],
            record["line"],
            field,
        )
        for key, data in entries.items()
        for record in data["records"]
        for field in record["fields"]
    )
    expected = _diagnostics(folder / "before", before, fixes)
    return not +fixes and expected == _diagnostics(folder / "after", after, Counter())


def _proposal(folder, original, drawing, writer, *, live):
    from .. import pcb_delivery

    check = format_review.check if live else format_review.audit
    initial = _snapshot(original, drawing)
    report = check(folder / "before", original, fingerprint(initial))
    changes, entries = _differences(original, folder / "before", drawing, report)
    result = {
        "format": REPORT,
        "writer": writer,
        "original": initial,
        "before": fingerprint(report),
        "changes": entries,
        "status": "unchanged" if _complete(report) else "incomplete",
        "before_errors": report["error"],
        "fields_added": 0,
    }
    if not changes:
        return result
    expected = {**initial, **{k: v["after"] for k, v in entries.items()}}
    ready = folder / "candidate" / "project"
    if live:
        ready.mkdir(parents=True)
        for key in initial:
            data = (
                changes[key] if key in changes else pcb_delivery._bytes(original / key)
            )
            path = ready / key
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
    require(
        read_recovery.snapshot(ready) == expected, "显示校验候选文件与原文重建结果不同"
    )
    after = check(folder / "after", ready, fingerprint(expected))
    approved = _cleared(folder, entries, report, after)
    result.update(
        status="applied" if approved else "rejected",
        candidate=expected,
        after=fingerprint(after),
        candidate_errors=after["error"],
        fields_added=report["error"] - after["error"] if approved else 0,
    )
    require(
        read_recovery.snapshot(ready) == expected
        and read_recovery.snapshot(original) == initial,
        "校验时原工程或显示候选文件已变化",
    )
    return result


def _writer(root, drawing, writer, *, live):
    (index,) = (root / "project").glob("*.eprj3")
    events = read_recovery._events(root)
    read_recovery._event_shapes(events)
    read_recovery._times(events)
    prefix = []
    for item in events:
        prefix.append(item)
        if item["event"] == "closed":
            break
    ops = [event.get("operation") for event in prefix[1:-1]]
    allowed = ("compose", "graph_route", "align_corners", "refine_ground", "lettering")
    require(
        type(writer) is str
        and writer
        and root.resolve() == root
        and enabled(read(root.parent / "decision.json"))
        and len(prefix) >= 4
        and prefix[0]["event"] == "open"
        and prefix[0]["stage"] == prefix[-1].get("stage") == "write"
        and prefix[0]["project"] == index.name
        and all(event.get("session") == writer for event in prefix)
        and prefix[-1]["event"] == "closed"
        and ops[:2] == list(allowed[:2])
        and ops == [name for name in allowed if name in ops]
        and fingerprint(read(root / "compose.json")) == fingerprint(drawing)
        and (
            not live
            or (
                len(prefix) == len(events)
                and not any(
                    (root / name).exists()
                    for name in ("sessions.json", "observe.json", "observe.js")
                )
                and not any(
                    (root.parent / name).exists()
                    for name in ("study.json", "pending-review.json", "reviewed.json")
                )
            )
        ),
        "未核实新工程写入已关闭，未改变原生显示记录",
    )
    return prefix, events[len(prefix) :]


def _replace(folder, source, project, key, before, after):
    """Use a same-volume atomic file replacement. Never rename the open folder."""
    from .. import pcb_delivery

    target = project / key
    temp = folder / "pending.bin"
    data = pcb_delivery._bytes(source / key)
    require(pcb_delivery.digest(data) == after[key], "显示替换来源与封存内容不符")
    with temp.open("xb") as out:
        out.write(data)
    try:
        require(
            pcb_delivery.digest(pcb_delivery._bytes(target)) == before[key]
            and pcb_delivery.digest(pcb_delivery._bytes(temp)) == after[key],
            "写入前工程或候选文件发生变化",
        )
        temp.replace(target)
    finally:
        if temp.exists() and temp.resolve() == temp and temp.read_bytes() == data:
            temp.unlink()


def _install(folder, project, result):
    """Keep both originals and checked candidates. Roll back only our own writes."""
    from .. import pcb_delivery

    original = result["original"]
    candidate = result["candidate"]
    ready = folder / "candidate" / "project"
    saved = folder / "writer" / "project"
    saved.mkdir(parents=True)
    require(
        read_recovery.snapshot(project) == original
        and read_recovery.snapshot(ready) == candidate
        and candidate.keys() == original.keys()
        and {k for k in original if original[k] != candidate[k]}
        == result["changes"].keys(),
        "原工程或候选在显示校验结束后发生变化",
    )
    for key in original:
        path = saved / key
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as output:
            output.write(pcb_delivery._bytes(project / key))
    require(read_recovery.snapshot(saved) == original, "原生显示备份与原稿不符")
    done = []
    try:
        for key in result["changes"]:
            _replace(folder, ready, project, key, original, candidate)
            done.append(key)
        require(read_recovery.snapshot(project) == candidate, "显示补全后工程不符")
    except (OSError, ValueError) as error:
        for key in reversed(done):
            _replace(folder, saved, project, key, candidate, original)
        require(
            read_recovery.snapshot(project) == original,
            "无法确认显示补全前的原稿已恢复",
        )
        if not isinstance(error, PermissionError):
            raise
        write(folder / "retained.json", {"reason": "file_locked", "restored": done})
        result.update(status="retained", fields_added=0)


def prepare(root, drawing, writer):
    """Only the just-closed writer's own new project is eligible, under its lock."""
    folder = root / FOLDER
    project = root / "project"
    prefix, _ = _writer(root, drawing, writer, live=True)
    folder.mkdir()
    result = _proposal(folder, project, drawing, writer, live=True)
    require(
        _writer(root, drawing, writer, live=True)[0] == prefix,
        "显示校验时写入记录已变化",
    )
    if result["status"] == "applied":
        _install(folder, project, result)
    result.update(events=fingerprint(prefix), checked_at=datetime.now(UTC).isoformat())
    write(folder / LOG, result)
    return audit(root, drawing, writer)


def audit(root, drawing, writer):
    """Replay the transformation against archived CLI diagnostics, offline."""
    folder = root / FOLDER
    project = root / "project"
    saved = folder / "writer" / "project"
    original = saved if saved.exists() else project
    require(
        folder.resolve() == folder
        and original.resolve() == original
        and all(p.resolve() == p for p in folder.rglob("*")),
        "原生显示存档路径异常",
    )
    prefix, tail = _writer(root, drawing, writer, live=False)
    data = format_review._read(folder / LOG, format_review.DETAIL_LIMIT)
    log = strict_json(data.decode("utf-8-sig"))
    checked = log.get("checked_at")
    require(
        isinstance(checked, str)
        and (not tail or (tail[0]["event"] == "open" and tail[0]["stage"] == "read")),
        "显示校验和独立重开顺序不符",
    )
    read_recovery._times([prefix[-1], {"time": checked}, *tail[:1]])
    expected = _proposal(folder, original, drawing, writer, live=False)
    expected.update(events=fingerprint(prefix), checked_at=checked)
    approved = expected["status"] == "applied"
    names = {"before", LOG}
    if "candidate" in expected:
        names.update(("after", "candidate"))
        candidate = folder / "candidate"
        require(
            {p.name for p in candidate.iterdir()} == {"project"},
            "显示候选目录异常",
        )
    if approved:
        names.add("writer")
        require(
            {p.name for p in saved.parent.iterdir()} == {"project"}, "显示原稿目录异常"
        )
        if (folder / "retained.json").exists():
            names.add("retained.json")
            record = strict_json(
                format_review._read(folder / "retained.json", 4096).decode()
            )
            restored = record["restored"]
            require(
                isinstance(restored, list)
                and len(restored) < len(expected["changes"])
                and record
                == {
                    "reason": "file_locked",
                    "restored": list(expected["changes"])[: len(restored)],
                },
                "显示原稿恢复记录异常",
            )
            expected.update(status="retained", fields_added=0)
    applied = expected["status"] == "applied"
    for key in ("before", "after"):
        if key in names and (folder / (key + "-errors")).exists():
            report = read(folder / key / format_review.REPORT)
            require(
                any(e.get("failure") == "invalid" for e in report["files"].values()),
                "多余的格式校验错误记录",
            )
            names.add(key + "-errors")
    require(
        {f.name for f in folder.iterdir()} == names
        and fingerprint(expected) == fingerprint(log)
        and approved == saved.exists()
        and read_recovery.snapshot(project)
        == expected["candidate" if applied else "original"],
        "原生显示校验依据或重开工程发生变化",
    )
    return {
        "format": REPORT,
        "status": expected["status"],
        "before_errors": expected["before_errors"],
        "fields_added": expected["fields_added"],
        "changed_records": sum(len(v["records"]) for v in expected["changes"].values())
        if applied
        else 0,
        "sha256": format_review._sha(data),
    }
