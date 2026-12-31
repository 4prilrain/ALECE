"""Coordinate the same operator controls on the PCB, lid and printed keycaps."""

import math
import re
from itertools import combinations
from unicodedata import normalize

from . import electrical, jlc_process
from .circuit import fields, require
from .synthesis import STRING, array, obj

LARGE_FACE_MM = 15.0
LARGE_PITCH_MM = 20.0
CAPS = array(
    obj(
        refs=array(STRING),
        shape={"type": "string", "enum": ["rect", "round"]},
        width_mm={"type": "number"},
        height_mm={"type": "number"},
        pitch_mm={"type": "number"},
        reason=STRING,
    )
)
CAP_PROMPT = """
另返回 keycaps 数组，仅一行，字段为 refs（全部操作键位号数组）、shape（round 或 rect）、width_mm、height_mm、pitch_mm（均为数字）、reason。圆形的宽高相同。
cap_review 提供原有尺寸说明、实际封装与本项目的面板设计余量。根据用户的操作方式独立比较手指接触面、开关本体和防脱边。
若只有定性要求而缺少尺寸，或原尺寸混淆了封装与键帽，请独立提出实际操作面尺寸和中心距。保留所有按键和开关型号，不含维护键。findings 中用一条 fix 定位到至少一个相关开关的真实物理脚。
仅有定性要求时，如果初选的组合不合适，在本次回复前重新选择尺寸和间距再复算。不要提交已知净距不合格的设计或要求用户计算。不得修改用户明确的数值。
先选宽高，再算允许的最小中心距 = max(large_min_pitch_mm, max(width_mm,height_mm) + 2 × flange_mm + between_flanges_mm)。不要把操作面最小值和中心距最小值直接配对。
最后复算净距 = pitch_mm - max(width_mm,height_mm) - 2 × flange_mm，必须 >= between_flanges_mm。reason 写出代入数值后的净距。只在 basis 引用废弃的尺寸，action 只写最终采用的尺寸，须和 keycaps 一致。尺寸修改只写入 keycaps，接线问题仍按原规则逐脚提交。手感、行程、能否放入口袋都需实物核实。
"""

BUTTON = re.compile(
    r"按键|键帽|按钮|键距|\b(?:buttons?|keycaps?|keys?)\b", re.IGNORECASE
)
LARGE = re.compile(
    r"大(?:尺寸|号|触觉|个)?(?:按键|键帽|按钮)|(?:按键|键帽|按钮).{0,5}(?:大[些点]|加大|更大|大一)|"
    r"(?:big|large|oversized)\s+(?:buttons?|keys?|keycaps?)",
    re.IGNORECASE,
)
OTHER = re.compile(
    r"电路板|主板|板框|板子|整机|外壳|开孔|安装孔|定位孔|螺[丝钉柱]|孔距|"
    r"\b(?:pcb|board|case|enclosure|mounting|screw|holes?)\b",
    re.IGNORECASE,
)
PITCH_WORD = r"中心间距|中心距|键距|间距|pitch|spacing"
DIAMETER_WORD = r"直径|diameter|[ØΦ]"
UNIT = r"mm|毫米|cm|厘米|公分"
NUMBER = r"\d+(?:\.\d+)?"
MINIMUM = r"至少|不少于|不低于|不小于|最低|>=|≥|at least|minimum|min\."
MODIFIER = rf"(?P<limit>{MINIMUM}|约为?|为|=|:|是|要|of|is)?\s*"
PITCH = re.compile(
    rf"(?:{PITCH_WORD})\s*{MODIFIER}(?P<mm>{NUMBER})\s*(?P<unit>{UNIT})", re.IGNORECASE
)
DIAMETER = re.compile(
    rf"(?:{DIAMETER_WORD})\s*{MODIFIER}(?P<mm>{NUMBER})\s*(?P<unit>{UNIT})",
    re.IGNORECASE,
)
RECT = re.compile(
    rf"{MODIFIER}(?<![\d.])(?P<w>{NUMBER})\s*(?P<first>{UNIT})?\s*[×x*]\s*"
    rf"(?P<h>{NUMBER})\s*(?P<unit>{UNIT})",
    re.IGNORECASE,
)
SUGGEST = re.compile(r"建议|暂定|初选|suggest(?:ed)?|provisional", re.IGNORECASE)


