"""Copy-only native routing. A receipt binds the input layout, route and readback."""

from . import pad_check, pcb_import, placement, route_paths, routing_verify
from .eda.client import LCEDA, event, write
from .sheet import require
from .workflow import fingerprint, read

SCHEMA = "alece.io-routing/1"


def proposal(path, base, plan):
    verified = placement.restore(path, base, plan)
    original = read(path / "core/observe.json")
    traces = route_paths.plan(verified, original)
    # Check the network tree before exposing a confirmation, independently of A*.
    routing_verify.segments(traces["lines"])
    routing_verify.connectivity(traces["lines"], original)
    return {
        "approval": fingerprint(
            SCHEMA,
            path.name,
            plan["approval"],
            read(path / "core/receipt.json"),
            traces,
        ),
        "layout": plan,
        "paths": traces,
        "before": verified,
    }


def snapshot(path, source, base, plan):
    require(
        path.resolve() == path and not path.is_relative_to(source),
        "请使用新的布线目录。",
    )
    parent = path / "layout" / source.name
    parent.mkdir(parents=True, exist_ok=False)
    placement.snapshot(parent, base, plan["layout"])
    write(parent / "decision.json", read(source / "decision.json"))
    receipt = read(source / "core/receipt.json")
    require(receipt["files"] == placement.files(source / "core"), "布局源文件已变化。")
    pcb_import._copy(source / "core", parent / "core", receipt["files"])
    write(parent / "core/receipt.json", receipt)
    return parent


def audit(root, base, plan):
    report = placement.audit(
        root, base, {**plan["layout"], "approval": plan["approval"]}, routed=True
    )
    obs = read(root / "observe.json")
    _, board = pad_check.embedded(root / "project", ".epcb2", obs["identity"]["pcb"])
    require(
        read(root / "route.json")["count"] == len(plan["paths"]["lines"]),
        "布线输入不符。",
    )
    info = routing_verify.inspect(plan["paths"], board, obs)
    return {
        **report,
        **info,
        "schema": SCHEMA,
        "routed": True,
        "before_ratlines": plan["before"]["ratlines"],
        "production_ready": False,
    }


def create(path, parent, base, plan, update):
    root = path / "core"
    source = parent / "core"
    original = read(source / "receipt.json")["files"]
    require(original == placement.files(source), "布局在确认后改变。")
    pcb_import._copy(
        source, root, {k: v for k, v in original.items() if k.startswith("project/")}
    )
    index = pad_check.document(root / "project", ".eprj3")
    client = LCEDA(root, index)
    event(root, "approved", sha256=plan["approval"])
    update(
        {
            "state": "building",
            "stage": "design",
            "message": "正在新副本写入走线并重建底层地铜。",
        }
    )
    with client.session("routing") as writer:
        saved = client.invoke(
            "route",
            {
                "name": index.stem,
                "documents": read(source / "observe.json")["identity"],
                "pads": plan["before"]["pads"],
                "plan": plan["paths"],
                "ratlines": plan["before"]["ratlines"],
            },
        )
    update(
        {
            "state": "building",
            "stage": "audit",
            "message": "正在独立重开，核对逐脚连通性、地铜、飞线和 ERC / DRC。",
        }
    )
    with client.session("read") as reader:
        require(writer != reader, "必须独立重开。")
        client.invoke(
            "observe",
            {
                "name": index.stem,
                "expected": saved["identity"],
                "pad_check": True,
                "placement": True,
                "route_check": True,
                "preview": root.as_posix(),
            },
        )
    write(root / "sessions.json", pcb_import._proof(root, index, "route"))
    result = audit(root, base, plan)
    write(root / "review.json", result)
    write(
        root / "receipt.json",
        {"approval": plan["approval"], "files": placement.files(root, "route")},
    )
    return result


def restore(path, base, plan):
    root = path / "core"
    require(
        read(root / "receipt.json")
        == {"approval": plan["approval"], "files": placement.files(root, "route")},
        "布线副本或证据已变化。",
    )
    report = audit(root, base, plan)
    require(report == read(root / "review.json"), "铜连接复核与保存结果不一致。")
    return report
