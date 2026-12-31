"""Explicit PCB requirements from the user's words, independent of model guesses."""

import math
import re
from unicodedata import normalize

from . import jlc_specs
from .circuit import require
from .workflow import fingerprint

BOARD = r"(?:电路板|主板|板框|板子|线路板|(?:双|单|两|四|二|六|八|[1-9])层板|pcb(?:板)?|(?<![a-z])board(?![a-z]))"
UNIT = r"(?:mm|毫米|cm|厘米|公分)"
NUMBER = r"\d+(?:\.\d+)?"
UPPER = r"不超过|不能超过|不大于|最多|最大|至多|上限|<=|≤|at most|\bmax(?:imum)?\b|no larger than|no wider than|no taller than|no more than"
LOWER = r"至少|最小|不小于|不得小于|不低于|下限|>=|≥|at least|\bmin(?:imum)?\b|no less than|no smaller than"
CHANGE = r"改成|改为|改到|换成|调整为|调整到|更正为|变更为|\b(?:change|update|revise|instead)\b"
MOD = rf"(?:{UPPER}|{LOWER}|{CHANGE}|为准|为|=|:|是|要|做成|is|of|to|\s)*"
RECT = re.compile(
    rf"(?<![\d.-])({NUMBER})\s*({UNIT})?\s*(?:[×x*乘]|\bby\b)\s*({NUMBER})\s*({UNIT})(?![a-z])"
)
WIDTH = r"宽度?|width"
HEIGHT = r"高度?|长度?|height|length"
THICK = r"厚度?|thickness"
AXIS = re.compile(
    rf"(板宽度?|板高度?|板长度?|板厚度?|{WIDTH}|{HEIGHT}|{THICK})\s*({MOD})({NUMBER})\s*({UNIT})(?![a-z])"
)
LAYER = re.compile(
    r"(\d+|单|一|二|两|双|四|六|八|十)\s*-?\s*(?:层|面板|面fr|layers?\b)"
)
MATERIAL = re.compile(r"fr[ -]?4(?![a-z0-9])")
COPPER = re.compile(rf"(?<![\d.])({NUMBER})\s*(?:oz|盎司)")
OTHER = re.compile(
    r"按键|按钮|键帽|开关|屏幕|显示屏|外壳|机壳|壳体|整机|电池|灯珠|插座|"
    r"安装孔|开孔|孔径|孔距|螺丝|元件|芯片|模组|接口|散热片|排针|排母|"
    r"enclosure|case\b|switch|buttons?|keycaps?|display|battery|mounting|holes?"
)
UNSUPPORTED = re.compile(
    r"铝基板|铜基板|铝基材|铜基材|软板|柔性板|陶瓷板|高频板|沉金|喷锡|镀金|阻焊(?:颜色)?|"
    r"v[ -]?cut|盲孔|埋孔|特性阻抗|阻抗控制|控阻|enig\b|hdi\b|solder mask|"
    r"圆形板|圆板|异形板|[红黄蓝黑白绿紫]油|盲埋孔|柔性电路板|软硬结合|刚柔结合|"
    r"\b(?:blind|buried|micro)\s*vias?\b|\bflex(?:ible)?\s*(?:pcb|board)\b|"
    r"\b(?:aluminum|aluminium|ceramic|metal[ -]core)\s*(?:pcb|board)\b|"
    r"\b(?:controlled impedance|impedance control|hasl|rogers|cem[- ]?[13])\b"
)
SHAPE = re.compile(
    r"圆形|异形|圆角|三角形|直径|直角梯形|圆的|\bround\b|circle|diameter"
)
UNCLEAR = "请明确电路板的宽、高和单位，或说明它们的上限。已保留原尺寸，未绘图。"
PROFILE = {"layers": 2, "outer_oz": 1, "material": "FR-4"}
DEFAULT_MM = 1.6
AXES = ("width", "height")


class DoesNotFit(ValueError):
    """A different layout may help without changing the requested dimensions."""


def _measure(value, unit):
    mm = float(value) * (10 if unit in ("cm", "厘米", "公分") else 1)
    require(0 < mm <= 10000 and abs(round(mm, 3) - mm) < 1e-9, UNCLEAR)
    return round(mm, 3)


def _modifier(text):
    high = bool(re.search(UPPER, text))
    low = bool(re.search(LOWER, text))
    require(not (high and low), UNCLEAR)
    return "max_" if high else "min_" if low else ""