def button_clauses(text):
    """Carry the subject into an adjacent measurement, stopping at other objects."""
    from unicodedata import normalize

    active = False
    for clause in re.split(r"[,，;；。!！?\n]", normalize("NFKC", text)):
        other = OTHER.search(clause)
        button = BUTTON.search(clause)
        if other:
            if not button:
                active = False
                continue
            if other.start() < button.start():
                clause = clause[button.start() :]
            else:
                clause = clause[: other.start()]
        if button or (
            active
            and re.match(
                rf"\s*(?:{PITCH_WORD}|{DIAMETER_WORD}|尺寸|大小|(?:{MINIMUM})?\s*{NUMBER}\s*(?:{UNIT})?\s*[×x*])",
                clause,
                re.IGNORECASE,
            )
        ):
            yield clause.strip()
            active = not other or other.start() < button.start()
        else:
            active = False


def length(value, unit):
    return float(value) * (10 if unit.lower() in ("cm", "厘米", "公分") else 1)


def dimensions(match):
    if match.re is RECT:
        return (
            "rect",
            length(match["w"], match["first"] or match["unit"]),
            length(match["h"], match["unit"]),
        )
    d = length(match["mm"], match["unit"])
    return ("round", d, d)


def readings(clauses, strict=False):
    """Collect complete measurements, rejecting ambiguous explicit constraints."""
    sizes, pitches = [], []
    for clause in clauses:
        remaining = clause
        for pattern in (PITCH, DIAMETER, RECT):
            for m in pattern.finditer(clause):
                lower = bool(re.fullmatch(MINIMUM, m["limit"] or "", re.IGNORECASE))
                if pattern is PITCH:
                    pitches.append((length(m["mm"], m["unit"]), lower))
                else:
                    sizes.append((dimensions(m), lower))
            remaining = pattern.sub("", remaining)
        if strict:
            require(
                not re.search(
                    rf"(?:{PITCH_WORD}|{DIAMETER_WORD}|尺寸|边长|宽度|长度).{{0,10}}\d|"
                    rf"\d\s*(?:{UNIT})?\s*[×x*]\s*\d|\d\s*(?:{UNIT}|英寸|inches?\b)|"
                    r"(?:不超过|小于|至多|大于|[<>≤≥]|[-~至到])\s*\d",
                    remaining,
                    re.IGNORECASE,
                ),
                "按键尺寸或间距的单位、形状或范围不明确，未改动原要求。",
            )
    return sizes, pitches


def resolve(values, default, message):
    exact = {v for v, lower in values if not lower}
    minimum = max((v for v, lower in values if lower), default=0.0)
    require(len(exact) <= 1 and all(v >= minimum for v in exact), message)
    return next(iter(exact), max(default, minimum))


def provisional(text, size):
    # A suggestion for e.g. a regulator or the PCB cannot authorize smaller caps.
    for clause in button_clauses(text):
        suggestion = SUGGEST.search(clause)
        if suggestion and any(
            m.start() >= suggestion.end() and dimensions(m) == size
            for pattern in (DIAMETER, RECT)
            for m in pattern.finditer(clause)
        ):
            return clause
    return None


def cap_conflict(description, details, *, include_missing=False):
    """Compare the requested finger surface to a proposed size, not the package."""
    clauses = list(button_clauses(description))
    if not LARGE.search(" ".join(clauses)):
        return False
    explicit, _ = readings(clauses, strict=True)
    sizes, _ = readings(details)
    return not explicit and (
        (include_missing and not sizes)
        or any(not lower and min(w, h) < LARGE_FACE_MM for (_, w, h), lower in sizes)
    )


