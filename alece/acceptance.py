"""Turn explicit user constraints into executable tests of the compiled graph.

This module knows neither the generator's descriptions nor the model's review.
Only absolute quantities and the limited ideal DC model have authority here.
"""

import re
from copy import deepcopy
from itertools import combinations

from . import wiring_requirements
from .circuit import RAILS, Circuit, pin, require
from .operating_point import voltage
from .requirements import GRAPH_COUNTS, claims, negated, user_clauses

LEVEL = r"(?:按钮|按键)?(?:时|后)?(?:均|都|为|应|要|输出|变为|是|拉到|变成|保持|接|呈|\s){0,8}(低|高)电平"
PRESSED = r"(?<!未)(?<!没)(?:按下|按住|按压)" + LEVEL
RELEASED = r"(?:未按下|松开|放开|释放)" + LEVEL
ACTIVE = r"([低高])(?:电平)?有效|有效([低高])电平"


def _polarity(text):
    # An explicit "each button" statement still applies when another sentence
    # names connector pins. Never project a level scoped to one switch onto all.
    if re.search(r"每(?:个|颗)?(?:按键|按钮|键)", text):
        # Connector lists can contain “分别” or “第 1 脚”. A pin label does
        # not change the scope of a separate statement about all buttons.
        text = "，".join(
            part
            for part in user_clauses(text)
            if not re.search(r"(?:J|SW|KEY)\s*\d+|第\s*\d+\s*脚", part, re.IGNORECASE)
            or re.search(
                r"有效|电平|按下|按住|松开|未按|释放|改为|改成|改用|换成", part
            )
        )
    if re.search(
        r"改为|改成|改用|换成|其中|分别|左键|右键|第[一二三四五六七八九十\d]|(?:SW|KEY|按键|按钮)\s*[1-9]",
        text,
        re.IGNORECASE,
    ):
        return None
    levels, released = set(), set()
    for part in user_clauses(text):
        if re.search(r"不要|不应|不是|不能|不允许|或者", part):
            continue
        for pattern in (PRESSED, ACTIVE, RELEASED):
            for m in re.finditer(pattern, part):
                if not negated(part[: m.start()]):
                    target = released if pattern == RELEASED else levels
                    target.add(next(x for x in m.groups() if x))
    if len(levels) == 1:
        require(
            not (levels & released), "按下与松开的要求是同一电平，请先核对按键行为。"
        )
        return 0 if "低" in levels else 3.3
    return None


def _named_levels(text):
    """Keep an explicit level local to the named switch, even for mixed polarities."""
    levels = {}
    for clause in user_clauses(text):
        if re.search(r"不要|禁止|不能|不应|改为|改成|或者|分别", clause):
            continue
        if match := re.fullmatch(
            r"(?:其中)?\s*SW\s*([1-9]\d*)\s*(?:的)?\s*(.*)", clause, re.IGNORECASE
        ):
            i, condition = int(match[1]), match[2]
            if re.search(r"SW\s*\d+", condition, re.IGNORECASE):
                continue
            for pattern in (PRESSED, ACTIVE, RELEASED):
                for level in re.finditer(pattern, condition):
                    if negated(condition[: level.start()]):
                        continue
                    high = "高" in level.groups()
                    pressed = 3.3 if high != (pattern == RELEASED) else 0
                    require(
                        levels.setdefault(i, pressed) == pressed,
                        f"SW{i} 按下与松开的电平要求冲突。",
                    )
    return levels


def _count_pins(text, switches, pins):
    notes = []
    for fact in claims(text):
        if fact.kind == "avoid" and fact.label == "按钮":
            require(not switches, "原话排除了按键，但图中仍有机械按键。")
        if fact.kind == "action" and fact.label == "按压":
            require(switches, "原话要求按压操作，但图中没有按键。")
        if fact.kind != "count" or fact.label not in GRAPH_COUNTS:
            continue
        if fact.label == "按钮":
            n = len(switches)
        else:
            role = "IN" if fact.label == "输入" else "OUT"
            ports = [net for direction, net in pins if direction == role]
            n = len(ports)
            if "独立" in fact.quote:
                require(
                    len(set(ports)) == n,
                    f"{fact.label}要求独立，但排针上有共用信号的脚。",
                )
        require(
            n == fact.value, f"原话要求{fact.value}个{fact.label}，实际接线为{n}个。"
        )
        notes.append(f"{fact.label}数量：{n}")
    return notes