FOCUS = re.compile(rf"{BOARD}|板厚|板宽|板高|板长|板材|板层|铜厚")
OBJECT_LINK = re.compile(
    r"装在|放入|放进|装进|装有|上有|上用|插入|接入|搭配|放在|连接?|"
    r"上(?:面)?(?:放|装|的|使用|是)|带(?:有)?|和(?=\s*\d)|\b(?:with|for|has|having|plus)\b"
)
DISPUTED = re.compile(
    r"不要|不选|不做|不采用|不使用|不用|无需|不需要|不是|不能用|别(?:用|选|做|采用)|"
    r"不想要|拒绝|禁止|不允许|不希望|不接受|\b(?:not|no|without|except|avoid)\b"
)
UNSUPPORTED_RANGE = re.compile(
    r"约|左右|大概|或者|或\s*\d|[~±]|(?<![<>=])[<>](?!=)|"
    r"\b(?:or|about|around|roughly|approximately|under|over|less than|more than)\b"
)
POSTFIX = re.compile(
    rf"(?<![\d.-])({NUMBER}\s*{UNIT})\s*(厚(?!度)|thick\b|wide\b|tall\b|long\b)"
)


def _axis_first(match):
    number, label = match.groups()
    axis = {"wide": "width", "tall": "height", "long": "length"}.get(label, "厚")
    return f" {axis} {number} "


MEASURED = re.compile(rf"{NUMBER}\s*{UNIT}(?![a-z])")
IMPERIAL = re.compile(r'\d\s*(?:英寸|英吋|寸|in(?:ch(?:es)?)?\b|mils?\b|")')
SPECIFIC = re.compile(
    r"\d+\s*(?:层板|层铜|oz|盎司)|(?:双|二|单|两|四|六|八|十)层板|"
    r"铜厚|沉金|喷锡|阻焊|控阻|铝基板|软板|盲孔|埋孔|\b(?:enig|hasl|hdi)\b"
)
WORD_LAYERS = {
    "one": 1,
    "single": 1,
    "two": 2,
    "double": 2,
    "four": 4,
    "six": 6,
    "eight": 8,
    "ten": 10,
}


def _clauses(description):
    """Keep decimal points, split sentences and normalize explicit layer counts."""
    text = normalize("NFKC", description).lower()
    text = re.sub(
        r"\b(one|two|four|six|eight|ten|single|double)[ -]+(?:layers?|sided)\b",
        lambda m: str(WORD_LAYERS[m[1]]) + "-layer",
        text,
    )
    text = re.sub(
        r"([单双])面(?!(?:板|fr|胶|贴))(?=\s*(?:pcb|电路板|$|[。;,\s]|要|用|做))",
        r"\1层板",
        text,
    )
    yield from re.split(r"(?<=[,;。!?\n])|(?<=\.)(?=\s+[a-z])", text)


def _references(text, focus, other, prior):
    """Resolve 'change it' only when the previous subject and axis were clear."""
    if focus or not prior or other or not re.search(CHANGE, text):
        return text
    if (
        RECT.search(text)
        or AXIS.search(text)
        or LAYER.search(text)
        or IMPERIAL.search(text)
    ):
        return "pcb " + text
    if match := MEASURED.search(text):
        require(len(prior) == 1 and len(MEASURED.findall(text)) == 1, UNCLEAR)
        key = next(iter(prior))
        tags = {"width_mm": "板宽", "height_mm": "板高", "nominal_mm": "板厚"}
        require(key in tags, UNCLEAR)
        return text[: match.start()] + tags[key] + text[match.start() :]
    return text