def verified_controls(record, raw, parts):
    """Map measured contacts to operator and service roles independently of key size."""
    access = {m["ref"]: m["access"] for m in raw["mechanical"]}
    if len(access) != len(raw["mechanical"]):
        return {}
    roles = {r: item["reason"] for item in record["assignments"] for r in item["refs"]}
    declared = {s["pin"]: s["role"] for s in raw["signals"]}
    links = {
        pin: {"role": declared[pin], "net": net}
        for p in parts
        for n, net in p["pins"].items()
        if (pin := p["ref"] + "." + n) in declared
    }
    controls = electrical.hardware_controls(parts, roles, access, links)
    service = {x["switch"] for x in controls.values() if x["switch"]}
    keys = {p["ref"]: p for p in parts if electrical.KEY.fullmatch(p["ref"])}
    if not keys or not keys.keys() <= access.keys():
        return {}
    user = sorted(keys.keys() - service)
    if not user:
        return {}
    catalog = electrical.repair_catalog(record["catalog"])
    if not all(
        electrical.switch_matches(p, p)
        and electrical.observed_part(p, catalog[p["code"]])
        for p in keys.values()
    ):
        return {}
    return {
        "operators": user,
        "service": sorted(service),
        "packages": {k: keys[k]["package"] for k in user},
        "access": {k: access[k] for k in user},
    }


def cap_evidence(record, raw, parts, *, include_missing=False):
    """Prove which controls are operated by the user before changing any cap."""
    if not include_missing and not cap_conflict(
        record["description"], [m["access"] for m in raw["mechanical"]]
    ):
        return {}
    controls = verified_controls(record, raw, parts)
    if not controls or not cap_conflict(
        record["description"],
        list(controls["access"].values()),
        include_missing=include_missing,
    ):
        return {}
    return {
        **controls,
        "large_min_face_mm": LARGE_FACE_MM,
        "large_min_pitch_mm": LARGE_PITCH_MM,
        "flange_mm": jlc_process.KEY_FLANGE_MM,
        "between_flanges_mm": 1.0,
        "rule": "未指定数值的大按键，按手指接触面审核。以上为本项目的设计预留，非工厂承诺。中心距至少为宽高最大值加两侧防脱边及净距。",
    }


def proposed_clearance(record, raw, parts):
    """Identify dimensions already in the draft, without offering a switch change."""
    controls = verified_controls(record, raw, parts)
    if not controls:
        return None
    try:
        panel = select(
            record["description"],
            record["hardware"],
            controls["access"],
            controls["operators"],
        )
    except ValueError:
        # Contradictory dimensions still have to pass the normal review and compiler.
        return None
    if not panel or panel["revised"] or panel.get("local_face_correction"):
        return None
    return {
        "operators": controls["operators"],
        "service": controls["service"],
        "packages": controls["packages"],
        "face": {k: panel[k] for k in ("shape", "size_mm", "pitch_mm")},
        "flange_mm": jlc_process.KEY_FLANGE_MM,
        "scope": "仅核对板上预留。键帽不是已采购的电子元件，不能把开关本体当作手指接触面。实际位置须在绘图后独立回读，装入、行程和手感仍需验证。",
    }


def proposed_gap(caps):
    """Report an independent dimensional conflict even if another field failed."""
    if type(caps) is not list or len(caps) != 1 or type(caps[0]) is not dict:
        return None
    w, h, pitch = (caps[0].get(k) for k in ("width_mm", "height_mm", "pitch_mm"))
    if not all(type(v) in (int, float) and 0 < v <= 100 for v in (w, h, pitch)):
        return None
    if pitch < max(w, h) + 2 * jlc_process.KEY_FLANGE_MM + 1:
        gap = round(pitch - max(w, h) - 2 * jlc_process.KEY_FLANGE_MM, 4)
        return f"键帽中心距 {pitch:g} mm 减去最大宽高 {max(w, h):g} mm 与两侧防脱边后，净距 {gap:g} mm，至少要留 1 mm。请重算并保留操作面要求。"
    return None


