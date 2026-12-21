"""UI-facing service: read-only preview, explicit creation in a new folder, offline recovery."""

import re
from pathlib import Path

from . import assembly, workflow
from .core import Core, propose_core
from .eda.client import write
from .host_verify import check
from .intent import clean
from .station_intent import interpret
from .workflow import fingerprint, read

_PROFILES = "f5a4b72ca6bf77c2a2e2172136051aab7cec45d49cd447d7df51ab3962d6439c"
_OPTIONS = {"light": "光照", "serial": "调试串口"}
_BASIC = ["小屏幕", "温湿度"]
_FAILURES = (
    ValueError,
    OSError,
    TypeError,
    KeyError,
    IndexError,
    AttributeError,
    RuntimeError,
)


def _recipe(flags):
    records = read(Path(__file__).with_name("station_profiles.json"))
    check(fingerprint(records) == _PROFILES, "内置方案来源已变，请检查安装。")
    spec = records[2 * flags["light"] + flags["serial"]]
    design = propose_core(Core.parse(spec))
    roles = [m["role"] for m in design["prototype"]["external"]["modules"]]
    check(
        roles == ["显示屏", "环境传感器"] + (["光照传感器"] if flags["light"] else [])
        and any(p["ref"] == "J4" for p in design["parts"]) is flags["serial"],
        "所选功能与电路不符。",
    )
    return spec, design


def _version(root):
    if root is None:
        return None
    root = Path(root).resolve(strict=True)
    if (root / "core").exists() or (root / "decision.json").exists():
        check(status(root)["state"] == "review", "旧版本证据不完整，请先核对原工程。")
        root = root / "core"
    report = workflow.audit(root)
    spec = read(root / "request.json")
    check(
        spec["schema"] == "station.core/5"
        and report["status"] == "review"
        and not report["errors"]
        and not report["production_ready"]
        and report["routing"]["export"] == "pass",
        "只能在已通过布线核验的环境站版本上改版。",
    )
    flags = {
        "serial": spec["constraints"]["serial"],
        "light": len(spec["external_bus"]["ports"]) == 3,
    }
    check(
        fingerprint(*_recipe(flags)) == report["request_sha256"],
        "此工程不在已核对的版本范围。",
    )
    return {
        "features": flags,
        "manifest": fingerprint(read(root / "manifest.json")),
        "design": report["request_sha256"],
    }


def _previous(source):
    if source is None:
        return None
    flags = source["features"]
    check(
        set(source) == {"features", "manifest", "design"}
        and set(flags) == set(_OPTIONS)
        and all(type(v) is bool for v in flags.values())
        and re.fullmatch("[0-9a-f]{64}", source["manifest"])
        and source["design"] == fingerprint(*_recipe(flags)),
        "旧版本摘要与方案不一致。",
    )
    return flags


def _draft(text, source, answer, provider, receipt=None, *, options=None):
    text = clean(text)
    previous = _previous(source)
    parsed = interpret(text, previous, answer, provider, receipt=receipt)
    card = {
        "schema": "station.draft/1",
        "description": text,
        "answer": answer,
        "source": source,
        "provider": provider,
        "model": parsed.get("model"),
        "production_ready": False,
    }
    if parsed["state"] != "parsed":
        return {**card, **parsed}
    delta = parsed["delta"]
    flags = {
        k: (previous or {}).get(k, False) if delta[k] == "keep" else delta[k] == "add"
        for k in _OPTIONS
    }
    if options is not None:
        check(
            type(options) is dict
            and set(options) == set(_OPTIONS)
            and all(type(v) is bool for v in options.values()),
            "请核对勾选的功能。",
        )
        flags = card["user_options"] = options.copy()
    if previous == flags:
        return {
            **card,
            "state": "unchanged",
            "message": "原版已经符合要求，不需要再生成一个工程。",
        }
    spec, design = _recipe(flags)
    added = list(_BASIC) if previous is None else []
    removed = []
    kept = [] if previous is None else list(_BASIC)
    for key, label in _OPTIONS.items():
        was = (previous or {}).get(key, False)
        if flags[key]:
            (kept if was else added).append(label)
        elif was:
            removed.append(label)
    extra = ["扩展板", "转接线"] + (
        ["串口转换器（连接电脑时需要）"] if flags["serial"] else []
    )
    plan = {
        "features": flags,
        "functions": _BASIC + [label for k, label in _OPTIONS.items() if flags[k]],
        "modules": [m["model"] for m in design["prototype"]["external"]["modules"]],
        "extras": extra,
        "price": {"amount": None, "basis": "尚未查价，不含外设、加工及运费估算。"},
        "board_mm": design["board_mm"],
        "layers": 4,
        "parts": len(design["parts"]),
        "allocated_ma": design["budget"]["allocated_ma"],
        "limit_ma": design["budget"]["rail_limit_ma"],
        "notes": [
            "USB-C 仅供电，不能传数据。",
            "电流为设计预留量，未经实测。",
            "只生成设计文件，不包含固件，暂不能下单。",
        ],
    }
    card.update(
        state="confirm",
        proposal=plan,
        changes={"added": added, "removed": removed, "kept": kept},
        design_sha256=fingerprint(spec, design),
        message="确认方案后生成新版本，保留原工程。"
        if previous
        else "请确认方案，再生成新工程。",
    )
    return {**card, "approval": fingerprint(card)}


