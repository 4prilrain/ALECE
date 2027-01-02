"""Distinguish explicit PCB constraints, model proposals and host measurements."""

import math
import re
from itertools import pairwise
from unicodedata import normalize

from . import requirements

MULTILAYER = (4, 6, 8)
UNRESOLVED = 0
SUPPORTED = (2, *MULTILAYER)
_COUNT = r"(?:[0-9]+|[一二三四五六七八九十两]+|双|单|多|two|four|six|eight)"
_SEPARATOR = r"(?:、?(?:乃至|甚至|或者|或是|还是)|[/、至到或~\-–—]|\bor\b|\bto\b)"
_UNIT = r"(?:个?铜?层(?!楼|架|抽屉|板架|菜单|结构体|外壳|屏蔽|绝缘|介质|丝印|滤波)|-?\s*(?:copper\s+)?layers?\b)"
_LAYERS = re.compile(
    rf"(?<![第.0-9一二三四五六七八九十两])"
    rf"((?:{_COUNT}\s*(?:{_UNIT}\s*(?:板|pcb)?)?\s*{_SEPARATOR}\s*)*{_COUNT})\s*{_UNIT}",
    re.IGNORECASE | re.ASCII,
)
_NUMBERS = {
    1: ("单", "一"),
    2: ("双", "两", "二", "two"),
    4: ("四", "four"),
    6: ("六", "six"),
    8: ("八", "eight"),
}
_VALUES = {s: n for n, words in _NUMBERS.items() for s in (str(n), *words)}
_CHANGE = re.compile(
    r"(?:改为|改成|换为|换成|调整为|最终选|确定用|确定为|改用|改到|change to|switch to)\s*(?:pcb\s*)?$"
)
_BOUND_TAIL = r"\s*(?:做成?|采用|使用|用|选|是|为|设为)?\s*$"
_MIN = re.compile(
    r"(?:不[得能可应]?(?:少于|低于)|至少|最少|下限|at least)" + _BOUND_TAIL
)
_MAX = re.compile(
    r"(?:不[得能可应]?(?:超过|高于|多于)|至多|最多|上限|at most|no more than)"
    + _BOUND_TAIL
)
_EXCLUDE = re.compile(
    r"(?:不要|用不上|用不到|不需要|无需|不必|不用|不能|不得|不可|不|不是|而非|除去|排除|避免|不考虑|not|avoid|no)"
    r"\s*(?:做成?|采用|使用|用|选用?|改为|改成)?\s*$"
)
_EXAMPLE = r"(?:(?:例如|比如|譬如|举例)(?:来说|说)?|举个例子|for example)"
_OPTIONAL = re.compile(
    rf"(?:{_EXAMPLE}|不一定|不限于|不局限于|不局限在|并非必须"
    r"|(?:未|无须|无需|不(?:必|用|要|能|应|该|再)?)(?:把层数)?(?:硬性)?"
    r"(?:限定|强制|固定|指定|规定|要求|定死|写死))"
    r"\s*(?:需要|必须)?(?:做成?|采用|使用|选用?|要|用|为|是|在)?\s*$"
)
_OPTIONAL_AFTER = re.compile(
    r"(?:只|仅)?(?:是|作|作为)?(?:举个?|一个|个)?(?:示例|例子|举例)"
    r"|(?:并非|不是|并不|不)(?:硬性要求|必须|强制|一定要)"
)
_RESET = (
    r"(?:取消|撤销|清除)(?:原有|原来|之前的?)?(?:pcb)?层数(?:限制|要求|指定)"
    r"|层数改为(?:自动|模型选择)|改(?:为|用|由)模型(?:决定|选择)层数"
    r"|不再?(?:指定|限定|固定)层数|层数不再(?:指定|限定|固定)"
)


def _layer_clauses(text):
    """Keep comma-separated examples together without joining conflicting demands."""
    for sentence in re.split(requirements.CLAUSE_BREAK, text):
        example = False
        for part in re.split(r"[,，]", sentence):
            clause = normalize("NFKC", part.strip()).lower()
            if not clause:
                continue
            if example and _LAYERS.match(clause):
                clause = "例如 " + clause
            example = bool(re.search(rf"{_EXAMPLE}\s*(?={_COUNT})", clause))
            yield clause