def verify_caps(caps, evidence, description, fixes):
    require(type(caps) is list and len(caps) == 1, "须提交一组完整的操作键尺寸")
    item = caps[0]
    fields(item, *CAPS["items"]["properties"])
    refs = item["refs"]
    require(
        type(refs) is list
        and all(type(r) is str for r in refs)
        and sorted(refs) == evidence["operators"]
        and any(p.split(".")[0] in refs for p in fixes)
        and type(item["reason"]) is str
        and 0 < len(item["reason"].strip()) <= len(item["reason"]) <= 240,
        "键帽修订必须逐一覆盖普通操作键、排除维护键，用 fix 定位到开关实际脚",
    )
    _, pitches = readings(list(button_clauses(description)), strict=True)
    w, h, pitch = (item[k] for k in ("width_mm", "height_mm", "pitch_mm"))
    require(
        all(
            type(v) in (float, int)
            and 0 < v <= 100
            and math.isfinite(v)
            and round(v, 4) == v
            for v in (w, h, pitch)
        )
        and (item["shape"] == "rect" or item["shape"] == "round" and w == h)
        and min(w, h) >= LARGE_FACE_MM
        and max(w, h) <= 40
        and pitch >= LARGE_PITCH_MM
        and all((pitch >= v if lower else pitch == v) for v, lower in pitches),
        "键帽尺寸或中心距与操作面、用户要求、防脱边及相邻净距不符",
    )
    if reason := proposed_gap(caps):
        raise ValueError(reason)


def dimension_text(text):
    normalized = normalize("NFKC", text).translate(str.maketrans("−×·", "-**"))
    return re.sub(
        r"(?<=\d)(?:毫米|mm)", "mm", re.sub(r"\s+", "", normalized), flags=re.IGNORECASE
    )


def gap_equation(cap, text):
    """Match a complete dimension chain, including its sign, without evaluating text."""
    pitch = cap["pitch_mm"]
    face = max(cap["width_mm"], cap["height_mm"])
    edge = jlc_process.KEY_FLANGE_MM
    gap = round(pitch - face - 2 * edge, 4)
    compact = dimension_text(text)
    # Only the specified subtraction with two complete margins is a proof.
    # Reject unit changes, contradictory equations and partial matches.
    length = rf"({NUMBER})(?:mm)?"
    factor = rf"(?:2\*{length}|{length}\*2)"
    terms = re.findall(
        rf"(?<![\d.a-zA-Z_+*/-]){length}-{length}-(?:{factor}|\({factor}\))="
        rf"([+-]?{NUMBER})(?:mm)?(?![\d.a-zA-Z_+*/%µμ°-]|厘米|公分|英寸|微米|米|毫米|公厘|寸|丝)",
        compact,
    )
    # A malformed second chain must not disappear next to a valid one.
    chains = re.findall(
        r"\d(?:\.\d+)?(?:mm)?-\d+(?:\.\d+)?(?:mm)?-[^=，,。;；]{1,36}=", compact
    )
    return (
        bool(terms)
        and len(chains) == len(terms)
        and all(
            (float(p), float(w), float(a or b or c or d), float(result))
            == (pitch, face, edge, gap)
            for p, w, a, b, c, d, result in terms
        )
    )


def planar_interference(finding, old, current, facts):
    """Only an explicitly quantified overlap between adjacent retaining lips."""
    if {p.split(".")[0] for p in finding["pins"]} != set(facts["operators"]):
        return False
    if (
        sorted(current["refs"]) != facts["operators"]
        or proposed_gap([current])
        or len(facts["operators"]) < 2
    ):
        return False
    face = max(old["width_mm"], old["height_mm"])
    pitch = old["pitch_mm"]
    edge = jlc_process.KEY_FLANGE_MM
    gap = round(pitch - face - 2 * edge, 4)
    if gap >= 0 or not gap_equation(old, finding["basis"]):
        return False
    text = dimension_text(finding["problem"])
    pitch_word = r"(?:按键|键帽)?(?:中心间距|中心距|键距)"
    width_word = r"(?:键帽(?:宽度|宽|直径)?|操作面宽度)"
    edge_word = r"(?:(?:每侧|单侧)防脱边(?:宽度|宽)?|防脱边每侧)"
    distance = r"(?:相邻|两侧)(?:键帽)?防脱边(?:的)?(?:净距|净间距|间隙)"
    number = rf"({NUMBER})mm"
    join = r"(?:和|及|、|,)"
    dimensions = (
        rf"{number}{pitch_word}{join}{number}{width_word}{join}(?:每侧|单侧){number}防脱边",
        rf"{pitch_word}(?:为|=)?{number}{join}{width_word}(?:为|=)?{number}{join}{edge_word}(?:为|=)?{number}",
    )
    for values in dimensions:
        collision = re.fullmatch(
            rf"(?:按|以)?{values}(?:计算)?[,;]{distance}(?:为|=|:)(-{NUMBER})mm[,;]"
            rf"(?:两|相邻)?(?:键帽|防脱边)(?:会|存在|发生)?(?:相互|互相)?干涉[。.]?",
            text,
        )
        if collision and tuple(map(float, collision.groups())) == (
            pitch,
            face,
            edge,
            gap,
        ):
            return gap_equation(current, current["reason"])
    return False


