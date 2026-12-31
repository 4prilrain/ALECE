"""LCEDA's strict record check. Keep its original diagnostics alongside the local review."""

import hashlib
import os
import subprocess
from collections import Counter
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from ..circuit import require
from ..intent import strict_json
from .client import executable, write

LIMIT = 1000
LEVELS = ("error", "warning", "info")
REPORT = "format.json"
DETAIL_LIMIT = 8_000_000


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _read(path, limit):
    require(
        path.resolve() == path and path.is_file() and path.stat().st_size <= limit,
        "格式校验记录的路径或大小不符",
    )
    return path.read_bytes()


def _sources(project):
    from ..pcb_delivery import MAX_MEMBER, NATIVE

    entries = {}
    for f in sorted(project.rglob("*")):
        if f.suffix.lower() not in {".esch2", ".epcb2", ".epan2"}:
            continue
        key = f.relative_to(project.parent).as_posix()
        require(NATIVE.fullmatch(key), "原生文档目录不符")
        entries[key] = _sha(_read(f, MAX_MEMBER))
    pages = len(entries) - 2
    require(
        1 <= pages <= 16
        and set(entries)
        == {
            "project/pcb/PCB1.epcb2",
            "project/panel/Panel1.epan2",
            *(f"project/sch/Schematic1/P{i}.esch2" for i in range(1, pages + 1)),
        },
        "缺少封存的原理图、PCB 或拼板文档",
    )
    return entries


def _inspect(data, source, key, *, live_path=None):
    """A successful command can still contain a failed value.ok and exit with zero."""
    envelope = strict_json(data.decode("utf-8-sig"))
    value = envelope["value"]
    description = value["input"]
    original = description["path"]
    records = sum(bool(line.strip()) for line in source.splitlines())
    require(
        envelope["ok"] is True
        and description["kind"] == "file"
        and original.replace("\\", "/").endswith("/" + key)
        and (live_path is None or Path(original).resolve() == live_path)
        and description["bytes"] == len(source)
        and description["records"] == records
        and type(value["docs"]) is list
        and records == sum(doc["records"] for doc in value["docs"]) > 0,
        "格式检查未覆盖同一份原生文件",
    )
    summary = value["summary"]
    problems = value["problems"]
    counts = {k: summary[k] for k in LEVELS}
    codes = summary["byCode"]
    require(
        all(type(n) is int and n >= 0 for n in counts.values())
        and type(codes) is dict
        and all(type(n) is int and n > 0 for n in codes.values())
        and sum(counts.values()) == sum(codes.values())
        and value["ok"] is (counts["error"] == 0)
        and type(problems) is list
        and len(problems) == min(LIMIT, sum(counts.values()))
        and Counter(p["severity"] for p in problems) <= Counter(counts)
        and Counter(p["code"] for p in problems) <= Counter(codes),
        "格式检查错误计数与明细不符",
    )
    examples = []
    for item in problems:
        if item["severity"] == "error" and len(examples) < 5:
            examples.append(
                {
                    k: item[k]
                    for k in ("code", "docType", "type", "field", "fileLine")
                    if k in item
                }
            )
    return {
        **counts,
        "codes": codes,
        "examples": examples,
        "omitted": sum(counts.values()) - len(problems),
    }


def _result(version, items):
    counts = {k: sum(item.get(k, 0) for item in items.values()) for k in LEVELS}
    missing = [name for name, item in items.items() if "failure" in item]
    return {
        "format": "alece.lceda-format/1",
        "version": version,
        "order_ready": False,
        "status": "incomplete"
        if missing
        else "errors"
        if counts["error"]
        else "passed",
        "unavailable": missing,
        **counts,
        "files": items,
    }


