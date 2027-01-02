"""Bounded compilers for complete requests. No model text reaches the CAD bridge."""

import re
from hashlib import sha256
from unicodedata import normalize

from . import requirements, signal_bank
from . import workflow as wf
from .blocks import SIGNAL_HEADERS
from .circuit import Circuit
from .eda.client import write
from .fanout import Fanout, propose_fanout
from .panel import ACTIONS, Panel, propose
from .signal_chain import STAGES, Chain

TITLES = {
    "interface": signal_bank.TITLE,
    "circuit": "自定义电路",
    "keys": "按键输入板",
    "bus": "I²C 扩展板",
    "chain": "无源信号链",
}
# The electrical assumptions are shown before accepting a bus plan.
PORTS = {"显示屏": (60, 40), "环境传感器": (68, 10), "光照传感器": (35, 5)}
PREFIX = r"^(?:我想要|我想|我需要|我要|帮我|请)?(?:制作|做|设计|画|生成|改成|改为)?(?:一个|一块|一款|个|块)?"


def decode(text):
    """Consume the entire sentence. No substring match may waive extra requirements."""
    s = re.sub(r"\s+", "", normalize("NFKC", text)).strip("。.！!")
    s = re.sub(PREFIX, "", s, count=1)
    try:
        panel = Panel.parse(s)
        return "keys", panel.record()
    except ValueError:
        pass
    m = re.fullmatch(
        rf"({requirements.QUANTITY})(?:个|颗|枚)?(?:按键|按钮|键)(?:的)?(?:桌面)?(?:快捷键盘|快捷键板|控制台|输入板|按键板|键盘)?[,：:]?(?:从左到右|左起|依次)(?:依次)?(?:是|为|:)?(.+)",
        s,
    )
    if m:
        keys = re.split("[、,和与]", m[2])
        if (
            len(keys) == requirements.number(m[1])
            and len(keys) in SIGNAL_HEADERS
            and len(set(keys)) == len(keys)
            and all(k in ACTIONS for k in keys)
        ):
            canonical = str(len(keys)) + "键控制台，从左到右是" + "、".join(keys)
            return "keys", Panel.parse(canonical).record()
    m = re.fullmatch(
        rf"(?:(?=[^,]*I2C)(?:I2C)?({requirements.QUANTITY}|双)(?:个)?(?:口|路)(?:I2C)?(?:无源)?(?:扩展板|转接板|分线板)|I2C(?:无源)?(?:扩展板|分线板))[,：:]?(?:用于|用来)?(?:接上|连接|接|带)(.+)",
        s,
        re.IGNORECASE,
    )
    if m:
        roles = re.split("[、,和与及]", m[2])
        count = requirements.number(m[1].replace("双", "2")) if m[1] else len(roles)
        if (
            count >= 2
            and len(roles) == count
            and len(set(roles)) == count
            and all(r in PORTS for r in roles)
        ):
            return "bus", Fanout.parse(
                {
                    "schema": "i2c.fanout/1",
                    "host": {"mv": 3300, "pullups": "host", "budget_ma": 100},
                    "ports": [
                        {
                            "role": r,
                            "mv": 3300,
                            "address": PORTS[r][0],
                            "peak_ma": PORTS[r][1],
                        }
                        for r in roles
                    ],
                }
            ).record()
    m = re.fullmatch(
        r"(?:无源)?(?:信号链[:：,])?(?:先)?((?:(?:RC)?(?:高通|低通|分压)(?:滤波)?)(?:(?:,?再|,?然后|→|接|串联)(?:RC)?(?:高通|低通|分压)(?:滤波)?)*)(?:的)?(?:无源)?(?:信号调理板|滤波器|滤波板|电路板|电路|信号链|小板|板|器)?",
        s,
        re.IGNORECASE,
    )
    if m:
        try:
            return "chain", Chain.parse(
                {
                    "schema": "passive.chain/1",
                    "stages": re.findall("高通|低通|分压", m[1]),
                }
            ).record()
        except ValueError:
            # Keep the full requirement for the general design path.
            return None
    return None