def _subject(text, focus, scoped=False):
    """Retain the board noun and its own modifiers, excluding component sizes."""
    other = OTHER.search(text)
    if not other:
        return text
    if not focus and not scoped:
        return ""
    if focus and other.start() < focus.start():
        before = text[: focus.start()]
        # Keep a measurement immediately qualifying the board after another object.
        last = list(OTHER.finditer(before))[-1]
        tail = before[last.end() :]
        rect = list(RECT.finditer(tail))
        if (
            rect
            and re.fullmatch(r"\s*的?\s*", tail[rect[-1].end() :])
            and re.search(
                r"放|装|容纳|使用|搭配|换|改|[配带]|\b(?:fits?|with|for)\b",
                tail[: rect[-1].start()],
            )
        ):
            left = tail[rect[-2].end() :] if len(rect) > 1 else tail
            text = left + text[focus.start() :]
        else:
            text = text[focus.start() :]
        other = OTHER.search(text)
    if other:
        left = text[: other.start()]
        tail = text[other.end() :]
        # Another explicit board noun or fabrication process scopes the suffix.
        suffix = ""
        if following := FOCUS.search(tail):
            suffix = tail[following.start() :]
        elif process := SPECIFIC.search(tail):
            suffix = tail[process.start() :]
            require(not DISPUTED.search(tail[: process.start()]), UNCLEAR)
        elif layer := LAYER.search(tail):
            require(not DISPUTED.search(tail[: layer.start()]), UNCLEAR)
            suffix = tail[layer.start() :]
        elif re.match(
            r"\s*and\s+(?:should|must|needs? to)\s+be\s+", tail
        ) and RECT.search(tail):
            suffix = tail
        elif re.match(r"\s*(?:均为|都是|都要|同为)", tail) and MEASURED.search(tail):
            raise ValueError(UNCLEAR)
        links = list(OBJECT_LINK.finditer(left))
        if links:
            left = left[: links[-1].start()]
        elif re.search(r"(?:板|pcb)\s*上\s*(?:有|放|用|的)?", left):
            left = re.split(r"上\s*(?:有|放|用|的)?", left, 1)[0]
        text = left + " " + suffix
    return text