def clearance_resolved(entry, finding, response, facts, description):
    """Prove a prior dimensional conflict was removed on exactly the same keys.

    A revised cap is not evidence about contacts, GPIOs, travel, mounting,
    availability or the electronics. A mixed objection needs separate proof.
    """
    if not facts or entry.get("cap_review") != facts:
        return False
    prior = entry["response"].get("keycaps")
    current = response.get("keycaps")
    if not proposed_gap(prior) or not current or not finding["pins"]:
        return False
    old = prior[0]
    if (
        not isinstance(old.get("refs"), list)
        or not all(isinstance(r, str) for r in old["refs"])
        or sorted(old["refs"]) != facts["operators"]
        or not all(p.split(".")[0] in facts["operators"] for p in finding["pins"])
    ):
        return False
    problem = finding["problem"]
    if not (
        re.search(r"净距|净间距|间隙|clearance|gap", problem, re.IGNORECASE)
        and re.search(r"中心距|间距|键距|pitch", problem, re.IGNORECASE)
        and re.search(r"操作面|键帽|防脱边|keycap|flange", problem, re.IGNORECASE)
    ):
        return False
    risk_text = " ".join(finding[k] for k in ("problem", "basis", "action"))
    if "干涉" in problem:
        if "干涉" in finding["basis"] + finding["action"]:
            return False
        # Only remove this one term from the risk scan after separately
        # proving both signed equations. Never waive a motion or fit check.
        if (
            type(current) is not list
            or len(current) != 1
            or type(current[0]) is not dict
        ):
            return False
        verify_caps(current, facts, description, finding["pins"])
        if not planar_interference(finding, old, current[0], facts):
            return False
        risk_text = risk_text.replace("干涉", "")
    if re.search(
        r"电|接线|线路|触点|短路|开路|引脚|管脚|偏置|上拉|下拉|信号|脚号|焊|复位|下载|扫描|驱动|"
        r"误触|行程|卡住|卡滞|高度|装配|干涉|固件|元件|料号|过孔|定位孔|板框|外壳|装入|插入|运动|上下移动|碰撞|回弹|压下|限位|装不下|螺|安装|公差|热|应力|脱落|强度|材料|开孔|卡扣|壳体|侧壁|支撑|结构|安全|厚度|变形|"
        r"位移|卡死|卡阻|阻塞|滑动|磨损|摩擦|配合|变薄|弯曲|疲劳|断裂|压缩|弹簧|按压|转动|回位|回程|穿透|插拔|上盖|下盖|壳壁|孔位|松动|裂纹|"
        r"GPIO|IO\d|net|power|contact|circuit|voltage|short|pin|wire|travel|assembly|firmware|interference|movement|motion|enclosure|insertion|height|spring|thermal|stroke|jam|fatigue|friction|deformation|crack|return|housing|binding|collision|reset|stuck|clearance to",
        risk_text,
        re.IGNORECASE,
    ):
        return False
    values = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", problem)}
    if not {max(old["width_mm"], old["height_mm"]), old["pitch_mm"]} <= values:
        return False
    covered = {
        pin
        for row in response["findings"]
        if row["kind"] == "fix"
        and re.search(
            r"净距|防脱边|间隙|clearance|gap",
            row["problem"] + row["basis"] + row["action"],
            re.IGNORECASE,
        )
        for pin in row["pins"]
    }
    if not set(finding["pins"]) <= covered:
        return False
    verify_caps(current, facts, description, covered)
    return True