def preview(text, *, base=None, answer=None, provider=None, expected_version=None):
    """Only an explicit provider can send the cleaned request, answer and two previous flags."""
    source = _version(base)
    if expected_version is not None:
        check(
            source is not None and source["manifest"] == expected_version,
            "当前工程已变化，请重新打开版本后再预览。",
        )
    return _draft(text, source, answer, provider)


def _validate(card, approval, source):
    check(
        card.get("state") == "confirm" and approval and card["approval"] == approval,
        "请先查看并确认当前方案。",
    )
    check(
        bool(card["provider"]) == (card["model"] is not None),
        "缺少模型回执，不能重新请求。",
    )
    expected = revise(card, source, card.get("user_options"))
    check(
        fingerprint(card) == fingerprint(expected),
        "方案、需求或旧工程发生变化，请重新预览。",
    )
    return expected


def revise(card, source, options):
    """Replay the existing receipt; checkbox choices never become model input."""
    return _draft(
        card["description"],
        source,
        card["answer"],
        card["provider"],
        card["model"],
        options=options,
    )


def _state(state, message, **data):
    return {
        "schema": "station.result/1",
        "state": state,
        "production_ready": False,
        "message": message,
        **data,
    }


def _receipt(root, card):
    return {
        "approval": card["approval"],
        **{
            k: fingerprint(read(root / k / "manifest.json"))
            for k in ("core", "assembly")
        },
    }


def status(root):
    """Reopen without side effects; never trust a saved picture or completion marker alone."""
    root = Path(root)
    if not root.is_dir():
        return _state("failed", "找不到这个版本，请检查项目所在的位置。")
    if not (root / "complete.json").is_file():
        if (root / "failed.json").is_file():
            return _state("failed", "设计检查未通过，请保留此版本并检查报告。")
        return _state(
            "interrupted", "尚不能确认是否保存完成，请先检查原工程，不要重复生成。"
        )
    try:
        card = read(root / "decision.json")
        receipt = read(root / "complete.json")
        _validate(card, receipt["approval"], card["source"])
        data = assembly.audit_assembly(root / "core", root / "assembly")
        check(
            data["request_sha256"] == card["design_sha256"]
            and data["status"] == "review"
            and data["production_ready"] is False
            and receipt == _receipt(root, card),
            "结果和确认的方案不一致。",
        )
        return _state(
            "review",
            "设计文件已核对，实物待验证，暂不能下单。",
            description=card["description"],
            proposal=card["proposal"],
            changes=card["changes"],
            source=card["source"],
            version=receipt["core"],
            pending=data["pending"],
            preview="assembly/index.html",
            project="core/" + read(root / "core/report.json")["project"],
        )
    except _FAILURES:
        return _state(
            "failed", "文件缺失或复核不符。请保留此版本，核对原始工程和装配资料。"
        )


def create(root, card, *, approval, base=None, progress=None):
    """One new directory per confirmed revision; no resume or implicit overwrite."""
    root = Path(root).resolve()
    if base is not None:
        base = Path(base).resolve(strict=True)
        check(not root.is_relative_to(base), "新版本不能写进旧工程。")
    card = _validate(card, approval, _version(base))
    root.mkdir(parents=True, exist_ok=False)
    write(root / "decision.json", card)

    def notify(stage, message):
        if progress:
            progress(_state("building", message, stage=stage))

    try:
        core = root / "core"
        spec, _ = _recipe(card["proposal"]["features"])
        _, design, token = workflow.plan_core_record(core, spec)
        check(
            fingerprint(spec, design) == card["design_sha256"], "主板方案变化，请停止。"
        )
        notify("design", "方案已确认，正在生成并重新检查图纸和电路板。")
        report = workflow.build(core, token)
        if (
            report["status"] != "review"
            or report["errors"]
            or report["request_sha256"] != card["design_sha256"]
        ):
            write(root / "failed.json", {"stage": "design"})
            return status(root)
        notify("assembly", "主板已重新打开，正在从独立副本核对物料和装配位置。")
        assembly.assemble(core, root / "assembly")
        check(_version(base) == card["source"], "生成期间旧工程发生变化。")
        write(root / "complete.json", _receipt(root, card))
        return status(root)
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        # A definitive contract mismatch differs from a native timeout.
        if (
            not (root / "complete.json").exists()
            and not (root / "failed.json").exists()
        ):
            write(root / "failed.json", {"stage": "verification"})
        return status(root)
    except (RuntimeError, OSError):
        # The native process may still be saving. Never reissue the command here.
        return status(root)