def _constraints(text):
    """Intersect user constraints. Lists and ranges leave a choice for the model."""
    allowed = set(SUPPORTED)
    # Keep an example marker with its list when splitting user clauses.
    text = re.sub(rf"({_EXAMPLE})\s*[：:,，]\s*", r"\1 ", text, flags=re.IGNORECASE)
    for clause in requirements.user_clauses(text, split=_layer_clauses):
        if requirements.positive(_RESET, clause):
            allowed = set(SUPPORTED)
        clause = re.sub(r"\bmulti[- ]?layer(?:ed|s)?\b", "多层", clause, flags=re.ASCII)
        for match in _LAYERS.finditer(clause):
            before = clause[: match.start()].rstrip()
            after = re.sub(r"^(?:板|pcb)?\s*", "", clause[match.end() :].lstrip())
            if before.endswith("第"):
                continue
            if _OPTIONAL.search(before) or _OPTIONAL_AFTER.match(after):
                continue
            token = match[1]
            excluded = (
                _EXCLUDE.search(before)
                or requirements.negated(before)
                or after.startswith(("除外", "就不用", "不用", "不需要", "不要"))
            )
            if _CHANGE.search(before) and not _EXCLUDE.search(before):
                allowed = set(SUPPORTED)
            if token == "多":
                if excluded:
                    allowed.difference_update(MULTILAYER)
                else:
                    allowed.intersection_update(MULTILAYER)
                continue
            tokens = re.findall(_COUNT, token, re.ASCII)
            # A range can begin or end on a layer count the adapter cannot
            # generate. Only its intersection with supported counts matters.
            values = [
                _VALUES[t]
                if t in _VALUES
                else requirements.number(t)
                if re.fullmatch(requirements.QUANTITY, t)
                else None
                for t in tokens
            ]
            choices = set(values)
            if (
                None not in choices
                and len(values) > 1
                and re.search(r"(?:(?<![乃甚])至|[到~\-–—]|\bto\b)", token, re.ASCII)
            ):
                choices = {n for n in SUPPORTED if values[0] <= n <= values[-1]}
            if excluded and not _MIN.search(before) and not _MAX.search(before):
                allowed.difference_update(choices)
                continue
            if None in choices:
                allowed.clear()
                continue
            if _MIN.search(before) or after.startswith("以上"):
                choices = {n for n in SUPPORTED if n >= values[0]}
            elif _MAX.search(before) or after.startswith(("以内", "以下")):
                choices = {n for n in SUPPORTED if n <= values[0]}
            elif re.match(r"(?:左右|上下|均可|都行|任选)", after) and len(values) == 1:
                continue
            allowed.intersection_update(choices)
    return [n for n in SUPPORTED if n in allowed]


def requested(text):
    """Return the unique allowed count, None for model choice, or 0 for a conflict."""
    allowed = _constraints(text)
    if not allowed:
        return UNRESOLVED
    return allowed[0] if len(allowed) == 1 else None


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def verify(count, observation):
    """Check actual active layers and the ordered physical stack after reopening."""
    if type(count) is not int or count not in (2, *MULTILAYER):
        raise ValueError("PCB 初版仅支持 2、4、6 或 8 个铜层。")
    try:
        stack = [
            row for row in observation["stack"]["layers"] if row["kind"] != "other"
        ]
        copper = [row["layerId"] for row in stack if row["kind"] == "copper"]
        enabled = observation["enabled"]
        lines = observation["copper"]["lines"]
        if (
            len(stack) == 2 * count - 1
            and all(
                row["kind"] == ("dielectric" if i % 2 else "copper")
                and _finite(row["thickness"])
                and row["thickness"] > 0
                and _finite(row["zIndex"])
                and type(row["layerId"]) is int
                and row["layerId"] > 0
                for i, row in enumerate(stack)
            )
            and all(a["zIndex"] <= b["zIndex"] for a, b in pairwise(stack))
            and len({row["layerId"] for row in stack}) == len(stack)
            and isinstance(enabled, list)
            and len(enabled) == len(copper) == count
            and all(type(layer) is int for layer in enabled)
            and copper[0] == 1
            and copper[-1] == 2
            and set(enabled) == set(copper)
            and isinstance(lines, list)
            and all(
                type(line["layer"]) is int and line["layer"] in copper for line in lines
            )
        ):
            return copper
    except (KeyError, TypeError, OverflowError):
        pass
    raise ValueError("回读的活动铜层、物理叠层或走线与确认的层数不符。")


