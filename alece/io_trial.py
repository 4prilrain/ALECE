"""Read-only button/indicator studies. Pin numbering always starts at pin 1.

The model supplies a system plan, not an electrical graph. The counterpart is
entered independently; absence of a counterpart never means compatibility.
"""

import re
from itertools import product
from unicodedata import normalize

from . import active_sheet, architecture, fanout, parts, providers, requirements
from .blocks import PARTS
from .circuit import fields, require
from .io_sheet import connection_notes, topology
from .workflow import fingerprint

LED = ("C2286", "KT-0603R", "0603")
ROLES = {
    "load": "supply",
    "ground": "ground",
    "out_low": "in_low",
    "in_high": "out_high",
    "bus": "bus",
}
HOST = {
    "supply",
    "ground",
    "in_low",
    "in_high",
    "out_low",
    "out_high",
    "unknown",
    "bus",
}


def port(mv, signals):
    return {
        "mv": mv,
        "pins": [
            {"net": net, "role": role}
            for net, role in [("VIO", "load"), ("GND", "ground"), *signals]
        ],
    }


def compare(board, peer):
    """Check an independent peer, not a pinout copied from the proposed board."""
    if peer is None:
        return {
            "state": "pending",
            "issues": ["还没有另一端的接线资料，不能判断能否直插。"],
            "mapping": [],
        }
    fields(peer, "mv", "pins")
    pins = peer["pins"]
    require(
        type(peer["mv"]) is int
        and 0 <= peer["mv"] <= 50000
        and type(pins) is list
        and len(pins) <= 16,
        "请检查电压和脚数。",
    )
    target = {}
    errors = []
    if not peer["mv"] or board["mv"] != peer["mv"]:
        errors.append("供电或信号电平未确认一致，不能直连。")
    for i, pin in enumerate(pins, 1):
        fields(pin, "net", "role")
        net = pin["net"]
        require(
            isinstance(net, str)
            and re.fullmatch("[A-Z0-9_]{1,20}", net)
            and isinstance(pin["role"], str)
            and pin["role"] in HOST,
            "脚位资料无效。",
        )
        if net in target:
            errors.append(f"另一端的 {net} 重复，不能确定脚位。")
        target[net] = (i, pin["role"])
    if len(pins) != len(board["pins"]):
        errors.append("两端脚数不同。")
    mapping = []
    for i, pin in enumerate(board["pins"], 1):
        net = pin["net"]
        if net not in target:
            errors.append(f"另一端缺少 {net}。")
            continue
        j, role = target[net]
        if role != ROLES[pin["role"]]:
            errors.append(f"另一端第 {j} 脚 {net} 的方向、有效电平或供电职责不匹配。")
        mapping.append({"net": net, "local": i, "peer": j})
    if errors:
        return {"state": "blocked", "issues": errors, "mapping": []}
    if any(m["local"] != m["peer"] for m in mapping):
        return {
            "state": "crossed",
            "issues": ["脚序不同，不可按位置直插。请断电，按信号名逐根核对转接线。"],
            "mapping": mapping,
        }
    return {"state": "matched", "issues": [], "mapping": mapping}


def bus_link(wiring):
    """Compare the same physical header definitions used by the two compilers."""
    if not wiring or wiring["state"] != "review":
        return None
    graph = wiring["graph"]
    if "controller" in graph or set(graph["ports"]) != {"SCL", "SDA"}:
        return None
    signals = active_sheet.interfaces(graph)["J1"][1]
    require(signals[:2] == ["VIO", "GND"], "外接端口供电脚序异常。")
    local = port(wiring["settings"]["io_mv"], [(net, "bus") for net in signals[2:]])
    peer = {
        "mv": 3300,
        "pins": [
            {"net": "VIO", "role": "supply"},
            {"net": "GND", "role": "ground"},
            *({"net": net.removeprefix("I2C_"), "role": "bus"} for net in fanout.BUS),
        ],
    }
    return {**compare(local, peer), "order": signals}


