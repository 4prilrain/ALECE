"""Product-independent electrical graph. No footprints, coordinates or code from the model."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from unicodedata import normalize

from .blocks import PARTS, PIN_HEADERS, part
from .intent import clean
from .sheet import A4_FRAME, inside, region_error, text_box

SCHEMA = "alece.circuit/1"
# BOM roles and electrical terminal identifiers, not product recipes.
DEVICES = {
    "R1K": ("series", "R", "1", "2", "1 kΩ"),
    "R10K": ("pull", "R", "1", "2", "10 kΩ"),
    "C100N": ("cap", "C", "1", "2", "100 nF"),
    "SW": ("switch", "SW", "A", "B", "常开按键"),
}
RAILS = {"GND", "V33"}


def _header_slot(i):
    y = 655 - 180 * i
    return 965, y, [810, y - 78, 1120, y + 88]


def _component_slot(i):
    row, col = divmod(i, 2)
    y = 680 - 110 * row
    return 220 + 385 * col, y, [45 + 385 * col, y - 40, 413 + 385 * col, y + 58]


def _check_space(items, slot, name):
    for i in range(len(items)):
        reason = region_error(slot(i)[2], A4_FRAME)
        if reason:
            raise ValueError(
                f"无源单页版式的第 {i + 1} 个{name}{reason}。请使用通用逐脚设计分页。"
            )


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fields(obj, *keys):
    require(
        type(obj) is dict and obj.keys() == set(keys),
        "字段必须且只能为 " + ", ".join(keys),
    )


def net(value):
    require(
        isinstance(value, str) and re.fullmatch("[A-Z][A-Z0-9_]*", value),
        "网络名须以大写字母开头，只能含大写字母、数字或下划线。",
    )
    require(
        not re.fullmatch(r"(?:VCC|VDD|VSS|VIN|[0-9]*V[0-9]+|POWER|NC|AGND|DGND)", value)
        or value == "V33",
        "电源、地只能使用 V33 和 GND，信号不得冒充电源或空脚。",
    )
    return value


def pin(token):
    require(isinstance(token, str), "排针每脚必须是字符串。")
    if token in RAILS:
        return token, token
    role, _, label = token.partition(":")
    require(
        role in ("IN", "OUT") and net(label) not in RAILS,
        "排针每脚须为 IN:信号、OUT:信号、GND 或 V33。",
    )
    return role, label


def reachable(start, links, stop=()):
    visited = set()
    pending = [start]
    while pending:
        node = pending.pop()
        if node not in visited:
            visited.add(node)
            if node not in stop:
                pending.extend(links[node] - visited)
    return visited


def validate_graph(graph):
    fields(graph, "domain_mv", "headers", "components")
    require(
        type(graph["domain_mv"]) is int and graph["domain_mv"] == 3300,
        "只能使用外部 0–3.3 V 共地小信号，不能转换电源域。",
    )
    headers, items = graph["headers"], graph["components"]
    require(isinstance(headers, list) and headers, "至少需要一个明确排针。")
    require(isinstance(items, list), "双端元件应为列表。")
    _check_space(headers, _header_slot, "排针")
    _check_space(items, _component_slot, "双端元件")
    counts = Counter()
    sources = set()
    outputs = set()
    external = set()
    for head in headers:
        fields(head, "pins")
        require(
            type(head["pins"]) is list and len(head["pins"]) in PIN_HEADERS,
            "排针脚数与已核对的型号不匹配，请选择 "
            + "、".join(map(str, sorted(PIN_HEADERS)))
            + " 脚。",
        )
        for token in head["pins"]:
            role, name = pin(token)
            if role == "IN":
                require(name not in sources, "同一网络不能有多个外部驱动源：" + name)
                sources.add(name)
            if role == "OUT":
                outputs.add(name)
            counts[name] += 1
            external.add(name)
    require("GND" in external, "请提供公共地引脚。")
    require(counts["V33"] <= 1, "仅支持一个 3.3 V 电源输入。")
    require(outputs, "至少需要一个对外高阻负载输出。")
    links = defaultdict(set)
    dc = defaultdict(set)
    contacts = defaultdict(set)
    switches = []
    for i, item in enumerate(items, 1):
        fields(item, "kind", "a", "b")
        kind = item["kind"]
        a, b = net(item["a"]), net(item["b"])
        require(isinstance(kind, str) and kind in DEVICES, "器件超出已核对目录。")
        require(a != b, f"第 {i} 个器件两端短接：{a}")
        counts.update([a, b])
        links[a].add(b)
        links[b].add(a)
        if kind == "SW":
            switches.append((a, b))
            contacts[a].add(b)
            contacts[b].add(a)
        elif kind != "C100N":
            dc[a].add(b)
            dc[b].add(a)
    require("V33" not in counts or "V33" in external, "缺少 V33 外部供电。")
    for n, c in counts.items():
        # A single ground pin on a pure pass-through board would be an unconnected pad too.
        require(c >= 2, "端点悬空：" + n)
    drivers = sources | (external & RAILS)
    for n in drivers:
        require(
            len(reachable(n, contacts) & drivers) == 1,
            "按键同时按下会短接电源、地或信号驱动：" + n,
        )
    for n in counts.keys() - RAILS:
        require(
            reachable(n, links, RAILS) & (external - RAILS),
            "存在与外部信号隔离的支路：" + n,
        )
        require(reachable(n, dc) & drivers, "存在无直流偏置的悬浮节点：" + n)
    # A path through common ground/power is not a signal path. Verify both states of switches.
    for n in outputs:
        path = reachable(n, links, RAILS)
        require(
            path & sources
            or (
                any(a in path - RAILS or b in path - RAILS for a, b in switches)
                and RAILS <= path
            ),
            "输出找不到输入或有效按键激励：" + n,
        )
    for n in sources:
        require(reachable(n, links, RAILS) & outputs, "输入未连接到任何输出：" + n)
    return graph


def check_ratings(text, graph):
    """Fail closed on explicit out-of-range quantities, even if both model calls agree.

    This is a conservative veto, not an attempt to infer an entire circuit from text.
    The independent review is still needed for qualifiers, counts and topology.
    """
    values = {c["kind"] for c in graph["components"]}
    for raw, unit in re.findall(
        r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*(kΩ|MΩ|Ω|千欧(?:姆)?|欧(?:姆)?|[pnuμm]?F|[mM]?V|伏(?:特)?)(?![A-Za-z0-9])",
        normalize("NFKC", text),
        flags=re.IGNORECASE,
    ):
        number = Decimal(raw)
        u = unit.lower()
        if u in ("v", "mv", "伏", "伏特"):
            require(
                number <= (3300 if u == "mv" else Decimal("3.3")),
                "要求中出现高于 3.3 V 的电压，不能按本板的供电域绘制。",
            )
        elif u.endswith("f"):
            factors = {
                "pf": "0.001",
                "nf": "1",
                "uf": "1000",
                "μf": "1000",
                "mf": "1000000",
                "f": "1000000000",
            }
            require(
                number * Decimal(factors[u]) == 100 and "C100N" in values,
                "要求的电容量未被电路覆盖。",
            )
        else:
            ohms = number * (
                1000
                if u.startswith(("k", "千"))
                else 1000000
                if u.startswith("m")
                else 1
            )
            require(
                {1000: "R1K", 10000: "R10K"}.get(ohms) in values,
                "要求的电阻值未被电路覆盖。",
            )


@dataclass(frozen=True)
class Circuit:
    record: dict

    @classmethod
    def parse(cls, spec):
        fields(spec, "schema", "description", "graph")
        require(
            spec["schema"] == SCHEMA
            and clean(spec["description"]) == spec["description"],
            "电路版本或需求不符。",
        )
        validate_graph(spec["graph"])
        check_ratings(spec["description"], spec["graph"])
        return cls(spec)

    @classmethod
    def from_graph(cls, text, graph):
        return cls.parse({"schema": SCHEMA, "description": text, "graph": graph})

    @property
    def graph(self):
        return self.record["graph"]

    def summary(self):
        labels = {"IN": "输入", "OUT": "输出", "GND": "地", "V33": "3.3 V 电源"}
        rows = []
        chips = []
        for i, h in enumerate(self.graph["headers"], 1):
            pins = []
            for j, t in enumerate(h["pins"], 1):
                role, n = pin(t)
                pins.append(
                    f"{j} {labels[role]}" + (" " + n if role not in RAILS else "")
                )
            rows.append(f"J{i} · " + " / ".join(pins))
            chips.append(f"J{i} · {len(pins)}P")
        seq = Counter()
        for item in self.graph["components"]:
            _, prefix, _, _, value = DEVICES[item["kind"]]
            seq[prefix] += 1
            rows.append(f"{prefix}{seq[prefix]} · {value} · {item['a']} ↔ {item['b']}")
        chips.extend(
            f"{name} × {n}"
            for name, n in Counter(
                DEVICES[c["kind"]][4] for c in self.graph["components"]
            ).items()
        )
        return (
            chips,
            rows,
            [
                "外部共地、0–3.3 V 小信号，输出只接高阻输入。排针按脚号列出，同名网络直接相连。",
                "请逐项确认接口、分支和元件值。未做负载、频响、按键时序或实物验证，不可直接下单。",
            ],
        )

    def propose(self):
        graph = validate_graph(self.graph)
        heads = graph["headers"]
        items = graph["components"]
        width = max(48, len(heads) * 23 + 10, (len(items) + 1) // 2 * 12 + 12)
        parts = []
        sections = []
        texts = [[45, 769, 15, "ALECE   /   SIGNAL NETWORK     +3.3 V MAX"]]

        def place(ref, role, pins, pcb, box, title, x, y):
            sections.append({"refs": [ref], "title": title, "box": box})
            texts.append([box[0] + 13, box[3] - 23, 10, title])
            p = part(ref, role, title, [x, y], pcb, pins)
            p["extent"] = [138, 48] if ref.startswith("J") else [118, 34]
            parts.append(p)

        for i, h in enumerate(heads):
            pins = {str(j): pin(t)[1] for j, t in enumerate(h["pins"], 1)}
            x, y, box = _header_slot(i)
            ref = f"J{i + 1}"
            place(
                ref,
                PIN_HEADERS[len(pins)],
                pins,
                [round(width * (i + 1) / (len(heads) + 1), 2), 26, 0],
                box,
                ref + "  /  EXTERNAL  " + str(len(pins)) + "P",
                x,
                y,
            )
        seq = Counter()
        # Cluster by shared signal endpoint, not by product name or list position.
        remaining = list(enumerate(items))
        ordered = []
        frontier = set()
        while remaining:
            choice = max(
                remaining,
                key=lambda row: len(({row[1]["a"], row[1]["b"]} - RAILS) & frontier),
            )
            remaining.remove(choice)
            ordered.append(choice[0])
            frontier = {choice[1]["a"], choice[1]["b"]} - RAILS
        for i, c in enumerate(items):
            slot = ordered.index(i)
            row, col = divmod(slot, 2)
            role, prefix, a, b, _ = DEVICES[c["kind"]]
            seq[prefix] += 1
            ref = f"{prefix}{seq[prefix]}"
            x, y, box = _component_slot(slot)
            px = round(width * (row + 1) / (((len(items) + 1) // 2) + 1), 2)
            py = 9 + 8 * col
            # The wire labels and pin contract always carry both complete names.
            # Omit the redundant copy in the heading if it would leave its box.
            heading = ref + "  /  " + c["kind"]
            title = heading + "    " + c["a"] + "  -  " + c["b"]
            if not inside(text_box(box[0] + 13, box[3] - 23, 10, title), box, 3):
                title = heading
            place(
                ref,
                role,
                {a: c["a"], b: c["b"]},
                [px, py, 0],
                box,
                title,
                x,
                y,
            )
        return {
            "module": SCHEMA,
            "parts": parts,
            "board_mm": [width, 34],
            "sheet": {"sections": sections, "texts": texts},
        }


def inspect_circuit(circuit, design, identity, observed):
    """Derive electrical expectations directly from the approved graph, not the writer's parts."""
    from .verify import _inspect

    expected = {}
    catalog = {}
    counts = Counter()
    for i, h in enumerate(circuit.graph["headers"], 1):
        ref = "J" + str(i)
        catalog[ref] = PARTS[PIN_HEADERS[len(h["pins"])]]
        for j, token in enumerate(h["pins"], 1):
            expected[f"{ref}.{j}"] = token.split(":")[-1]
    for c in circuit.graph["components"]:
        role = {"R1K": "series", "R10K": "pull", "C100N": "cap", "SW": "switch"}[
            c["kind"]
        ]
        stem = {"series": "R", "pull": "R", "cap": "C", "switch": "SW"}[role]
        counts[stem] += 1
        ref = stem + str(counts[stem])
        catalog[ref] = PARTS[role]
        left, right = ("A", "B") if stem == "SW" else ("1", "2")
        expected[ref + "." + left] = c["a"]
        expected[ref + "." + right] = c["b"]
    positions = {p["ref"]: p["pcb_mm"] for p in design["parts"]}
    result = _inspect(
        expected,
        catalog,
        positions,
        design["board_mm"][0],
        identity,
        observed,
        ["需求与电气性能", "实际源阻抗、负载及接口兼容性", "打样与生产放行"],
    )
    if sorted(observed.get("enabled", [])) != [1, 2]:
        result["errors"].append({"source": "layers", "object": "双层配置不符"})
        result["status"] = "fail"
    if result["status"] == "pass":
        result["status"] = "review"
    return result