def parse(description):
    """Only board-scoped clauses can set geometry. Never parse a model's notes."""
    result = {}
    clause_values = {}

    def add(key, value):
        # An explicit change applies only to the named dimension/limit.
        # Two conflicting alternatives in the same clause remain ambiguous.
        require(
            (key not in clause_values or clause_values[key] == value)
            and (revision or key not in result or result[key] == value),
            "电路板要求相互冲突，未擅自选择其中一项。",
        )
        result[key] = clause_values[key] = value

    scoped = False
    carry = False
    prior = set()
    for clause in _clauses(description):
        if clause_values:
            prior = set(clause_values)
        clause_values.clear()
        scoped = scoped and carry
        carry = clause.endswith(",")
        text = clause.rstrip(",;。!?\n").strip()
        if not text:
            continue
        focus = FOCUS.search(text)
        other = OTHER.search(text)
        if other:
            prior.clear()
        text = _references(text, focus, other, prior)
        focus = FOCUS.search(text)
        if other and not focus and not scoped:
            scoped = False
            continue
        text = _subject(text, focus, scoped).strip()
        if not text:
            scoped = False
            continue
        revision = bool(re.search(CHANGE, text))
        # Declining an optional special process must not erase other requirements.
        text = re.sub(
            r"(?:不要|不用|无需|不选|不需要|without|no )\s*(?:四层板|4层板|铝基板|沉金|喷锡|阻焊|v-cut|盲孔|埋孔)\s*$",
            "",
            text,
        )
        active = bool(focus) or scoped
        if active:
            require(not IMPERIAL.search(text), UNCLEAR)
        elif (
            prior
            and LAYER.search(text)
            and not other
            and re.fullmatch(r"\s*(?:改成|要|用)?\s*\d+\s*-?\s*(?:层|layers?)\s*", text)
        ):
            active = True
        if (
            MATERIAL.search(text)
            or LAYER.search(text)
            or COPPER.search(text)
            or (active and re.search(rf"{NUMBER}\s*{UNIT}", text))
        ):
            qualifiers = re.sub(rf"(?:{UPPER}|{LOWER})", "", text)
            require(
                not DISPUTED.search(qualifiers),
                "请明确所需 PCB 尺寸和工艺，不能采用已排除的规格。",
            )
            require(not UNSUPPORTED_RANGE.search(qualifiers), UNCLEAR)
        if UNSUPPORTED.search(text) or (
            active
            and (
                SHAPE.search(text)
                or re.search(
                    r"板材(?:为|是|用|选择|采用)?(?!\s*(?:fr[ -]?4|不限|随意))\s*(?:环氧玻璃|聚酰亚胺|铝|铜|陶瓷|铁氟龙)|"
                    r"\b(?:fr[ -]?[1235]|ptfe|fpc|mcpcb|polyimide)\b",
                    text,
                )
            )
        ):
            raise ValueError("指定的板材、外形或特殊工艺还无法核对，未改用常规工艺。")
        if MATERIAL.search(text):
            add("material", "FR-4")
        layer = LAYER.search(text)
        if layer and (
            active or "层板" in text or "面板" in layer[0] or MATERIAL.search(text)
        ):
            require(
                not re.search(
                    r"不要|不用|不选|不需要|不采用|不使用|without|not\b", text
                ),
                "无法确定所需层数。",
            )
            add("layers", 2 if layer[1] in ("2", "双", "二", "两") else -1)
            require(
                result["layers"] == 2 and len(LAYER.findall(text)) == 1,
                "目前只核对双层 PCB，未更改指定层数。",
            )
        if (
            "铜厚" in text
            or ("铜" in text or "copper" in text or active)
            and COPPER.search(text)
        ):
            amounts = COPPER.findall(text)
            require(
                len(amounts) == 1 and float(amounts[0]) == 1 and "内层" not in text,
                "目前只核对外层 1 oz 铜厚，未改动要求。",
            )
            add("outer_oz", 1)
        scoped = active and (not other or bool(focus))
        if not active:
            continue
        # A dimension before the noun must refer directly to the PCB.
        clean = MATERIAL.sub("", LAYER.sub("", text))
        clean = COPPER.sub("", clean)
        clean = POSTFIX.sub(_axis_first, clean)
        clean = re.sub(r"\bno wider than\b", "width at most ", clean)
        clean = re.sub(r"\bno taller than\b", "height at most ", clean)
        rect = list(RECT.finditer(clean))
        if rect:
            require(
                len(rect) == 1
                and clean.count("×")
                + clean.count("*")
                + clean.count("乘")
                + len(re.findall(r"(?<=\d)\s*x", clean))
                <= 1,
                UNCLEAR,
            )
            match = rect[0]
            lead = clean[: match.start()]
            require(
                not re.search(
                    r"约|左右|大概|或者|不要|不用|~|±|[×*]|(?:\d|mm)\s*x\s*$", lead
                ),
                UNCLEAR,
            )
            require(
                not re.search(r"或|左右|±|[×*]|^x\s*\d", clean[match.end() :]), UNCLEAR
            )
            prefix = _modifier(lead)
            if re.search(r"(?:以内|以下|之内)$", clean):
                require(not prefix or prefix == "max_", UNCLEAR)
                prefix = "max_"
            for axis, value, unit in zip(
                AXES,
                (match[1], match[3]),
                (match[2] or match[4], match[4]),
                strict=True,
            ):
                add(prefix + axis + "_mm", _measure(value, unit))
            clean = clean[: match.start()] + " " + clean[match.end() :]
        for m in AXIS.finditer(clean):
            tag, modifier, number, unit = m.groups()
            bound = re.search(rf"(?:{UPPER}|{LOWER})\s*$", clean[: m.start()])
            prefix = _modifier((bound[0] if bound else "") + modifier)
            require(
                not re.search(r"不要|不选|不用|约|大概|±|左右|(?:或|~)\s*\d", clean),
                UNCLEAR,
            )
            value = _measure(number, unit)
            if re.search(THICK, tag):
                require(
                    not prefix and not re.search(r"以内|以下|以上", clean),
                    "请明确 PCB 标称板厚。加工公差不能代替标称值。",
                )
                add("nominal_mm", value)
            else:
                key = "width" if re.search(WIDTH, tag) else "height"
                if re.match(r"\s*(?:以内|以下|之内)", clean[m.end() :]):
                    require(prefix != "min_", UNCLEAR)
                    prefix = "max_"
                elif re.match(r"\s*(?:以上|起码)", clean[m.end() :]):
                    require(prefix != "max_", UNCLEAR)
                    prefix = "min_"
                add(prefix + key + "_mm", value)
        rest = AXIS.sub("", clean)
        require(not re.search(r"\d\s+by\s+\d", rest), UNCLEAR)
        if MEASURED.search(rest):
            require(
                not re.fullmatch(
                    rf"(?:{BOARD}|\s|[为是要做成:]|尺寸)*{NUMBER}\s*{UNIT}(?:的|厚|\s|{BOARD}|\.)*",
                    rest,
                ),
                UNCLEAR,
            )
        require(
            not re.search(
                rf"板(?:宽|高|长|厚)(?!度?(?:不限|随意))|(?:尺寸|厚度?|thickness|{WIDTH}|{HEIGHT})\s*.{{0,5}}\d|"
                rf"\d\s*(?:{UNIT})?\s*[×x*乘]|[×*]\s*[-\d]|\d\s*{UNIT}\s*厚",
                rest,
            ),
            UNCLEAR,
        )
    validate(result)
    return result


