"""Read-only panel investigation. A model may request a tool, never certify or edit a board."""

from . import providers
from .repair import audit_repair
from .verify import SIGNALS, contract
from .workflow import audit, fingerprint, read

TOOLS = {
    "trace_pin": "追踪一个有差异的按键信号脚。endpoint 填引脚，target 留空。",
    "propose_rewire": "追踪后提出一个原理图改线建议。endpoint 填已追踪的引脚，target 填目标网络。",
    "finish": "没有差异时结束。两个参数均留空。",
    "escalate": "证据不足或不确定时交给人复核。两个参数均留空。",
}
PINS = tuple(f"J1.{i}" for i in range(3, 7))
FORMAT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["tool", "endpoint", "target"],
    "properties": {
        k: {"type": "string", "enum": list(values)}
        for k, values in (
            ("tool", TOOLS),
            ("endpoint", ("", *PINS)),
            ("target", ("", *SIGNALS.values())),
        )
    },
}
PROMPT = (
    "你是 ALECE 按键板调查员。只输出一个 JSON 对象，包含 tool、endpoint、target 三个字符串。"
    "requirements 是已确认的从左到右的按键，schematic 是原理图实读。先找不符的引脚并追踪。"
    "仅在追踪后，PCB、焊盘及同一通道的电阻和电容与规格一致时才建议修改原理图，否则交人工。"
    "只用 available 中的工具。" + "".join(f"{k}：{v}" for k, v in TOOLS.items())
)


def choice(tool, endpoint="", target=""):
    return {"tool": tool, "endpoint": endpoint, "target": target}


def parse(value):
    fields = FORMAT["properties"]
    if (
        not isinstance(value, dict)
        or value.keys() != fields.keys()
        or any(value[key] not in spec["enum"] for key, spec in fields.items())
    ):
        raise ValueError("不允许的工具或参数。")
    return value


def evidence(source):
    """Re-audit on every resume. Deliberately keep raw observations out of model messages."""
    if (source / "task.json").is_file():
        report = audit_repair(source)
        keys = read(source / "task.json")["keys"]
        inspection = report["inspection"]
        pending = report["status"] == "proposed"
    else:
        report = inspection = audit(source)
        spec = read(source / "request.json")
        if spec.get("schema") != "console.keys/1":
            raise ValueError("此调查仅适用于按键板。")
        keys = spec["left_to_right"]
        pending = False
    wanted, _ = contract(keys)
    requirements = [
        {"action": key, "pin": pin, "signal": wanted[pin]}
        for key, pin in zip(keys, PINS)
    ]
    valid = set(SIGNALS.values())
    schematic = {}
    for item in requirements:
        pin = item["pin"]
        net = inspection["connections"][pin].get("schematic")
        schematic[pin] = net if net in valid else None
    ready = inspection["status"] == "pass" or pending
    return {
        "manifest": fingerprint(read(source / "manifest.json")),
        "request_sha256": report["request_sha256"],
        "project": report["project"],
        "requirements": requirements,
        "schematic": schematic,
        "gate": "investigate" if pending else "clean" if ready else "blocked",
        "edit": report["edit"] if pending else None,
        "inspection": inspection,
    }


def initial(facts):
    if facts["gate"] == "blocked":
        return {
            "status": "blocked",
            "reason": "验收未通过或超出单点修订范围，不调用模型。",
        }
    return {"status": "active"}


def context(facts, state):
    available = ["escalate"]
    if facts["gate"] == "clean":
        available.append("finish")
    elif state.get("trace"):
        available.append("propose_rewire")
    else:
        available.append("trace_pin")
    return {
        "requirements": facts["requirements"],
        "schematic": facts["schematic"],
        "trace": state.get("trace"),
        "available": available,
    }


def local(data):
    """Offline reference policy. It receives exactly the same projection as the model."""
    for item in data["requirements"]:
        pin = item["pin"]
        if item["signal"] != data["schematic"][pin]:
            if data["trace"] is None:
                return choice("trace_pin", pin)
            return choice("propose_rewire", pin, item["signal"])
    return choice("finish")


def decide(provider, data, key):
    if provider == "local":
        return local(data), {"provider": "local"}
    return providers.request(
        provider,
        data,
        key,
        prompt=PROMPT,
        schema=FORMAT,
        name="panel_investigation",
        parse=parse,
    )


def advance(facts, state, call):
    """The registry permits reads or a data-only proposal, never a write or raw command."""
    rejected = {
        "status": "rejected",
        "reason": "动作与当前阶段、端点或独立验收证据不一致。",
    }
    tool = parse(call)["tool"]
    pin = call["endpoint"]
    target = call["target"]
    if state["status"] != "active" or tool not in context(facts, state)["available"]:
        return rejected
    if tool in ("finish", "escalate"):
        if pin or target:
            return rejected
        if tool == "escalate":
            return {"status": "review", "reason": "请求人工复核。"}
        return {"status": "clean", "reason": "工程已通过独立复核，无须修订。"}
    if pin not in facts["schematic"]:
        return rejected
    connections = facts["inspection"]["connections"]
    row = connections[pin]
    if tool == "trace_pin":
        if target or row["schematic"] == row["expected"]:
            return rejected
        slot = int(pin[-1]) - 2
        trace = {}
        for ref in (pin, f"R{slot * 2}.2", f"C{slot}.1"):
            trace[ref] = {k: connections[ref][k] for k in ("schematic", "pcb", "pads")}
            if any(v not in SIGNALS.values() for v in trace[ref].values()):
                return rejected
        return {"status": "active", "trace": trace}
    edit = {"endpoint": pin, "before": row["schematic"], "after": target}
    if (
        tool != "propose_rewire"
        or pin not in state["trace"]
        or edit != facts["edit"]
        or not (target == row["expected"] == row["pcb"] == row["pads"])
        or any(
            net != target
            for ref, nets in state["trace"].items()
            if ref != pin
            for net in nets.values()
        )
    ):
        return rejected
    return {
        "status": "proposed",
        "edit": edit,
        "reason": "已核对接口、串联电阻、滤波电容及三路端点，等待人工确认。",
    }
