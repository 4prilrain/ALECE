"""One bounded schematic repair. Authority comes from a previously audited panel, not an LLM."""

import json
import shutil
import uuid
from hashlib import sha256
from pathlib import Path

from .eda.client import LCEDA, write
from .verify import contract, inspect_board
from .workflow import audit, fingerprint, read, single_writer


def _netlist_notice(drc):
    violations = drc["violations"]
    return (
        drc["state"] == "failed"
        and type(drc["totalCount"]) is int
        and drc["totalCount"] == 1
        and len(violations) == 1
        and isinstance(violations[0], dict)
        and violations[0].get("ruleName") == "Import Changes"
        and violations[0].get("errorType") == "Netlist Error"
    )


def assess(keys, identity, observation, *, attempted=False):
    """Recompute facts from the raw readback, never trust a supplied diagnosis or patch."""
    facts = inspect_board(keys, identity, observation)

    def outcome(action, reason, edit=None):
        return {"action": action, "reason": reason, "edit": edit, "inspection": facts}

    if facts["status"] == "pass":
        return outcome("accept", "三路端点与独立规格相符，规则检查通过。")
    if attempted:
        return outcome("stop", "复验未通过，已用完一次修订额度。")
    if facts["missing"] or facts["warnings"]:
        return outcome("stop", "证据不完整或存在警告。")
    errors = []
    for error in facts["errors"]:
        if error["source"] == "drc" and _netlist_notice(error["actual"]):
            continue  # May accompany the mismatch; final inspection still requires zero violations.
        errors.append(error)
    if len(errors) != 1 or errors[0]["source"] != "schematic":
        return outcome("stop", "不是单一原理图端点差异。")
    endpoint = errors[0]["object"]
    wanted, _ = contract(keys)
    allowed = {f"J1.{i + 3}": wanted[f"J1.{i + 3}"] for i in range(len(keys))}
    if endpoint not in allowed or errors[0]["actual"] not in allowed.values():
        return outcome("stop", "只允许已确认的 J1 按键信号之间的错接。")
    pin = facts["connections"][endpoint]
    if not (pin["expected"] == pin["pcb"] == pin["pads"] == allowed[endpoint]):
        return outcome("stop", "PCB、焊盘与已确认规格无法相互印证。")
    return outcome(
        "rewire",
        "仅一个 J1 信号与原理图不符，PCB、焊盘与已确认规格一致。",
        {"endpoint": endpoint, "before": pin["schematic"], "after": pin["expected"]},
    )


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _files(folder, *, allowed=None):
    result = {}
    for path in sorted(folder.rglob("*")):
        stat = path.lstat()
        _require(
            not path.is_symlink()
            and not (getattr(stat, "st_file_attributes", 0) & 1024),
            "拒绝链接或重解析点。",
        )
        if not path.is_dir():
            _require(path.is_file(), "发现非普通文件。")
            if allowed is not None:
                _require(
                    path.relative_to(folder).as_posix() in allowed,
                    "候选目录含额外文件。",
                )
            result[path.relative_to(folder).as_posix()] = sha256(
                path.read_bytes()
            ).hexdigest()
    return result


def _fixed(files):
    return {k: v for k, v in files.items() if not k.endswith((".esch2", ".eprj3"))}


def _reference(base, candidate):
    original = audit(base)
    _require(original["status"] == "pass", "仅接受已通过独立复核的参考工程。")
    spec = read(base / "request.json")
    _require("left_to_right" in spec, "单点修订仅适用于按键板。")
    ref = base / original["project"]
    expected = _files(ref.parent)
    _require(
        candidate.is_file() and candidate.suffix == ".eprj3", "请给出单个 .eprj3 索引。"
    )
    names = (set(expected) - {ref.name}) | {candidate.name}
    source = _files(candidate.parent, allowed=names)
    _require(
        set(source) == names and _fixed(source) == _fixed(expected),
        "待检查副本文件结构或 PCB 与参考工程不符。",
    )
    return {
        "keys": spec["left_to_right"],
        "request_sha256": original["request_sha256"],
        "reference_identity": read(base / "execution/observe.json")["identity"],
        "source_files": source,
    }


def _identity(reference, actual):
    # Opening at a new path changes projectId, but never the board, sheet or PCB IDs.
    _require(
        all(reference[k] == actual[k] for k in ("board", "page", "sch", "pcb")),
        "副本图页或 PCB 身份不符。",
    )
    return {**reference, "project": actual["project"]}


def _copy_hashes(spec):
    return {
        spec["index"] if k.endswith(".eprj3") else k: v
        for k, v in spec["source_files"].items()
    }