def select(description, hardware, mechanical, keys, *, reviewed=None):
    """Preserve user measurements even when a provisional suggestion differs."""
    if not keys:
        return None
    require(
        len(keys) == len(set(keys)) and all(k in mechanical for k in keys),
        "按键位号重复或缺少操作说明。",
    )
    clauses = list(button_clauses(description))
    details = list(dict.fromkeys(mechanical[k] for k in keys))
    user_sizes, user_pitches = readings(clauses, strict=True)
    suggested_sizes, suggested_pitches = readings(details)
    for size, _ in user_sizes:
        require(
            all(0 < value <= 40 for value in size[1:]),
            "键帽尺寸超出已支持范围，未改变原尺寸。",
        )
    require(
        all(0 < value <= 100 for value, _ in user_pitches),
        "键距超出当前面板布局范围，未缩短。",
    )
    large = bool(LARGE.search(" ".join(clauses + details)))
    default = LARGE_FACE_MM if large else 11.0
    compact = bool(
        re.search(r"口袋|掌上|随身|pocket|palm[- ]sized", description, re.IGNORECASE)
    )
    conflict = cap_conflict(description, details, include_missing=bool(reviewed))
    if conflict and not reviewed:
        # Older drafts had no cap proposal. Keep the same large-key baseline
        # as a fresh plan with no dimensions, and explicitly identify its source.
        suggested_sizes = [
            ((shape, max(w, LARGE_FACE_MM), max(h, LARGE_FACE_MM)), lower)
            for (shape, w, h), lower in suggested_sizes
        ]
    if reviewed:
        require(
            conflict and not user_sizes and sorted(reviewed["refs"]) == sorted(keys),
            "原模型键帽修订与最终操作键或尺寸要求不符",
        )
        suggested_sizes = [
            ((reviewed["shape"], reviewed["width_mm"], reviewed["height_mm"]), False)
        ]
        suggested_pitches = [(reviewed["pitch_mm"], False)]
    sizes = user_sizes or suggested_sizes
    shapes = {size[0] for size, _ in sizes}
    require(len(shapes) <= 1, "不同形状的按键需要独立的面板分区，未改动指定形状。")
    kind = next(iter(shapes), "round")
    w, h = (
        resolve(
            [(size[i], lower) for size, lower in sizes],
            default,
            "不同尺寸的按键需要独立的面板分区，未改动指定尺寸。",
        )
        for i in (1, 2)
    )
    tentative = provisional(hardware.get("topology", ""), (kind, w, h))
    revised = conflict or bool(
        user_sizes
        and any(
            s[0] != kind
            or (not lower and s[1:] != (w, h))
            or (lower and (w < s[1] or h < s[2]))
            for s, lower in suggested_sizes
        )
    )
    pitches = suggested_pitches if reviewed else user_pitches or suggested_pitches
    if (
        compact
        and not reviewed
        and tentative
        and not user_sizes
        and not user_pitches
        and len(keys) > 1
        and max(w, h) > 20
        and all(lower for _, lower in pitches)
    ):
        # Only relax the provisional model's own cap and associated grid.
        kind, w, h = "round", default, default
        pitches = []
        revised = True
    require(all(5 <= v <= 40 for v in (w, h)), "键帽尺寸超出已支持范围，未改变原尺寸。")
    # Reserve both flanges plus 1 mm between them, even at the smallest pitch.
    minimum = max(w, h) + 2 * jlc_process.KEY_FLANGE_MM + 1.0
    target = resolve(pitches, 0, "按键中心距要求互相冲突，未改动指定间距。")
    if any(not lower for _, lower in pitches):
        require(target >= minimum, "按键中心距不足以容纳指定键帽及防脱边，未缩小键帽。")
        dx = dy = target
    else:
        common = max(minimum, target, LARGE_PITCH_MM if large else 0)
        dx, dy = max(17.0, common), max(16.0, common)
    require(max(dx, dy) <= 100, "键距超出当前面板布局范围，未缩短。")
    if user_pitches:
        revised |= any(
            (not lower and (dx != v or dy != v)) or min(dx, dy) < v
            for v, lower in suggested_pitches
        )
    shape = f"直径 {w:g} mm" if kind == "round" else f"{w:g} × {h:g} mm"
    spacing = f"横向 {dx:g} mm、纵向 {dy:g} mm" if dx != dy else f"{dx:g} mm"
    label = f"{len(keys)} 个操作键，预留{shape} 键帽"
    if len(keys) > 1:
        label += f"，相邻整行或整列的中心距为 {spacing}"
    label += (
        "。尺寸为设计值，实际手感、回弹与装入口袋的空间需用实物核对。"
        if compact
        else "。实际手感和回弹需试装。"
    )
    return {
        "refs": sorted(keys),
        "shape": kind,
        "size_mm": [w, h],
        "pitch_mm": [dx, dy],
        "label": label,
        "revised": revised,
        "original": details,
        "user_constraints": clauses,
        "provisional": tentative,
        **({"model_keycaps": reviewed} if reviewed else {}),
        **({"local_face_correction": True} if conflict and not reviewed else {}),
    }