def _switch_states(graph, switches, active, named):
    """Each contact must affect one unique output and no other, even in chords."""
    released = voltage(graph, [])
    require(len(released) == len(switches), "独立按键数和独立输出数不同。")
    require(all(i <= len(switches) for i in named), "指定的开关位号不存在。")
    mapping = {}
    for i, sw in enumerate(switches, 1):
        on = voltage(graph, [], closed=sw)
        changed = [n for n in released if on[n] != released[n]]
        require(
            len(changed) == 1,
            f"单按 SW{i} 改变了 {len(changed)} 路输出，应只改变一路。",
        )
        n = changed[0]
        require(n not in mapping, f"SW{i} 与其他键共同改变了 {n}，不是独立输出。")
        target = named.get(i, active)
        if target is not None:
            require(
                on[n] == target and released[n] == 3.3 - target,
                f"SW{i} 的 {n} 松开为 {released[n]:g} V、按下为 {on[n]:g} V，按下应为 {target:g} V。",
            )
        mapping[n] = (i, on[n])
    for size in range(2, len(switches) + 1):
        for indexes in combinations(range(1, len(switches) + 1), size):
            levels = voltage(graph, [], closed=[switches[i - 1] for i in indexes])
            for n, (i, pressed) in mapping.items():
                expected = pressed if i in indexes else released[n]
                require(
                    levels[n] == expected,
                    f"同时按键 {indexes} 时 {n} 为 {levels[n]:g} V，应为 {expected:g} V。",
                )
    polarity = "" if active is None else f"，按下为 {active:g} V"
    return (
        mapping,
        f"{len(switches)} 个按键的 {2 ** len(switches)} 种组合逐一试算，每键只改变自己的输出{polarity}。",
    )


def _orient(graph, active):
    """The only local edit allowed: swap rails on isolated SW + pull pairs.

    No added parts, renamed nets, changed ports or cross-net edits. Reject the
    *whole* transform on other topologies, even if a subgraph looks repairable.
    """
    candidate = deepcopy(graph)
    outputs = [
        t[4:] for h in graph["headers"] for t in h["pins"] if t.startswith("OUT:")
    ]
    items = candidate["components"]
    if len(items) != 2 * len(outputs) or len(set(outputs)) != len(outputs):
        return None
    contact = "GND" if active == 0 else "V33"
    for n in outputs:
        pair = [c for c in items if n in (c["a"], c["b"])]
        if len(pair) != 2 or sorted(c["kind"] for c in pair) not in (
            ["R10K", "SW"],
            ["R1K", "SW"],
        ):
            return None
        if {c[side] for c in pair for side in ("a", "b")} != RAILS | {n}:
            return None
        for c in pair:
            side = "a" if c["b"] == n else "b"
            c[side] = (
                contact if c["kind"] == "SW" else ("V33" if active == 0 else "GND")
            )
    return candidate if candidate != graph else None


def check(circuit, *, allow_repair=False):
    """Return only an independently revalidated circuit and transient evidence."""
    text, graph = circuit.record["description"], circuit.graph
    pins = [pin(t) for h in graph["headers"] for t in h["pins"]]
    switches = [c for c in graph["components"] if c["kind"] == "SW"]
    notes = _count_pins(text, switches, pins)
    active = _polarity(text)
    named = _named_levels(text)
    independent = re.search(
        r"独立(?:的)?(?:机械|实体|常开)?(?:按键|按钮)|(?:按键|按钮).{0,5}(?:独立|互不影响|互不干扰)|每(?:个|颗)?键.{0,5}一路",
        text,
    )
    if not (
        independent
        or named
        or wiring_requirements.needed(text)
        or (len(switches) == 1 and active is not None)
    ):
        return circuit, notes
    require(switches, "需要独立按键，但图中没有按键。")
    require(
        not any(role == "IN" for role, _ in pins),
        "混合外部驱动信号的按键暂不能验证独立性，需要单独核对。",
    )
    require(len(switches) <= 5, "超过五键的组合试算范围，需单独复核。")
    try:
        mapping, result = _switch_states(graph, switches, active, named)
    except ValueError:
        # Never rewrite an explicit connection, a revision, or a mixed network.
        if (
            not allow_repair
            or named
            or active is None
            or re.search(
                r"上拉|下拉|接|连|到地|至地|GND|V33|[JR]\d|并联|串联|补充",
                text,
                re.IGNORECASE,
            )
        ):
            raise
        candidate = _orient(graph, active)
        if candidate is None:
            raise
        repaired, proof = check(Circuit.from_graph(text, candidate))
        return repaired, ["已在本地纠正按键和电阻的供电方向，排针顺序不变。", *proof]
    return circuit, [*notes, result, *wiring_requirements.verify(text, graph, mapping)]