def adjust(text, kind, source):
    """Apply one unambiguous edit, then compile the entire resulting specification."""
    if (
        kind not in ("keys", "chain", "bus")
        or not isinstance(source, dict)
        or not isinstance(source.get("id"), str)
        or not source["id"].startswith(kind + "-")
        or not isinstance(source.get("version"), str)
        or not source["version"]
        or not isinstance(source.get("functions"), list)
    ):
        return None
    values = list(source["functions"])
    vocabulary, unit = {
        "keys": (ACTIONS, r"(?:个)?(?:按键|按钮|键)"),
        "bus": (PORTS, r"(?:个)?(?:外设|模块|端口|接口)"),
        "chain": (STAGES, r"级"),
    }[kind]
    if not values or any(not isinstance(v, str) or v not in vocabulary for v in values):
        return None

    def compile_values():
        # Reuse the original count, uniqueness, role and electrical constraints.
        if kind == "keys":
            request = f"{len(values)}键控制台，从左到右是" + "、".join(values)
        elif kind == "bus":
            request = f"{len(values)}口I2C扩展板，接" + "、".join(values)
        else:
            request = "→".join(values)
        return decode(request)

    if not compile_values():
        return None
    name = "(?:" + "|".join(map(re.escape, vocabulary)) + ")"
    ordinal = rf"第{requirements.QUANTITY}"
    target = rf"(?:{name}|{ordinal}{unit})"
    first = rf"(?:{target}|{ordinal}个?)"
    command = re.sub(r"\s+", "", normalize("NFKC", text)).strip("。.!")
    command = re.sub(r"^(?:请)?(?:帮我|我想)?(?:把|将)?", "", command)
    command = re.sub(r"[,;](?:其他|其它|其余)(?:都)?(?:保持)?不变$", "", command)

    def index(label):
        if label.startswith("第"):
            match = re.match(requirements.QUANTITY, label[1:])
            if not match:
                return None
            i = requirements.number(match[0]) - 1
            return i if 0 <= i < len(values) else None
        return values.index(label) if values.count(label) == 1 else None

    swap = r"(?:对调|调换|交换|互换)"
    if pair := re.fullmatch(
        rf"{swap}(?:一下)?({first})[和与跟、]({target})(?:的?(?:位置|顺序))?", command
    ) or re.fullmatch(
        rf"({first})[和与跟、]({target})(?:的?位置)?{swap}(?:一下|位置|顺序)?", command
    ):
        i, j = map(index, pair.groups())
        if i is None or j is None:
            return None
        values[i], values[j] = values[j], values[i]
    elif replace := re.fullmatch(
        rf"({target})(?:改成|改为|换成|换为|替换为)({name})", command
    ):
        i = index(replace[1])
        if i is None:
            return None
        values[i] = replace[2]
    elif remove := re.fullmatch(rf"(?:去掉|删掉|删除|移除)({target})", command):
        i = index(remove[1])
        if i is None:
            return None
        values.pop(i)
    elif add := re.fullmatch(
        rf"(?:在?(最前面?|开头|最后面?|末尾))?(?:再)?(?:加上?|增加|添加|新增)(?:一[个级])?({name})",
        command,
    ):
        values.insert(
            0 if add[1] in ("最前", "最前面", "开头") else len(values), add[2]
        )
    else:
        return None
    return compile_values()


def compile_design(kind, spec):
    if kind == "interface":
        bank = signal_bank.SignalBank.parse(spec)
        return bank.record, bank.propose(), *bank.summary()
    if kind == "circuit":
        circuit = Circuit.parse(spec)
        return circuit.record, circuit.propose(), *circuit.summary()
    if kind == "keys":
        p = Panel.parse(spec["text"])
        lines = [f"SW{i} · {k} → J1.{i + 2}" for i, k in enumerate(p.keys, 1)]
        notes = [
            "J1 前两脚为 3.3 V、GND，按下输出低电平。",
            "只画输入子板。需另接主控并编写固件，不能直接插电脑。",
        ]
        return p.record(), propose(p), list(p.keys), lines, notes
    if kind == "bus":
        f = Fanout.parse(spec)
        lines = [
            f"J{i} · {p.role} · 0x{p.address:02X} · {p.peak_ma} mA"
            for i, p in enumerate(f.ports, 2)
        ]
        notes = [
            "无源并联，外设另购。假定主控提供 3.3 V、100 mA 和总线上拉。",
            "各口顺序为电源、地、SCL、SDA。请先核实外设的地址、峰值电流和线序。",
        ]
        return f.record(), propose_fanout(f), [p.role for p in f.ports], lines, notes
    if kind == "chain":
        chain = Chain.parse(spec)
        lines = [f"{i} · {k}：{STAGES[k][3]}" for i, k in enumerate(chain.stages, 1)]
        notes = [
            "J1：1 输入，2、3 接地，4 输出。仅供低压小信号实验。",
            "各级无缓冲，负载会影响分压比和频响。未做仿真或实测。",
        ]
        return chain.record(), chain.propose(), list(chain.stages), lines, notes
    raise ValueError("未知设计类型。")