def corrected_note(panel, note):
    """A reviewed size supersedes only an assertion that the dimensions are absent."""
    if not panel.get("model_keycaps"):
        return []
    # A pending request to specify both dimensions can be just one clause
    # among wiring, assembly and safety notes. Preserve its neighbours.
    pending = re.compile(
        rf"(?:大)?键帽(?:尺寸|大小)(?:与|和|及)(?:{PITCH_WORD})"
        r"需按用户指定在结构件中落实",
        re.IGNORECASE,
    )
    clauses = [s.strip() for s in re.split(r"[；;。\n]", note) if s.strip()]
    missing = re.compile(
        rf"(?:按键|大)?键帽(?:尺寸|大小)(?:与|和|及)(?:{PITCH_WORD})"
        r"(?:尚)?未(?:在数据中)?(?:给出|明确|提供)(?:具体数值)?"
        r"(?:，机械说明未编造尺寸)?(?:，需用户补充或按实物确认)?"
        r"(?:[，,]\s*(.*))?",
        re.IGNORECASE,
    )
    retained = []
    changed = False
    for clause in clauses:
        if pending.fullmatch(clause):
            changed = True
        elif match := missing.fullmatch(clause):
            changed = True
            if match[1]:
                retained.append(match[1] + "。")
        else:
            retained.append(clause + "。")
    return [panel["label"], *retained] if changed else []


def plan(record, result, parts, *, candidate=None):
    controls = electrical.hardware_controls(
        parts, result["placement_roles"], result["mechanical"], result["signals"]
    )
    service = {v["switch"] for v in controls.values() if v["switch"]}
    keys = [
        p["ref"]
        for p in parts
        if electrical.KEY.fullmatch(p["ref"]) and p["ref"] not in service
    ]
    last = candidate or (record.get("model_reviews") or [{}])[-1]
    proposal = None
    if (candidate or last.get("status") == "applied") and last.get("cap_review"):
        response = last["response"]
        fixes = {
            p
            for row in response["findings"]
            if row["kind"] == "fix"
            for p in row["pins"]
        }
        verify_caps(
            response["keycaps"], last["cap_review"], record["description"], fixes
        )
        proposal = response["keycaps"][0]
    panel = select(
        record["description"],
        record["hardware"],
        result["mechanical"],
        keys,
        reviewed=proposal,
    )
    current = (record.get("review_inputs") or [{}])[-1]
    if panel and current.get("size_checks"):
        require(
            proposal
            or not cap_conflict(
                record["description"], panel["original"], include_missing=True
            ),
            "原模型仍未给出所需的操作面尺寸和相邻间距。",
        )
    if panel and current.get("control_checks"):
        require(
            not panel.get("local_face_correction"),
            "仍缺少原模型对操作面尺寸与开关本体的复核。",
        )
    return panel


def measure(parts, size, obs, *, legacy=False):
    """Require cap room at actual reopened centres, including recessed maintenance keys."""
    return measured_locations(parts, size, obs["placed"], obs["mounts"], legacy=legacy)


