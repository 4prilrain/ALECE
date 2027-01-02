"""Plan → explicit approval → exclusive new project → independent readback → evidence."""

import json
import os
import re
import tempfile
import time
import uuid
from contextlib import contextmanager
from hashlib import file_digest, sha256
from pathlib import Path

from . import signal_bank
from .circuit import SCHEMA as CIRCUIT_SCHEMA
from .circuit import Circuit, inspect_circuit
from .core import CORE_SCHEMAS, Core, propose_core
from .core_verify import inspect_core
from .eda.client import LCEDA, event, write
from .eda.stackup import apply_stack, verify_edit
from .fanout import Fanout, propose_fanout
from .intent import Decision, check_private_input
from .panel import Panel, propose
from .prototype import assembly
from .prototype_verify import inspect_prototype
from .route_verify import inspect_routing
from .sheet import Sheet, preflight
from .signal_chain import Chain
from .station_verify import inspect_placement
from .verify import inspect_board, inspect_chain, inspect_fanout


def failure_detail(exc):
    """Preserve the full diagnostic without logging credential-like input."""
    message = str(exc)
    try:
        check_private_input(message)
    except ValueError:
        return type(exc).__name__ + "（详情可能包含凭据，已隐藏）"
    return message


def read(path):
    def unique(entries):
        mapping = dict(entries)
        if len(mapping) != len(entries):
            raise ValueError("文件存在重复字段：" + str(path))
        return mapping

    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def fingerprint(*records):
    return sha256(
        json.dumps(records, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def request_record(panel, interpretation=None):
    spec = panel.record()
    if interpretation is not None:
        rounds = interpretation["rounds"]
        if not 1 <= len(rounds) <= 3 or len({r["provider"] for r in rounds}) != 1:
            raise ValueError("需求解释的轮数或渠道不符。")
        for r in rounds:
            Decision.parse(r["model_decision"])
        if any(
            Decision.parse(r["checked"]).decision
            not in ("actions", "order", "conflict")
            for r in rounds[:-1]
        ):
            raise ValueError("需求已结束，不能继续追问。")
        final = Decision.parse(rounds[-1]["checked"])
        if interpretation["format"] == "alece.intent/2":
            reply = interpretation["explicit_reply"]
            if (
                len(rounds) > 2
                or final.decision not in ("actions", "order")
                or set(reply) != {"input_sha256", "keys"}
                or not re.fullmatch("[a-f0-9]{64}", reply["input_sha256"])
                or reply["keys"] != list(panel.keys)
            ):
                raise ValueError("补充的按键顺序与提案不符。")
        elif (
            interpretation["format"] != "alece.intent/1"
            or "explicit_reply" in interpretation
            or final.panel() != panel
            or rounds[-1]["model_decision"] != rounds[-1]["checked"]
        ):
            raise ValueError("需求解释与方案不一致。")
        spec["interpretation"] = interpretation
    return spec


def plan(root: Path, text: str, *, interpretation=None):
    panel = Panel.parse(text)
    spec, design = request_record(panel, interpretation), propose(panel)
    return _save_plan(root, panel, spec, design)


def plan_bus(root, record):
    fanout = Fanout.parse(record)
    return _save_plan(root, fanout, fanout.record(), propose_fanout(fanout))


def plan_circuit(root, spec):
    circuit = Circuit.parse(spec)
    return _save_plan(root, circuit, circuit.record, circuit.propose())


def plan_interface(root, spec):
    bank = signal_bank.SignalBank.parse(spec)
    return _save_plan(root, bank, bank.record, bank.propose())


def plan_chain(root, spec):
    chain = Chain.parse(spec)
    return _save_plan(root, chain, chain.record(), chain.propose())


def plan_core(root, source, *, pcb_layout=False, prototype=False, route=False):
    from .host import audit_host

    source = source.resolve(strict=True)
    if root.resolve().is_relative_to(source):
        raise ValueError("请使用独立目录。")
    if route and not prototype:
        raise ValueError("布线必须明确选择四层原型和安装孔。")
    if prototype and not pcb_layout:
        raise ValueError("叠层和安装孔必须显式选择 PCB 布局。")
    plan = audit_host(source)
    spec = {
        "schema": "station.core/5"
        if route
        else "station.core/4"
        if prototype
        else "station.core/3"
        if pcb_layout
        else "station.core/2",
        "host_sha256": fingerprint(plan),
        **{k: plan[k] for k in ("constraints", "assignments", "external_bus")},
    }
    return plan_core_record(root, spec)


def plan_core_record(root, spec):
    """Validate both live host plans and frozen station recipes before writing."""
    core = Core.parse(spec)
    return _save_plan(root, core, spec, propose_core(core))


def _save_plan(root, request, spec, design):
    root.mkdir(parents=True, exist_ok=False)
    write(root / "request.json", spec)
    write(root / "proposal.json", design)
    if "prototype" in design:
        (root / "assembly.md").write_text(
            assembly(design), encoding="utf8", newline="\n"
        )
    digest = fingerprint(spec, design)
    event(root, "planned", sha256=digest)
    return request, design, digest[:16]


def approved(root, token):
    spec, design = read(root / "request.json"), read(root / "proposal.json")
    if spec.get("schema") in CORE_SCHEMAS:
        request = Core.parse(spec)
        regenerated = fingerprint(request.record, propose_core(request))
    elif spec.get("schema") == signal_bank.SCHEMA:
        request = signal_bank.SignalBank.parse(spec)
        regenerated = fingerprint(request.record, request.propose())
    elif spec.get("schema") == CIRCUIT_SCHEMA:
        request = Circuit.parse(spec)
        regenerated = fingerprint(request.record, request.propose())
    elif spec.get("schema") == "passive.chain/1":
        request = Chain.parse(spec)
        regenerated = fingerprint(request.record(), request.propose())
    elif spec.get("schema") == "i2c.fanout/1":
        request = Fanout.parse(spec)
        regenerated = fingerprint(request.record(), propose_fanout(request))
    elif spec.get("schema") == "console.keys/1":
        request = Panel.parse(spec["text"])
        regenerated = fingerprint(
            request_record(request, spec.get("interpretation")), propose(request)
        )
    else:
        raise ValueError("无法识别的设计规格版本。")
    digest = fingerprint(spec, design)
    if "prototype" in design and (root / "assembly.md").read_text("utf8") != assembly(
        design
    ):
        raise ValueError("装配预检单与提案不符。")
    if token != digest[:16] or digest != regenerated:
        raise ValueError("提案已变更或确认码错误，请在新目录重新预览。")
    return request, design, digest


class WriterBusy(RuntimeError):
    """No EDA operation has started in the requested critical section."""


@contextmanager
def single_writer(*, wait=0):
    # The OS releases this advisory lock even if the Python process terminates.
    with (Path(tempfile.gettempdir()) / "alece-lceda-writer.lock").open("a+b") as lock:
        lock.seek(0)
        deadline = time.monotonic() + wait
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise WriterBusy(
                        "EDA 写入锁被占用，本阶段尚未启动。请等待其他任务结束。"
                    ) from exc
                time.sleep(0.5)
        yield


def _check_project_documents(project, identity):
    """Tie each native document to the session, irrespective of its byte count."""

    def unique(suffix):
        matches = list(project.rglob("*" + suffix))
        if len(matches) != 1 or not matches[0].is_file():
            raise ValueError("工程文档不唯一或缺失：" + suffix)
        return matches[0]

    index = read(unique(".eprj3"))
    profile = index.get("profile") if isinstance(index, dict) else None
    boards = profile.get("boards") if isinstance(profile, dict) else None
    if not isinstance(boards, dict) or identity["board"] not in boards:
        raise ValueError("工程索引与当前板卡不符。")
    for suffix, kind, key in ((".esch2", "SCH_PAGE", "page"), (".epcb2", "PCB", "pcb")):
        identifiers = []
        with unique(suffix).open(encoding="utf-8-sig") as source:
            for line in source:
                if not line.strip():
                    continue
                header, sep, payload = line.rstrip("\r\n").partition("||")
                if not sep:
                    raise ValueError("工程文档记录不完整：" + suffix)
                meta = json.loads(header)
                if not isinstance(meta, dict) or not meta.get("type"):
                    raise ValueError("工程文档记录类型缺失：" + suffix)
                if meta["type"] == "DOCHEAD":
                    doc = json.loads(payload.removesuffix("|"))
                    if not isinstance(doc, dict):
                        raise ValueError("工程文档头损坏：" + suffix)
                    if doc.get("docType") == kind:
                        identifiers.append(doc.get("uuid"))
        if identifiers != [identity[key]]:
            raise ValueError("工程文档与回读标识不符：" + suffix)


def evidence(root):
    build = root / "execution"
    files = [
        root / "request.json",
        root / "proposal.json",
        root / "events.jsonl",
        build / "draw.json",
        build / "observe.json",
        build / "sessions.json",
        build / "draw.js",
        build / "observe.js",
        build / "events.jsonl",
    ]
    schema = read(root / "request.json").get("schema")
    if schema in CORE_SCHEMAS or schema in (CIRCUIT_SCHEMA, signal_bank.SCHEMA):
        files.extend(build / name for name in ("frame.js", "frame.json", "paper.json"))
    if schema == "station.core/5":
        files.append(build / "review-only.zip")
    if schema in ("station.core/4", "station.core/5"):
        files.extend([root / "assembly.md", build / "stack-before.bin"])
    project = build / "project"
    _check_project_documents(project, read(build / "draw.json")["identity"])
    files.extend(f for f in project.rglob("*") if f.is_file())
    hashes = {}
    for path in files:
        with path.open("rb") as stream:
            hashes[path.relative_to(root).as_posix()] = file_digest(
                stream, "sha256"
            ).hexdigest()
    return hashes


def review(root):
    run = root / "execution"
    sessions = read(run / "sessions.json")
    request, design, digest = approved(root, sessions["approved"][:16])
    if sessions["approved"] != digest or sessions["writer"] == sessions["reader"]:
        raise ValueError("需求版本或重开会话不符。")
    index = root / sessions["project"]
    if (
        index.resolve().parent != run.resolve() / "project"
        or index.suffix != ".eprj3"
        or not index.is_file()
    ):
        raise ValueError("会话中的工程路径无效。")
    history = [
        json.loads(line)
        for line in (run / "events.jsonl").read_text("utf8").splitlines()
    ]
    lifecycle = [
        (e["event"], e["session"]) for e in history if e["event"] in ("open", "closed")
    ]
    if lifecycle != [
        (kind, sessions[stage])
        for stage in ("writer", "reader")
        for kind in ("open", "closed")
    ]:
        raise ValueError("缺少完整的写入、关闭和重开记录。")
    if any(e.get("project") != index.name for e in history if e["event"] == "open"):
        raise ValueError("重开记录指向了不同的工程。")
    identity = read(run / "draw.json")["identity"]
    observed = read(run / "observe.json")
    if isinstance(request, (Core, Circuit, signal_bank.SignalBank)):
        outcome = (
            signal_bank.inspect(request, design, identity, observed)
            if isinstance(request, signal_bank.SignalBank)
            else inspect_circuit(request, design, identity, observed)
            if isinstance(request, Circuit)
            else inspect_core(request.record, identity, observed)
        )
        calls = [
            (e["operation"], e["session"]) for e in history if e["event"] == "invoke"
        ]
        if calls != [
            ("frame", sessions["writer"]),
            ("draw", sessions["writer"]),
            ("observe", sessions["reader"]),
        ]:
            raise ValueError("图框预检、写入或重开检查顺序不符。")
        before = read(run / "paper.json")
        if read(run / "frame.json")["identity"] != identity:
            raise ValueError("检查图框和实际绘图使用了不同的图页。")
        preflight(before, design)
        sheet = Sheet.load(index.parent, identity).inspect(design["sheet"])
        if "circuits" in design["sheet"]:
            expected_flags = sorted(
                [r["net"], *r["flag"]] for r in design["sheet"]["circuits"] if r["flag"]
            )
            if sorted(observed.get("flags", [])) != expected_flags:
                sheet["errors"].append(
                    {"source": "sheet", "object": "重开后电源标识与方案不同"}
                )
        if sheet["frame"] != before:
            sheet["errors"].append({"source": "sheet", "object": "绘制前后图框变化"})
        if sheet["errors"]:
            outcome["status"] = "fail"
            outcome["errors"].extend(sheet["errors"])
        outcome["sheet"] = sheet
        if request.record["schema"] in (
            "station.core/3",
            "station.core/4",
            "station.core/5",
        ):
            inspect_placement(request.record, design, observed, outcome)
        if request.record["schema"] in ("station.core/4", "station.core/5"):
            verify_edit(run, identity, design["prototype"], history)
            inspect_prototype(design, observed, outcome)
        if request.record["schema"] == "station.core/5":
            inspect_routing(design, observed, outcome, run / "review-only.zip")
    elif isinstance(request, Chain):
        outcome = inspect_chain(request.stages, identity, observed)
    elif isinstance(request, Fanout):
        outcome = inspect_fanout(len(request.ports), identity, observed)
    else:
        outcome = inspect_board(request.keys, identity, observed)
    outcome["request_sha256"] = digest
    outcome["project"] = sessions["project"]
    return outcome


def audit(root):
    manifest = read(root / "manifest.json")
    if evidence(root) != manifest["sha256"]:
        raise ValueError("文件已变化，原验收结论失效。请以原始快照重新核验。")
    result = review(root)
    if fingerprint(result) != fingerprint(read(root / "report.json")):
        raise ValueError("当前复核与已保存的报告不一致。")
    return result


def _new_sheet(project, identity):
    """LCEDA can acknowledge a save before its default frame reaches disk."""
    from time import sleep

    for attempt in range(21):
        try:
            return Sheet.load(project, identity)
        except ValueError as error:
            # Only poll a missing frame on a fresh page. Never reissue an EDA command.
            if str(error) != "未找到受支持的图框。" or attempt == 20:
                raise
            sleep(0.25)


def build(root: Path, token: str):
    root = root.resolve(strict=True)
    request, design, digest = approved(root, token)
    run = root / "execution"
    with single_writer():
        if run.exists():
            raise ValueError(
                "本目录已开始过执行，不自动重放。请检查事件记录或使用全新目录。"
            )
        run.mkdir()
        (run / "project").mkdir()
        kind = (
            "Station"
            if isinstance(request, Core)
            else "Logic"
            if isinstance(request, signal_bank.SignalBank)
            else "Circuit"
            if isinstance(request, Circuit)
            else "Signal"
            if isinstance(request, Chain)
            else f"I2C-{len(request.ports)}"
            if isinstance(request, Fanout)
            else f"{len(request.keys)}K"
        )
        name = f"ALECE-{kind}-{uuid.uuid4().hex[:8]}"
        index = run / "project" / (name + ".eprj3")
        write(
            index, {}
        )  # Desktop initializes its own default documents; never invent UUIDs.
        client = None
        try:
            client = LCEDA(run, index)
            event(run, "approved", sha256=digest)
            with client.session("write") as writer:
                payload = {"name": name, "design": design}
                if isinstance(request, (Core, Circuit, signal_bank.SignalBank)):
                    frame = client.invoke("frame", {"name": name})
                    payload["expected"] = frame["identity"]
                    blank = _new_sheet(index.parent, frame["identity"])
                    if blank.parts or any(
                        blank.page.get(t) for t in ("WIRE", "LINE", "RECT", "TEXT")
                    ):
                        raise ValueError("新工程图页非空，停止布局。")
                    write(run / "paper.json", blank.frame)
                    preflight(blank.frame, design)
                drawing = client.invoke("draw", payload)
            if "prototype" in design:
                if any(
                    s.get("status") != "closed"
                    and s.get("path")
                    and Path(s["path"]).resolve() == index
                    for s in client.call("session", "list")
                ):
                    raise RuntimeError("工程尚有打开的会话，停止设置叠层。")
                apply_stack(run, drawing["identity"], design["prototype"])
            with client.session("read") as reader:
                if writer == reader:
                    raise RuntimeError("没有获得独立回读会话。")
                client.invoke(
                    "observe",
                    {
                        "name": name,
                        "expected": drawing["identity"],
                        "schematic_only": design.get("scope") == "schematic_only",
                        "station_layout": design.get("scope") == "station_layout",
                        "prototype_board": "prototype" in design,
                        "routed": "routing" in design,
                        "module_map": not isinstance(request, Core),
                        "preview": run.as_posix(),
                    },
                )
            write(
                run / "sessions.json",
                {
                    "writer": writer,
                    "reader": reader,
                    "approved": digest,
                    "project": index.relative_to(root).as_posix(),
                },
            )
            result = review(root)
            event(run, "reviewed", status=result["status"])
            write(root / "manifest.json", {"sha256": evidence(root)})
            write(root / "report.json", result)
            return audit(root)
        except (Exception, KeyboardInterrupt) as exc:
            write(
                run / "stopped.json",
                {
                    "status": "unknown"
                    if client and client.uncertain
                    else "incomplete",
                    "error": failure_detail(exc),
                    "retry": False,
                },
            )
            raise