def _evaluate(folder, project, version, entries, *, live=False):
    from ..pcb_delivery import MAX_MEMBER

    items = {}
    for key, sha in entries.items():
        source = project.parent / key
        name = source.name
        record = folder / (name + ".json")
        raw = _read(record, DETAIL_LIMIT)
        item = {"sha256": sha, "report_sha256": _sha(raw)}
        state = strict_json(raw.decode("utf-8-sig"))
        if "failure" in state:
            require(
                set(state) == {"failure"}
                and state["failure"] in ("timeout", "unavailable", "invalid"),
                "未识别的格式校验状态",
            )
            item.update(state)
        else:
            data = _read(source, MAX_MEMBER)
            require(_sha(data) == sha, "校验期间文档变化")
            item.update(_inspect(raw, data, key, live_path=source if live else None))
        items[key] = item
    return _result(version, items)


def audit(folder, project, version):
    entries = _sources(project)
    expected = {Path(k).name + ".json" for k in entries} | {REPORT}
    require(
        folder.resolve() == folder and {f.name for f in folder.iterdir()} == expected,
        "格式校验目录不完整",
    )
    report = _evaluate(folder, project, version, entries)
    stored = strict_json(_read(folder / REPORT, DETAIL_LIMIT).decode("utf8"))
    from ..workflow import fingerprint

    require(fingerprint(report) == fingerprint(stored), "格式校验记录与文件不符")
    return report


def check(folder, project, version):
    """Run once per document. No session, write, schema waiver or lenient flag."""
    from ..pcb_delivery import MAX_MEMBER

    entries = _sources(project)
    folder.mkdir(parents=True, exist_ok=False)
    require(folder.resolve() == folder, "格式校验目标路径异常")
    try:
        exe = executable()
    except RuntimeError:
        exe = None
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY")}
    for key, sha in entries.items():
        path = project.parent / key
        dest = folder / (path.name + ".json")
        if not exe:
            write(dest, {"failure": "unavailable"})
            continue
        try:
            result = subprocess.run(
                [
                    exe,
                    "format",
                    "validate",
                    "--file",
                    str(path),
                    "--max-problems",
                    str(LIMIT),
                ],
                cwd=folder,
                check=False,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=90,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            reason = (
                "timeout"
                if isinstance(exc, subprocess.TimeoutExpired)
                else "unavailable"
            )
            write(dest, {"failure": reason})
            continue
        data = _read(path, MAX_MEMBER)
        require(_sha(data) == sha, "格式校验前后原生文件变化")
        try:
            require(
                result.returncode == 0 and len(result.stdout) <= DETAIL_LIMIT,
                "校验命令失败",
            )
            _inspect(result.stdout, data, key, live_path=path)
        except (ValueError, TypeError, KeyError, AttributeError):
            write(dest, {"failure": "invalid"})
            # Retain the CLI output privately for diagnosis. It can include local paths.
            evidence = folder.with_name(folder.name + "-errors")
            evidence.mkdir(exist_ok=True)
            require(evidence.resolve() == evidence, "格式错误存档路径异常")
            for ext, raw in (("stdout", result.stdout), ("stderr", result.stderr)):
                with (evidence / (path.name + "." + ext)).open("xb") as output:
                    output.write(raw)
        else:
            with dest.open("xb") as stream:
                stream.write(result.stdout)
    require(_sources(project) == entries, "格式校验期间的文档清单变化")
    report = _evaluate(folder, project, version, entries, live=True)
    write(folder / REPORT, report)
    return audit(folder, project, version)


def package(archive, expected, root):
    from .. import pcb_delivery, pcb_reopen

    raw = pcb_delivery._bytes(archive.resolve(strict=True), pcb_delivery.MAX_BYTES)
    receipt = pcb_delivery.verify(raw, expected)
    with ZipFile(BytesIO(raw)) as z:
        manifest = strict_json(z.read(pcb_delivery.INDEX).decode("utf8"))
        root.mkdir(parents=True, exist_ok=False)
        write(root / "receipt.json", receipt)
        pcb_reopen._copy(root, manifest, z.read)
        pcb_reopen._unchanged(root, manifest)
        report = check(root / "format", root / "project", manifest["version"])
        pcb_reopen._unchanged(root, manifest)
        return report