def card_for(text, kind, spec, source=None, *, context=None):
    record, design, steps, lines, notes = compile_design(kind, spec)
    if record != spec or (
        record["description"] != text
        if kind in ("circuit", "interface")
        else (decode(text) or adjust(text, kind, source)) != (kind, record)
    ):
        raise ValueError("原始描述和电路规格不符。")
    p = {
        "title": TITLES[kind],
        "functions": steps,
        "details": lines,
        "notes": notes,
        "board_mm": design["board_mm"],
        "parts": len(design["parts"]),
        "layers": 2,
    }
    card = {
        "state": "confirm",
        "kind": kind,
        "description": text,
        "source": source,
        "spec": spec,
        "proposal": p,
        "design_sha256": wf.fingerprint(record, design),
        "message": "先核对顺序、外接条件和范围。确认后将绘制独立工程。",
    }
    if kind == "circuit":
        card["message"] = (
            "已检查端口与网络，请核对每条连接和未验证条件。确认后才会创建独立工程。"
        )
    if context is not None:
        if (
            kind != "interface"
            or source is not None
            or not isinstance(context, dict)
            or context.get("description") != text
            or not context.get("architecture")
        ):
            raise ValueError("子板与整机草案的需求不一致。")
        # Signed, but never part of the electrical spec passed to the CAD writer.
        card["context"] = context
    return {**card, "approval": wf.fingerprint(card)}


def validate(card):
    expected = card_for(
        card["description"],
        card["kind"],
        card["spec"],
        card["source"],
        context=card.get("context"),
    )
    if wf.fingerprint(card) != wf.fingerprint(expected):
        raise ValueError("设计已变化。")


def _receipt(root, card):
    path = root / "core"
    return {
        "approval": card["approval"],
        "manifest": wf.fingerprint(wf.read(path / "manifest.json")),
        "images": {
            n: sha256((path / "execution" / n).read_bytes()).hexdigest()
            for n in ("schematic.png", "layout.png")
        },
    }


def status(root):
    if (root / "failed.json").is_file():
        return {
            "state": "failed",
            "message": "连接或规则检查未通过，请保留工程目录并检查报告。",
        }
    if not (root / "complete.json").is_file():
        return {
            "state": "interrupted",
            "message": "缺少完整的工程核验记录，请检查工程目录，不要重复提交。",
        }
    try:
        card = wf.read(root / "decision.json")
        validate(card)
        if not root.name.startswith(card["kind"] + "-"):
            raise ValueError("工程类型不符。")
        receipt = wf.read(root / "complete.json")
        report = wf.audit(root / "core")
        if (
            sorted(wf.read(root / "core/execution/observe.json")["enabled"]) != [1, 2]
            or receipt != _receipt(root, card)
            or report["request_sha256"] != card["design_sha256"]
            or report["status"] not in ("review", "pass")
        ):
            raise ValueError("工程核验不符。")
        return {
            **{k: card[k] for k in ("description", "kind", "proposal", "source")},
            "version": wf.fingerprint(receipt),
            "state": "review",
            "revision": bool(card["source"]),
            "production_ready": False,
            **({"can_resume": True} if "context" in card else {}),
            "message": "已独立重开核对。尚未验证实际功能，不可直接下单。",
            "pending": report["not_verified"]
            + [f"原理图警告：{w['rule']}（{w['count']}）" for w in report["warnings"]],
        }
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        return {
            "state": "failed",
            "message": "原始方案、重开证据或检查结果不符。请检查工程目录。",
        }


def parent(path):
    saved = status(path)
    if saved["state"] != "review":
        raise ValueError("无法核验原工程。")
    return {
        "id": path.name,
        "version": saved["version"],
        "functions": saved["proposal"]["functions"],
    }


def create(root, card, *, approval, progress, base):
    validate(card)
    if card["approval"] != approval or card["source"] != (
        parent(base) if base else None
    ):
        raise ValueError("确认已失效。")
    root.mkdir(exist_ok=False)
    write(root / "decision.json", card)
    path = root / "core"
    kind, spec = card["kind"], card["spec"]
    if kind == "keys":
        _, _, token = wf.plan(path, spec["text"])
    elif kind == "interface":
        _, _, token = wf.plan_interface(path, spec)
    elif kind == "circuit":
        _, _, token = wf.plan_circuit(path, spec)
    else:
        _, _, token = (wf.plan_chain if kind == "chain" else wf.plan_bus)(path, spec)
    if wf.approved(path, token)[2] != card["design_sha256"]:
        raise ValueError("草案与实际计划不一致。")
    progress(
        {
            "state": "building",
            "stage": "design",
            "message": "正在绘制、布线并独立重开工程。",
        }
    )
    result = wf.build(path, token)
    if result["status"] not in ("review", "pass"):
        write(root / "failed.json", {"status": result["status"]})
        return {
            "state": "failed",
            "message": "实体连接或规则检查未通过，请查看检查报告。",
        }
    if base and card["source"] != parent(base):
        raise ValueError("旧版本有变化。")
    write(root / "complete.json", _receipt(root, card))
    return status(root)


def materials(design):
    groups = {}
    for part in design["parts"]:
        item = groups.setdefault(
            part["code"],
            {
                "model": part["mpn"],
                "footprint": part["package"],
                "code": part["code"],
                "value": {
                    "C25804": "10 kΩ",
                    "C21190": "1 kΩ",
                    "C14663": "100 nF",
                    "C318818": "轻触按键",
                }.get(part["code"], part["mpn"]),
                "refs": [],
            },
        )
        item["refs"].append(part["ref"])
    return list(groups.values())