def _evaluate(root, spec):
    keys = spec["keys"]
    before = read(root / "before/observe.json")
    identity = _identity(spec["reference_identity"], before["identity"])
    first = assess(keys, identity, before)
    _require(
        fingerprint(read(root / "decision.json")) == fingerprint(first),
        "原始证据与动作选择不一致。",
    )
    steps = [("before", "observe")]
    last = first
    status = {"stop": "blocked", "accept": "unchanged", "rewire": "proposed"}[
        first["action"]
    ]
    if first["action"] == "rewire" and spec["apply"] is True:
        steps.extend([("change", "rewire"), ("after", "observe")])
        receipt = read(root / "change/rewire.json")
        _require(
            receipt["identity"] == identity and receipt["edit"] == first["edit"],
            "修订回执与授权动作不符。",
        )
        last = assess(keys, identity, read(root / "after/observe.json"), attempted=True)
        status = "repaired" if last["action"] == "accept" else "failed"
    sessions = []
    for stage, operation in steps:
        events = [
            json.loads(line)
            for line in (root / stage / "events.jsonl").read_text("utf8").splitlines()
        ]
        _require(
            [e["event"] for e in events] == ["open", "invoke", "closed"]
            and events[0]["project"] == spec["index"]
            and events[1]["operation"] == operation
            and len({e["session"] for e in events}) == 1,
            "缺少独立会话或操作记录。",
        )
        sessions.append(events[0]["session"])
    _require(len(set(sessions)) == len(steps), "不能复用读写会话。")
    _require(
        (root / "change").exists() == (len(steps) > 1)
        and (root / "after").exists() == (len(steps) > 1),
        "修订记录不完整。",
    )
    current = _files(root / "project")
    _require(
        current.keys() == _copy_hashes(spec).keys()
        and _fixed(current) == _fixed(spec["source_files"])
        and (len(steps) > 1 or current == _copy_hashes(spec)),
        "副本 PCB、配置或文件清单发生变化。",
    )
    return {
        "status": status,
        "request_sha256": spec["request_sha256"],
        "project": "project/" + spec["index"],
        "edit": first["edit"],
        "writes": int(len(steps) > 1),
        "sessions": sessions,
        "reason": last["reason"],
        "inspection": last["inspection"],
    }


def _evidence(root):
    return {k: v for k, v in _files(root).items() if k != "manifest.json"}


def audit_repair(root):
    _require(
        read(root / "manifest.json") == _evidence(root), "修订文件已变化，原结论失效。"
    )
    result = _evaluate(root, read(root / "task.json"))
    _require(
        fingerprint(result) == fingerprint(read(root / "report.json")),
        "离线复核与修订报告不一致。",
    )
    return result


def repair(base: Path, candidate: Path, root: Path, *, apply=False, approval=None):
    """Inspect a new, isolated copy. One opt-in correction, then independent inspection or stop."""
    base, candidate, root = (
        base.resolve(strict=True),
        candidate.resolve(strict=True),
        root.resolve(),
    )
    _require(
        not root.is_relative_to(base) and not root.is_relative_to(candidate.parent),
        "输出不能位于输入工程内。",
    )
    with single_writer():
        spec = _reference(base, candidate)
        if approval is not None:
            _require(
                apply is True
                and spec["request_sha256"] == approval["request_sha256"]
                and fingerprint(spec["source_files"]) == approval["project_sha256"],
                "已确认的参考或候选工程已改变。",
            )
        root.mkdir(parents=True, exist_ok=False)
        project = root / "project"
        index = project / ("Repair-Keys-" + uuid.uuid4().hex[:12] + ".eprj3")
        spec.update(index=index.name, apply=apply)
        write(root / "task.json", spec)
        client = None
        sessions = set()

        def invoke(stage, operation, **params):
            nonlocal client
            folder = root / stage
            folder.mkdir()
            client = LCEDA(folder, index)
            with client.session(stage) as sid:
                _require(sid not in sessions, "会话被复用，停止。")
                sessions.add(sid)
                return client.invoke(operation, {"name": index.stem, **params})

        try:
            for rel in spec["source_files"]:
                dest = index if rel == candidate.name else project / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(candidate.parent / rel, dest)
            copied = _copy_hashes(spec)
            _require(_files(project) == copied, "副本与输入快照不一致。")
            before = invoke("before", "observe")
            identity = _identity(spec["reference_identity"], before["identity"])
            decision = assess(spec["keys"], identity, before)
            write(root / "decision.json", decision)
            if approval is not None:
                _require(
                    decision["action"] == "rewire"
                    and decision["edit"] == approval["edit"],
                    "新回读与用户确认的修订不一致，未执行。",
                )
            if decision["action"] == "rewire" and apply is True:
                _require(_files(project) == copied, "写入前副本已发生变化。")
                receipt = invoke(
                    "change", "rewire", expected=identity, edit=decision["edit"]
                )
                _require(
                    receipt["identity"] == identity
                    and receipt["edit"] == decision["edit"],
                    "修订回执不符。",
                )
                invoke("after", "observe", expected=identity)
            _require(
                _reference(base, candidate)
                == {k: v for k, v in spec.items() if k not in ("apply", "index")},
                "输入工程发生变化。",
            )
            write(root / "report.json", _evaluate(root, spec))
            write(root / "manifest.json", _evidence(root))
            return audit_repair(root)
        except (Exception, KeyboardInterrupt):
            write(
                root / "stopped.json",
                {
                    "status": "unknown"
                    if client and client.uncertain
                    else "incomplete",
                    "retry": False,
                },
            )
            raise