def _light_pairs(text):
    """Recognize explicit momentary actions, not toggles or firmware behavior."""
    for part in requirements.clauses(text):
        for phrase in re.split(r"(?=按下|松开|释放|放开)", part):
            match = re.match(r"(按下|松开|释放|放开)(.*)", phrase)
            if not match or re.search("不|延时|闪烁|切换|反转|轮流|交替", phrase):
                continue
            tail = match[2]
            # Bare “就灭” is scoped by the explicit lamp in the other half.
            if not re.search(
                r"灯|LED|点亮|熄灭", tail, re.IGNORECASE
            ) and not re.fullmatch(r"(?:按钮|按键)?[后时就即则便]*(?:亮|灭)", tail):
                continue
            values = set(re.findall("亮|灭", tail))
            if len(values) == 1:
                yield ("按下" if match[1] == "按下" else "松开"), values.pop()


def behavior(facts, plan, keys, lights):
    """Cross-check only relationships explicitly described on both sides.

    Results concern the text of the plan, never the behavior of a real host.
    """
    blocks = [(b["incoming"], b["outgoing"]) for b in plan["blocks"]]
    if keys == lights == 1:
        expected = {}
        for part in facts:
            for event, value in _light_pairs(part):
                if (
                    event in expected
                    and value != expected[event]
                    and not requirements.CHANGE.search(part)
                ):
                    return [
                        {
                            "label": "按下或松开时，灯的要求前后不一致",
                            "state": "conflict",
                        }
                    ]
                expected[event] = value
        if not expected or not any(
            re.search(r"灯|LED", p, re.IGNORECASE) and re.search("亮|灭", p)
            for p in facts
        ):
            return []
        seen = {event: set() for event in expected}
        for incoming, outgoing in blocks:
            # No credit for simply echoing an action in checks or a title.
            for event, value in _light_pairs(outgoing):
                if event in seen:
                    seen[event].add(value)
            if len(re.findall(r"按下|松开|释放|放开", incoming)) == 1 and not re.search(
                "按下|松开|释放|放开", outgoing
            ):
                for event, value in _light_pairs(incoming + outgoing):
                    if event in seen:
                        seen[event].add(value)
        return [
            {
                "label": f"{event} → 灯{value}",
                "state": "conflict"
                if seen[event] - {value}
                else "found"
                if seen[event]
                else "missing",
            }
            for event, value in expected.items()
        ]
    if keys == 2:
        # The pair is unordered unless the user explicitly assigned key numbers.
        # Never infer which wire starts a function merely from mention order.
        for i, part in enumerate(facts):
            if not part.startswith("另") and requirements.allocated_pair(
                facts, i, "按钮"
            ):
                targets = [
                    re.sub(
                        r"^(?:另)?[一1](?:个|颗|枚|只)(?:按钮|按键)?(?:用于|用来|负责)?",
                        "",
                        p,
                    )
                    for p in facts[i : i + 2]
                ]
                if min(map(len, targets)) < 2 or targets[0] == targets[1]:
                    return []
                lines = [
                    a + "；" + b for a, b in blocks if re.search(r"按钮|按键", a + b)
                ]
                return [
                    {
                        "label": f"按键用途：{t}",
                        "state": "found"
                        if any(
                            requirements.positive(re.escape(t), line) for line in lines
                        )
                        else "missing",
                    }
                    for t in targets
                ]
    return []