def measured_locations(parts, size, placed, mounts, *, legacy=False):
    """Also used to check independent native coordinates inside the delivery ZIP."""
    rows = {p["ref"]: p for p in placed}
    keys = [p for p in parts if p.get("keycap")]
    if not keys:
        return {}
    require(
        len(rows) == len(placed)
        and {p["ref"] for p in keys}
        == {p["ref"] for p in parts if electrical.KEY.fullmatch(p["ref"])}
        and len(keys) == len({p["ref"] for p in keys}),
        "面板按键位号重复或缺失。",
    )
    centres = {}
    extents = {}
    # Historical board receipts through v10 used a smaller cap envelope.
    flange = 0.7 if legacy else jlc_process.KEY_FLANGE_MM
    post = (
        3.0
        if legacy
        else jlc_process.POST_OUTER_MM / 2 + jlc_process.RESIN["min_assembly_mm"]
    )
    for key in keys:
        ref = key["ref"]
        row = rows.get(ref)
        require(
            row
            and row["code"] == key["code"]
            and row["side"] == 1
            and row["at"][2] == key["pcb_mm"][2] == 0,
            "按键身份、板面或方向不一致。",
        )
        x, y, _ = row["at"]
        cap = key["keycap"]
        w, h = cap["size_mm"]
        require(
            (cap["shape"] == "rect" or (cap["shape"] == "round" and w == h))
            and (
                cap == {"shape": "round", "size_mm": [4.4, 4.4]}
                if key.get("service")
                else all(5 <= v <= 40 for v in (w, h))
            ),
            "键帽形状或尺寸与用途不一致。",
        )
        centre = (x * 0.0254, y * 0.0254)
        target = key["pcb_mm"][:2]
        require(math.dist(centre, target) < 0.005, "操作键实际位置与预留位置不符。")
        half = [v / 2 + flange for v in key["keycap"]["size_mm"]]
        require(
            all(
                h + 1 <= v <= s - h - 1
                for h, v, s in zip(half, centre, size, strict=True)
            ),
            "键帽防脱边紧靠板边。",
        )
        centres[ref] = centre
        extents[ref] = half
        for hole in mounts:
            distance = math.hypot(
                *(
                    max(0, abs(hole[k] * 0.0254 - v) - d)
                    for k, v, d in zip(("x", "y"), centre, half, strict=True)
                )
            )
            require(distance >= post, "键帽与紧固通道冲突。")
    for left, right in combinations(centres, 2):
        require(
            any(
                abs(a - b) >= u + v + 0.5
                for a, b, u, v in zip(
                    centres[left],
                    centres[right],
                    extents[left],
                    extents[right],
                    strict=True,
                )
            ),
            "相邻键帽防脱边净距不足。",
        )
    panel = [p["ref"] for p in keys if not p.get("service")]
    paired = {}
    for lamp in parts:
        key = lamp.get("control_key")
        if not key:
            continue
        ref = lamp["ref"]
        row = rows.get(ref)
        require(
            key in panel
            and key not in paired
            and row
            and row["side"] == 1
            and row["code"] == lamp["code"]
            and lamp["mpn"] in electrical.INDICATORS,
            "操作键对应的指示灯身份不符",
        )
        centre = tuple(v * 0.0254 for v in row["at"][:2])
        require(
            math.dist(centre, lamp["pcb_mm"][:2]) < 0.005
            and abs(centre[0] - centres[key][0]) < 0.005
            and all(
                math.dist(centre, centres[key]) < math.dist(centre, centres[other])
                for other in panel
                if other != key
            )
            and all(
                math.hypot(
                    *(
                        max(0, abs(a - b) - r)
                        for a, b, r in zip(centre, point, extents[k], strict=True)
                    )
                )
                >= 2
                for k, point in centres.items()
            ),
            "指示灯偏离对应操作键或与键帽重叠",
        )
        paired[key] = {"lamp": ref, "centre_mm": [round(v, 4) for v in centre]}
    require(not paired or set(paired) == set(panel), "操作键与灯窗未一一对应")
    return {
        **({"lamp_pairs": paired} if paired else {}),
        "controls": len(panel),
        "recessed": len(keys) - len(panel),
        "min_pitch_mm": min(
            (
                round(math.dist(centres[a], centres[b]), 4)
                for a, b in combinations(panel, 2)
            ),
            default=None,
        ),
        "centres_mm": {k: [round(v, 4) for v in centres[k]] for k in sorted(centres)},
    }
