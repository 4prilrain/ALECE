"""Export from a disposable copy. Never save a station snapshot or place an order."""

import json
import shutil
from hashlib import sha256
from pathlib import Path

from .assembly_page import render
from .eda.assembly_copper import inspect_assembly_copper
from .eda.assembly_tables import verify_tables
from .eda.client import LCEDA, write
from .host_verify import check
from .workflow import audit, fingerprint, read, single_writer


def _profile(source):
    report = audit(source)
    check(
        read(source / "request.json")["schema"] == "station.core/5"
        and report["status"] == "review"
        and not report["production_ready"]
        and not report["errors"]
        and report["layout"]["routing"] == "pass"
        and report["routing"]["export"] == "pass",
        "需要已复核的布线主板，不能用空布局或异常工程导出。",
    )
    return report


def _digest(file):
    return sha256(file.read_bytes()).hexdigest()


def _tree(folder):
    return {
        f.relative_to(folder).as_posix(): _digest(f)
        for f in folder.rglob("*")
        if f.is_file()
    }


def export_tables(source, root):
    source = source.resolve(strict=True)
    root = root.resolve()
    check(not root.is_relative_to(source), "不得在验收快照中写入装配资料。")
    with single_writer():
        report = _profile(source)
        original = source / report["project"]
        docs = read(source / "execution/observe.json")["identity"]
        expected = _tree(original.parent)
        root.mkdir(parents=True, exist_ok=False)
        copy = shutil.copytree(original.parent, root / "project")
        check(_tree(copy) == expected, "工程副本与原件不同。")
        eda = LCEDA(root, copy / original.name)
        with eda.session("assembly"):
            eda.invoke(
                "assembly",
                {"name": original.stem, "documents": docs, "dest": root.as_posix()},
            )
        check(_tree(copy) == expected, "导出期间工程发生变化。")
        check(_profile(source) == report, "原始证据在导出中变化。")


def _check_session(root, source, report, obs):
    info = read(root / "assembly.json")
    events = [
        json.loads(line)
        for line in (root / "events.jsonl").read_text("utf8").splitlines()
    ]
    check(
        [e["event"] for e in events] == ["open", "invoke", "closed"]
        and len({e["session"] for e in events}) == 1
        and events[0]["session"]
        and events[0]["stage"] == events[2]["stage"] == "assembly"
        and events[0]["project"] == Path(report["project"]).name
        and events[1]["operation"] == "assembly",
        "装配导出会话不完整。",
    )
    check(
        all(
            info["identity"][k] == obs["identity"][k]
            for k in ("board", "sch", "page", "pcb")
        ),
        "装配导出与原工程文档不匹配。",
    )
    check(
        info["files"]
        == {name: (root / name).stat().st_size for name in ("bom.csv", "pnp.csv")},
        "导出文件长度不符。",
    )
    check(
        _tree(root / "project") == _tree(source / "execution/project"),
        "工程副本与源文件不一致。",
    )


def review_assembly(source, root):
    source = source.resolve(strict=True)
    root = root.resolve(strict=True)
    report = _profile(source)
    run = source / "execution"
    design = read(source / "proposal.json")
    obs = read(run / "observe.json")
    _check_session(root, source, report, obs)
    tables = verify_tables(
        (root / "bom.csv").read_bytes(), (root / "pnp.csv").read_bytes(), design, obs
    )
    copper = inspect_assembly_copper(run / "review-only.zip", design, obs)
    previews = {}
    for name in ("layout.png", "schematic.png"):
        image = run / name
        check(
            image.stat().st_size == obs["previews"][name]
            and image.stat().st_size < 12_000_000
            and image.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"),
            "预览图缺失或不匹配。",
        )
        previews[name] = _digest(image)
    return {
        "schema": "station.assembly/1",
        "status": "review",
        "production_ready": False,
        "source_manifest": _digest(source / "manifest.json"),
        "request_sha256": report["request_sha256"],
        "previews": previews,
        "table_check": "pass",
        "geometry_check": "pass",
        **tables,
        **copper,
        "serial": any(p["ref"] == "J4" for p in design["parts"]),
        "modules": design["prototype"]["external"]["modules"],
        "budget": design["budget"],
        "pending": [
            "确认外接模块版本和实际耗电，检查插头与外壳空间。",
            "扩展板转接线须断电核对，不能同号直连 QT。",
            "请工程师复核回流、混装接口与板厂工艺。",
        ],
    }


def _manifest(root):
    return {
        name: _digest(root / name)
        for name in (
            "assembly.js",
            "assembly.json",
            "events.jsonl",
            "bom.csv",
            "pnp.csv",
            "result.json",
            "index.html",
        )
    }


def audit_assembly(source, root):
    check(
        read(root / "manifest.json") == _manifest(root),
        "装配资料已变化，请保留原快照并重新核对。",
    )
    result = review_assembly(source, root)
    check(
        fingerprint(result) == fingerprint(read(root / "result.json")),
        "装配资料与重新核对的结果不符。",
    )
    check(
        (root / "index.html").read_bytes()
        == render(result, source / "execution").encode("utf8"),
        "预览与复核结果不符。",
    )
    return result


def finish_assembly(source, root):
    data = review_assembly(source, root)
    page = render(data, source / "execution")
    write(root / "result.json", data)
    with (root / "index.html").open("xb") as f:
        f.write(page.encode("utf8"))
    write(root / "manifest.json", _manifest(root))
    return audit_assembly(source, root)


def assemble(source, root):
    export_tables(source, root)
    return finish_assembly(source, root)