def offer(card):
    plan = card["architecture"]["plan"]
    text = card["description"]
    provider = card.get("provider")
    if (
        plan["questions"]
        or not (provider in providers.TARGETS or providers.is_profile(provider))
        or architecture.review(text, plan)["blocked"]
    ):
        return None
    facts = list(requirements.user_clauses(text))
    joined = "；".join(normalize("NFKC", p) for p in facts)
    if not any(
        requirements.positive(
            r"(?:已有|现有|外部|板外|外接)(?:的)?(?:控制板|开发板|主控)", part
        )
        for part in facts
    ):
        return None
    if re.search(
        r"(?:不用|无需|不接|不需要|不由|不要)(?:已有|现有|外部|板外|外接)?的?(?:控制板|开发板|主控)|(?:控制板|开发板|主控).{0,4}(?:在板上|装在板上|集成在|不参与|不用|不接)|板载主控",
        joined,
    ):
        return None
    counts = {f.label: f.value for f in requirements.claims(text) if f.kind == "count"}
    if not {"按钮", "指示灯"} <= counts.keys():
        return None
    keys, lights = counts["按钮"], counts["指示灯"]
    if (
        type(keys) is not int
        or type(lights) is not int
        or min(keys, lights) < 1
        or keys + lights > 4
    ):
        return None
    # Require actual I/O in the plan, not a title or acceptance text alone.
    io = [
        p
        for b in plan["blocks"]
        for side in ("incoming", "outgoing")
        for p in requirements.clauses(b[side])
    ]
    for noun in (r"按钮|按键|轻触开关", r"指示灯|LED|小灯|灯珠"):
        if not any(requirements.positive(noun, p) for p in io):
            return None
        if any(
            re.search(
                rf"(?:{noun}).{{0,5}}(?:在板外|在外面|外接|由外部提供)|(?:板外|外接|外置|已有的?)(?!控制板|开发板|主控)(?:的|[一二两三四1-4]|个|只|颗|盏|机械|独立){{0,5}}(?:{noun})",
                p,
                re.IGNORECASE,
            )
            or any(
                requirements.negated(p[: m.start()])
                for m in re.finditer(noun, p, re.IGNORECASE)
            )
            for p in facts
        ):
            return None
    problems = []
    actions = behavior(facts, plan, keys, lights)
    if any(row["state"] == "conflict" for row in actions):
        problems.append("按钮动作与灯的结果前后不符，请核对后重新规划。")
    if not any(requirements.positive("控制板|开发板|主控", p) for p in io):
        problems.append("方案没有说明外接控制板如何参与，请先核对分工。")
    if (
        not re.search(r"读|采集|接收|检测|识别|监测", joined)
        or not re.search(
            r"驱动|点亮|控制(?:灯|指示灯|LED|小灯)|开关灯|控制.{1,4}灯",
            joined,
            re.IGNORECASE,
        )
        or re.search(
            r"不(?:负责|读取|驱动|控制)|仅供电|只供电|只负责供电|灯.{0,4}直接接|直接.{0,5}点亮",
            joined,
        )
    ):
        problems.append("需要明确由外部控制板读取按钮，并独立控制指示灯。")
    if any(
        m[1] not in ("3.3", "3.30", "3.300")
        for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(?:伏|V)", joined, re.IGNORECASE)
    ) or re.search(
        r"市电|交流|高压|电池|USB|升压|降压|\d\s*(?:mV|毫伏)|[五九十二]伏|[五九十二]V|3V3|3[.点]三伏",
        joined,
        re.IGNORECASE,
    ):
        problems.append(
            "目前只试算外部稳压 3.3 V 供电和同电平信号。请核对电源与控制板电平。"
        )
    if re.search(
        r"常闭|自锁|矩阵|RGB|双色|多色|[黄蓝白绿紫]色?(?:的)?(?:指示灯|灯|LED)|灯带|大功率|下拉|按下.{0,6}高电平|(?:灯|LED).{0,8}低电平|低电平.{0,5}(?:亮|有效)|按下.{0,6}(?:为高|输出高)|灌电流|共阳|共阴|恒流|隔离|光耦|触摸|防水|复用|扫描|PWM|GPIO\s*\d|[A-Z]\d{3,}|[正负]极|灯.{0,6}[绿蓝白黄紫]色|串联|并联|脚序|引脚|排针|接插件|电阻|[欧Ω]|\d\s*mA",
        joined,
        re.IGNORECASE,
    ):
        problems.append("原话有专门的接线、器件或驱动要求，不能直接套用这组接法。")
    signals = [(f"KEY{i + 1}", "out_low") for i in range(keys)] + [
        (f"LED{i + 1}", "in_high") for i in range(lights)
    ]
    return {
        "keys": keys,
        "lights": lights,
        "port": port(3300, signals),
        "problems": problems,
        "actions": actions,
    }