def validate(request):
    require(
        type(request) is dict
        and set(request)
        <= {
            *PROFILE,
            "nominal_mm",
            *(prefix + a + "_mm" for prefix in ("", "max_", "min_") for a in AXES),
        },
        "电路板要求字段未知",
    )
    for key, value in request.items():
        if key in PROFILE:
            require(
                type(value) is type(PROFILE[key]) and value == PROFILE[key],
                "电路板工艺与已核对规格不同",
            )
        else:
            require(
                type(value) in (int, float) and math.isfinite(value) and value > 0,
                UNCLEAR,
            )
    require(
        request.get("nominal_mm", DEFAULT_MM) in jlc_specs.SYSTEM_THICKNESS_MM,
        "指定板厚尚未通过本机工艺核对，未替换成默认板厚。",
    )
    # Check feasibility before spending another model request or issuing a ticket.
    size = [choose(request, axis, jlc_specs.MIN_BOARD_MM) for axis in AXES]
    _size(size)


def choose(request, axis, minimum):
    """Meet exact nominal dimensions or reserve JLC outline tolerance for bounds."""
    key = axis + "_mm"
    margin = jlc_specs.PCB["outline_pm_mm"]
    required = max(minimum, round(request.get("min_" + key, 0) + margin, 4))
    actual = request.get(key, required)
    limit = request.get("max_" + key, math.inf)
    if actual < required or round(actual + margin, 4) > limit:
        raise DoesNotFit(
            f"板{'宽' if axis == 'width' else '高'}无法同时满足指定尺寸、布局和外形公差。未缩减功能。"
        )
    return actual


def _size(size):
    require(
        len(size) == 2
        and all(type(v) in (float, int) and math.isfinite(v) for v in size)
        and min(size) >= jlc_specs.MIN_BOARD_MM
        and all(
            v <= limit
            for v, limit in zip(
                sorted(size), sorted(jlc_specs.MAX_BOARD_MM), strict=True
            )
        ),
        "板框超出嘉立创常规双层 FR-4 尺寸范围，未假定特殊工厂可加工。",
    )


def verify(request, size, process=None):
    validate(request)
    _size(size)
    for axis, actual in zip(AXES, size, strict=True):
        require(choose(request, axis, actual) == actual, "实际板框与用户要求不符。")
    if process is not None:
        require(
            process["nominal_mm"] == request.get("nominal_mm", DEFAULT_MM)
            and all(process.get(key) == val for key, val in jlc_specs.PCB.items()),
            "实测叠层与用户选定的工艺不符。",
        )


def bind(card, design):
    """Rebuild from the immutable chat text before drawing and after reopening."""
    spec = card["spec"]
    record = card.get("system_record")
    description = card["description"]
    expected = parse(description)
    if "pcb_revision" in card:
        from . import pcb_revision

        expected = pcb_revision.replay(card, expected)
    require(
        (not record or record["description"] == description)
        and fingerprint(expected) == fingerprint(spec["pcb_request"])
        and design["nominal_mm"] == expected.get("nominal_mm", DEFAULT_MM),
        "板框与工艺要求未能追溯到原始需求。",
    )
    verify(expected, design["board_mm"])
    return expected


def describe(request):
    """Only normalized quantities go into a portable file."""
    validate(request)
    result = []
    for axis, label in zip(AXES, ("板宽", "板高"), strict=True):
        for prefix, qualifier in (
            ("", "标称"),
            ("min_", "成品不小于"),
            ("max_", "成品不超过"),
        ):
            if key := request.get(prefix + axis + "_mm"):
                result.append(f"{label}{qualifier} {key:g} mm")
    if "nominal_mm" in request:
        result.append(f"标称板厚 {request['nominal_mm']:g} mm")
    result.extend(
        label
        for key, label in (
            ("material", "FR-4"),
            ("layers", "双层"),
            ("outer_oz", "外层 1 oz"),
        )
        if key in request
    )
    return result