def prototype(count):
    """Symmetric review geometry only, never a manufacturer's impedance stack."""
    if type(count) is not int or count not in MULTILAYER:
        raise ValueError("请先确认 4、6 或 8 个铜层。")
    # 1.6 mm including the two 10 µm mask layers in the verified editor format.
    gap = (1600 - 20 - 2 * 35 - (count - 2) * 18) / (count - 1)
    layers = []
    for i, layer in enumerate([1, *range(15, count + 13), 2]):
        if i:
            layers.append(
                {"layer": 360 + i, "material": "FR4", "um": gap, "dk_assumed": 4.5}
            )
        layers.append(
            {
                "layer": layer,
                "material": None,
                "um": 35 if layer in (1, 2) else 18,
                "dk_assumed": None,
            }
        )
    return {"layers": layers}


def prepare(client, name, count):
    """Separate layer enablement from drawing. Never patch a visible project."""
    from .eda.stackup import apply_stack

    with client.session("stack") as session:
        receipt = client.invoke("prepare_layers", {"name": name, "count": count})
    enabled = receipt["enabled"]
    physical = [r for r in receipt["stack"]["layers"] if r["kind"] != "other"]
    if len(physical) == 3 and [r["layerId"] for r in physical] == [1, 361, 2]:
        if (
            receipt["stack"]["unit"] != "mil"
            or sorted(enabled) != [1, 2, *range(15, count + 13)]
            or any(type(layer) is not int for layer in enabled)
        ):
            raise ValueError("新建 PCB 的铜层或单位不符，已停止。")
        apply_stack(
            client.root, receipt["identity"], prototype(count), study_layers=count
        )
    else:
        # Editors which already create physical layers do not need a file adapter.
        verify(count, {**receipt, "copper": {"lines": []}})
    return session, receipt["identity"]


def verify_prototype(count, stack):
    """Compare the reopened physical dimensions, allowing LCEDA's mil rounding."""
    rows = [r for r in stack["layers"] if r["kind"] != "other"]
    expected = prototype(count)["layers"]
    if (
        stack.get("unit") == "mil"
        and len(rows) == len(expected)
        and all(
            actual["layerId"] == planned["layer"]
            and actual["material"] == planned["material"]
            and (
                actual["permittivity"] == planned["dk_assumed"]
                or (planned["material"] is None and actual["permittivity"] == 0)
            )
            and abs(actual["thickness"] * 25.4 - planned["um"]) < 0.05
            for actual, planned in zip(rows, expected, strict=True)
        )
    ):
        return
    raise ValueError("物理叠层与记录的初版参数不符。")


def needs_multilayer(text):
    """A bare 'multilayer' constrains the model without picking a count for it."""
    allowed = _constraints(text)
    return bool(allowed) and 2 not in allowed


def options(text):
    allowed = _constraints(text)
    if not allowed:
        raise ValueError("需要澄清 PCB 层数。")
    return allowed


def select(text, graph):
    """Keep the CAD compiler's strict graph schema separate from the layer advice."""
    if type(graph) is not dict:
        raise ValueError("请提供电路和 PCB 层数。")
    graph = dict(graph)
    count = graph.pop("layers", None)
    reason = graph.pop("layer_reason", None)
    allowed = options(text)
    if len(allowed) == 1:
        # Never let a model override the user's exact number, even via a note.
        return graph, {
            "source": "user",
            "count": allowed[0],
            "reason": "按需求指定的层数绘制。",
        }
    if (
        type(count) is not int
        or count not in allowed
        or not isinstance(reason, str)
        or not reason.strip()
        or re.search(r"[\x00-\x1f]", reason)
    ):
        raise ValueError(
            f"请根据接线在 {allowed} 中选择一个整数 layers，并给出选层理由 layer_reason。"
        )
    return graph, {"source": "model", "count": count, "reason": reason.strip()}