def specs(info):
    return [
        PARTS["switch"],
        PARTS["pull"],
        PARTS["series"],
        LED,
        PARTS["header" + str(info["keys"] + info["lights"])],
    ]


def lookup(root, card, info):
    items = [{"mpn": code} for code, _, _ in specs(info)]
    return {
        "owner": fingerprint(card),
        "batches": [parts.lookup(root, items[:4]), parts.lookup(root, items[4:])],
        "peer": None,
    }


def restore(card, record):
    fields(record, "owner", "batches", "peer")
    info = offer(card)
    require(
        info and not info["problems"] and record["owner"] == fingerprint(card),
        "操作板条件已变化。",
    )
    batches = record["batches"]
    require(type(batches) is list and len(batches) == 2, "器件记录不完整。")
    for batch, n in zip(batches, (4, 1), strict=True):
        fields(batch, "run", "library", "rows")
        require(
            isinstance(batch["run"], str)
            and re.fullmatch(r"lookup-\d{8}T\d{6}Z-[a-f0-9]{8}", batch["run"])
            and isinstance(batch["library"], str)
            and batch["library"]
            and type(batch["rows"]) is list
            and len(batch["rows"]) == n,
            "器件记录不完整。",
        )
    require(batches[0]["library"] == batches[1]["library"], "两次检索的器件库不同。")
    rows = batches[0]["rows"] + batches[1]["rows"]
    bom = []
    keys, lights = info["keys"], info["lights"]
    expected = specs(info)
    header_code = expected[-1][0]
    for row, (code, mpn, package), qty in zip(
        rows, expected, (keys, keys, lights, lights, 1), strict=True
    ):
        checked = parts.inspect(row, code, card["architecture"]["budget"])
        if code == LED[0]:
            labels = {"1": "A", "2": "K"}
        elif code == PARTS["switch"][0]:
            labels = {"A": "A", "B": "B"}
        else:
            count = len(info["port"]["pins"]) if code == header_code else 2
            labels = {str(i + 1): str(i + 1) for i in range(count)}
        require(
            checked["status"] == "observed"
            and checked["part"]["mpn"] == mpn
            and checked["part"]["package"] == package
            and dict(checked["pins"]) == labels,
            f"{code} 型号、封装或引脚与预期不同。",
        )
        bom.append(
            {
                "code": code,
                "mpn": mpn,
                "package": package,
                "qty": qty,
                "pads": checked["pad_count"],
            }
        )
    # Model independent contact closures and logic levels at J1 only. No
    # truth table is inferred for firmware, LED brightness or human actions.
    pins = info["port"]["pins"][2:]
    cases = []
    for state in product((0, 1), repeat=len(pins)):
        cases.append(
            {
                "pressed": [
                    p["net"]
                    for p, on in zip(pins[:keys], state[:keys], strict=True)
                    if on
                ],
                "levels": [1 - v for v in state[:keys]] + list(state[keys:]),
                "driven": [
                    p["net"]
                    for p, on in zip(pins[keys:], state[keys:], strict=True)
                    if on
                ],
            }
        )
    components = topology(info, rows)
    return {
        **info,
        "bom": bom,
        "components": components,
        "choices": [
            a["label"].removeprefix("按键用途：")
            for a in info["actions"]
            if a["label"].startswith("按键用途：")
        ],
        "connections": connection_notes(components),
        "cases": cases,
        "pressed_ma": round(3300 / 10000 * keys, 3),
        "drive_bound_ma": round(3300 / 1000 * lights, 3),
        "peer": record["peer"],
        "check": compare(info["port"], record["peer"]),
    }
