"""Small, source-bound checks, not a natural language completeness oracle.

Only the user's words supply obligations. A block can supply positive evidence;
questions, options and restating a goal in a test cannot. A negative
requirement can also be contradicted by the proposed test procedure.
"""

import re
from dataclasses import dataclass
from decimal import Decimal
from unicodedata import normalize

from . import controllers


@dataclass(frozen=True)
class Claim:
    kind: str
    label: str
    quote: str
    value: int | str = ""


# Interaction, not product names. The same physical control can have several
# uses: pushing a rotary encoder is different from turning it.
ACTIONS = {
    "长按": r"长按|按住|持续按压",
    "双击": r"双击|连按两次|连按2次|按两下",
    "按压": r"按下|(?<!持续)按压|按一下|按动|摁(?:下|一下)?|(?<!长)按(?=图案|图标|按钮|键帽|开关)",
    "脚踩": r"脚踩|踩下|踩踏|用脚|脚踏|脚控",
    "旋转": r"旋转|转动|拧动?|扭动|拨转",
    "滑动": r"滑动|滑过|滑一下|滑到",
    "摇晃": r"摇晃|摇动|摇一摇|晃动|摇一下",
}
OBJECTS = {
    "图案": r"图案|图标|图画|图片",
    "按钮": r"按钮|按键|机械键|键帽|轻触开关",
    "旋钮": r"旋钮|旋转编码器|旋转开关|旋杆",
    "屏幕": r"屏幕|触摸屏|触控屏|显示屏",
    "踏板": r"踏板|脚踏开关|脚踏板",
}
# Do not conflate the phone with *looking* at it, or a buzzer with all sound.
AVOID = {
    "看手机": r"(?:看|查看|盯着|观看|读取)手机(?:屏幕)?",
    "手机": r"手机|智能电话",
    "摄像头": r"摄像头|摄像机|相机|摄像模组",
    "电池": r"(?:内置|外接|可充电|锂|干|纽扣)?电池",
    "屏幕": OBJECTS["屏幕"],
    "联网": r"联网|上网|连接互联网|接入网络|云端|云服务器",
    "蓝牙": r"蓝牙|Bluetooth",
    "蜂鸣器": r"蜂鸣器|蜂鸣片",
    "声音": r"发出声音|发声|响铃|出声|声音|提示音|蜂鸣声",
    "外放": r"外放(?:扬声器|喇叭|音响)?|扬声器|喇叭|音响",
    "按钮": OBJECTS["按钮"],
}
EFFECTS = {
    "播放声音": (
        r"(?:听到|播放|播出|放出)[^，,；;。]*?(?:声音|音频|音乐|录音|音效|语音)",
        r"播放|发声|放音|外放|扬声器|喇叭|听到|出声",
    ),
    "振动提醒": (
        r"振动提醒|震动提醒|振动提示|震动提示|震一下|振一下",
        r"[震振]动|[震振]一下|触觉提示",
    ),
    "亮灯": (
        r"亮灯|灯亮|点亮|闪灯|闪烁提醒",
        r"发光|亮灯|灯亮|点亮|闪烁|闪灯|灯光|亮起|LED",
    ),
}
DIGITS = "零一二三四五六七八九"
# Match whole quantities only. The unit grammar keeps an ordinal, a decimal
# suffix or the tail of a longer numeral from becoming a separate obligation.
_DIGIT = "[一二两三四五六七八九]"
_TENS = rf"(?:{_DIGIT}?十{_DIGIT}?|{_DIGIT})"
_HUNDREDS = rf"(?:{_DIGIT}百(?:零?{_TENS})?|{_TENS})"
_GROUP = rf"(?:{_DIGIT}千(?:零?{_HUNDREDS})?|{_HUNDREDS})"
_TEN_THOUSANDS = rf"(?:{_GROUP}万(?:零?{_GROUP})?|{_GROUP})"
QUANTITY = rf"(?:[1-9]\d*|{_GROUP}亿(?:零?{_TEN_THOUSANDS})?|{_TEN_THOUSANDS})"
NUMBER_START = r"(?<![第.\d零一二两三四五六七八九十百千万亿])"
NUM = rf"{NUMBER_START}({QUANTITY})\s*"
COUNTS = {
    "按钮": r"(?:个|颗|枚|只|路)?(?:(?:共用|公用|共享)的?)?(?:独立的?|实体|机械|物理|常开|图案|独立式|大号?|超大|小号?)*(?:按钮|按键|轻触开关|键(?!盘|启动|开关|操作|切换|控制|复位|播放))",
    "旋钮": r"(?:个|颗|只)?(?:(?:共用|公用|共享)的?)?(?:独立的?)?(?:旋钮|旋转编码器)",
    "指示灯": r"(?:个|颗|盏|只|路)?(?:(?:共用|公用|共享)的?)?(?:独立的?)?(?:[红绿蓝黄白橙紫]色?)?(?:LED(?:灯)?|指示灯|小灯(?!盒)|灯珠|灯(?!盒|带|条|板|组|罩|串|管|座|泡|具))",
    "输出": r"路(?:独立的?)?(?:信号)?输出",
    "输入": r"路(?:独立的?)?(?:信号)?输入",
}
GRAPH_COUNTS = {"按钮", "输出", "输入"}
NEGATIVE = re.compile(
    r"(?:不(?:应|再|用|想|能|得|需|需要|允许|必|要|可|会|靠|依赖|使用|支持|设置|设|接|含)?|禁止|拒绝|无需|未|没(?:有|带|装|接)|无须|无|不必|免用|去掉|取消|移除|断开|关闭|避免|(?<!分)别)(?:再|有|使用|需要|依赖|配合|通过|经过|借助|借用|占用|占|用|依靠|经由|接入|带|接|装|加|靠|打开|安装|任何|额外|内置|外接|连接|操作|拿出|发出|产生|驱动|播放|可闻|可听见|听到|听见|明显|主动|直接|进行|提供|触发|必须|手动|一个|的|\s)*+$"
)
CHANGE = re.compile(r"改成|改为|改用|换成|换为|更改为|更正为|调整为")
RANGE = re.compile(
    r"至少|最多|不超过|不少于|大概|至多|大约|左右|以上|以下|或者|或是|[至或~～\-]\s*[一二三四五六七八九十两\d]|[一二三四五六七八九十两\d]到[一二三四五六七八九十两\d]|[几多约]\s*\d"
)


def number(raw):
    if raw.isdigit():
        return int(raw)
    total = section = digit = 0
    units = {"十": 10, "百": 100, "千": 1000}
    for ch in raw.replace("两", "二"):
        if ch in DIGITS:
            digit = DIGITS.index(ch)
        elif ch in units:
            section += (digit or 1) * units[ch]
            digit = 0
        else:
            total += (section + digit) * {"万": 10_000, "亿": 100_000_000}[ch]
            section = digit = 0
    return total + section + digit


CLAUSE_BREAK = r"[。；;！？!?：:\n]|但是|而是|但(?=要|用|需)"


def clauses(text):
    for part in re.split(r"[，,]|" + CLAUSE_BREAK, text):
        if part.strip():
            yield part.strip()


# A list under one negation (e.g. “不用手机和摄像头”) keeps its scope.
LIST_END = re.compile(
    r"(?:" + "|".join(AVOID.values()) + r")(?:和|或|与|、)$", re.IGNORECASE
)


def negated(before):
    while match := LIST_END.search(before):
        before = before[: match.start()]
    if re.search(
        r"(?:未|没有)(?:设置|设有|配备|配置|安装)(?:任何|内置|外接)?\s*$", before
    ):
        return True
    return bool(NEGATIVE.search(before))


def positive(pattern, part):
    for match in re.finditer(pattern, part, re.IGNORECASE):
        if not negated(part[: match.start()]) and not re.match(
            r"(?:也)?(?:不参与|不接入|不用|无需|除外|已断开)", part[match.end() :]
        ):
            return match
    return None


# An allocation "per participant" is a total only when the participant
# count is explicit. Never treat a player number as a number of controls.
_PERSON = r"(?:个?人|[个位名]?(?:玩家|选手|参与者|使用者|用户|队员|同学))"
_GROUP = re.compile(NUM + _PERSON + r"|双人")
_EACH = re.compile(
    r"(?:每位(?=[一二两三四五六七八九十\d])|每(?:一)?(?:个|位|名)?(?:人|玩家|选手|参与者|使用者|用户|队员|同学)|一人(?=[一二两三四五六七八九\d])|(?:人|玩家|选手|参与者|使用者|用户|队员|同学)各(?:自)?)"
)
_ID = re.compile(r"(?:玩家|选手|参与者|队员|用户|编号|按键编号|第)\s*$")


_SHARED = r"共用|共享|公用"
_TOTAL = re.compile(
    _SHARED + r"|合计|总共|一共|总计|另有|另外|每台|每套|每个(?:设备|盒子)"
)
_DEVICE = re.compile(
    r"(?:每(?:个)?|[一1])(?:台|套)(?:带|装|有|配|含)|(?:每(?:个)?|[一1]个)(?:设备|机器|盒子|手柄|遥控器)"
)
_APPROX_BEFORE = re.compile(
    r"(?:至少|至多|最多|大约|大概|不超过|不少于|多于|少于|超过|约|或者|或是|"
    r"[一二两三四五六七八九十\d](?:" + _PERSON + r")?\s*[到至或~～\-–—])\s*$"
)
_APPROX_AFTER = re.compile(
    r"^\s*(?:以上|以下|左右|上下|之内|以内|[到至或~～\-–—]\s*[一二两三四五六七八九十\d])"
)


def group_size(parts):
    """Resolve an explicit participant count without using a player number."""
    sizes = set()
    for part in parts:
        part = normalize("NFKC", part)
        change = positive(CHANGE.pattern, part)
        for m in _GROUP.finditer(part):
            before, after = part[: m.start()], part[m.end() :]
            if (
                negated(before)
                or re.search(r"每(?:个|位|名)?$", before)
                or _ID.search(before)
                or m[0] == "一人"
                and _EACH.match(part[m.start() :])
            ):
                continue
            if change and change.end() <= m.start():
                sizes.clear()
                change = None
            if _APPROX_BEFORE.search(before) or _APPROX_AFTER.search(after):
                sizes.add(None)
            else:
                sizes.add(number(m[1]) if m[1] else 2)
    return sizes.pop() if len(sizes) == 1 else None


def distribution(before, match, people):
    """Use the closest qualifier. Per-device counts refer to one build."""
    each = list(_EACH.finditer(before + match[1]))
    if not each:
        return 1
    current = before[each[-1].start() :]
    if (
        _TOTAL.search(current)
        or _DEVICE.search(current)
        or re.search(_SHARED, match[0])
    ):
        return 1
    return people


# "分别控制对应一盏" describes the load per control. It cannot by itself
# establish how many controls exist, or replace an explicit shared total.
_CONTROL_VERB = r"(?:(?:独立|单独)(?:地)?)?(?:控制|驱动|点亮|连接|分配)"
# “分别驱动两盏” can state the total. Require an explicit per-item qualifier
# before multiplying (“分别驱动对应的…”, “各自驱动…”, “各对应…”).
_PER_CONTROL = re.compile(
    rf"(?:分别{_CONTROL_VERB}(?:对应的?|各自的?)"
    rf"|各自?{_CONTROL_VERB}(?:对应的?|各自的?)?"
    r"|(?:分别|各自?)对应(?:控制|连接)?的?)\s*$"
)


_CONTROL_SUBJECT = re.compile(
    r"(?:合计|总共|一共|总计)?"
    + NUM
    + "(?:"
    + "|".join(COUNTS[k] for k in ("按钮", "旋钮", "输入"))
    + ")"
)


def quantities(part, *, people=None, user=False, control=None):
    quote, part = part, normalize("NFKC", part)
    distributed = bool(_EACH.search(part))
    if RANGE.search(part) and not distributed:
        return
    for label, noun in COUNTS.items():
        for match in re.finditer(NUM + noun, part, re.IGNORECASE):
            # “F8键” and “F8键码” identify a function key, not eight buttons.
            if (
                label == "按钮"
                and re.search(r"[Ff]$", part[: match.start()])
                and match[1].isdigit()
            ):
                continue
            before = part[: match.start()]
            if _ID.search(before) and not part[match.end(1) :].lstrip().startswith(
                ("个", "颗", "盏", "枚", "只", "路")
            ):
                continue
            if negated(before):
                continue
            multiplier = 1
            evidence = quote
            allocation = _PER_CONTROL.search(before)
            if (
                allocation
                and not re.search(_SHARED, before)
                and not re.search(_SHARED, match[0])
                and not _EACH.search(before)
            ):
                # Use only the explicit subject here or this block's own input.
                # A control count in an unrelated block proves nothing.
                subject = before[: allocation.start()].strip()
                multiplier = None
                if source := _CONTROL_SUBJECT.fullmatch(subject):
                    multiplier = number(source[1])
                elif not subject and control:
                    multiplier = control.value
                    evidence = control.quote + " → " + quote
            elif distributed and label in ("按钮", "指示灯", "旋钮"):
                multiplier = distribution(before, match, people)
            if (
                not multiplier
                or _APPROX_BEFORE.search(before)
                or _APPROX_AFTER.search(part[match.end() :])
            ):
                if user and (distributed or allocation):
                    yield Claim("ambiguous", label, quote)
                continue
            yield Claim("count", label, evidence, number(match[1]) * multiplier)


def user_clauses(text, split=clauses):
    initial, *additions = text.split("；补充：")
    yield from split(initial)
    for addition in additions:
        for item in addition.split("；"):
            # The planner's topic before an answer is not a user obligation.
            yield from split(re.sub(r"^[^：；;]+：", "", item))


def _object_text(part, action):
    # A consequence is not the object (pressing a switch to *show* a picture).
    return re.split(
        r"时|后|就|然后|能|会|播放|让|点亮|呼出|触发|听到|显示",
        part[action.end() :],
    )[0]


def _acts_on(fact, part):
    action = positive(ACTIONS[fact.label], part)
    if not action or not fact.value:
        return bool(action)
    noun = OBJECTS[fact.value]
    # Both “踏板被踩下” and “踩下踏板” are legitimate descriptions.
    return bool(positive(noun, part[: action.end()] + _object_text(part, action)))


def _input_actions(text):
    """Keep an unambiguous input heading with its immediately following gesture."""
    yield from clauses(text)
    for sentence in re.split(r"[，,。；;！？!?\n]", text):
        pair = re.split(r"[：:]", sentence)
        if len(pair) != 2:
            continue
        heading, body = (s.strip() for s in pair)
        if not any(
            re.fullmatch(rf"(?:{NUM}(?:个|颗|只|枚|路)?)?(?:{noun})", heading)
            for noun in OBJECTS.values()
        ):
            continue
        gesture = re.match(
            r"(?:各自|分别|同时|被)?(?:" + "|".join(ACTIONS.values()) + r")",
            body,
        )
        if gesture and re.match(r"^(?:$|时|后|即|就|触发|生效)", body[gesture.end() :]):
            yield sentence.strip()


def _design_counts(blocks, people):
    outputs = []
    for block in blocks:
        incoming = [
            q
            for part in clauses(block["incoming"])
            for q in quantities(part, people=people)
        ]
        yield from incoming
        controls = [q for q in incoming if q.label in ("按钮", "旋钮", "输入")]
        control = controls[0] if len(controls) == 1 else None
        if control and any(
            label != control.label and positive(pattern, block["incoming"])
            for label, pattern in OBJECTS.items()
        ):
            control = None
        outputs.append((block, control))
    for block in blocks:
        yield from quantities(block["name"], people=people)
    for block, control in outputs:
        for part in clauses(block["outgoing"]):
            yield from quantities(part, people=people, control=control)


def allocated_pair(parts, i, label):
    # “两个按钮。一个按钮开始，另一个停止” assigns functions,
    # not new totals. Require an explicit pair, not just a smaller number.
    if label not in {"按钮", "指示灯", "旋钮"}:
        return False
    j = i - 1 if parts[i].startswith("另") else i
    if j < 0 or j + 1 >= len(parts):
        return False
    first, second = parts[j : j + 2]
    if not re.fullmatch(
        r"[一1]" + COUNTS[label] + r".+", first, re.IGNORECASE
    ) or not re.match(r"另[一1](?:个|颗|盏|只|枚).+", second):
        return False
    if CHANGE.search(first + second) or re.search(
        r"总共|合计|只要|足够|就够|总数|取消|不要|仅需|共用", first + second
    ):
        return False
    other = re.match(
        r"另[一1](?:个|颗|盏|只|枚)(按钮|按键|指示灯|旋钮|小灯|LED)",
        second,
        re.IGNORECASE,
    )
    if other and not re.fullmatch(COUNTS[label], other[1], re.IGNORECASE):
        return False
    return all(q.label == label and q.value == 1 for q in quantities(second))


def claims(text):
    """A change must be explicit. Never pick the last number from a range or a list."""
    facts = {}
    parts = list(user_clauses(text))
    people = group_size(parts)
    for i, part in enumerate(parts):
        replace = positive(CHANGE.pattern, part)
        if replace:
            part = part[replace.end() :].strip()
        for label, pattern in AVOID.items():
            key = ("avoid", label)
            for m in re.finditer(pattern, part, re.IGNORECASE):
                before = part[: m.start()]
                if negated(before):
                    facts[key] = Claim("avoid", label, part)
                elif replace or re.search(
                    r"(?:允许|可以|同意|现在要)(?:使用|用|连接|加|装)?$", before
                ):
                    facts.pop(key, None)
        for fact in quantities(part, people=people, user=True):
            key = ("count", fact.label)
            old = facts.get(key)
            if (
                old
                and old.value == 2
                and fact.value == 1
                and not replace
                and allocated_pair(parts, i, fact.label)
            ):
                continue
            if old and not replace and old.value != fact.value:
                fact = Claim("ambiguous", fact.label, old.quote + "；" + part)
            facts[key] = fact
        for label, pattern in ACTIONS.items():
            m = positive(pattern, part)
            if not m:
                continue
            tail = _object_text(part, m)
            target = next((k for k, p in OBJECTS.items() if re.search(p, tail)), "")
            if label == "旋转" and target != "旋钮":
                continue  # A rotating motor is not necessarily a user control.
            if replace:
                prior = [k for k, v in facts.items() if v.kind == "action"]
                if len(prior) == 1:
                    facts.pop(prior[0])
            facts["action", label, target] = Claim("action", label, part, target)
        for label, (pattern, _) in EFFECTS.items():
            if positive(pattern, part):
                if replace:
                    prior = [k for k, v in facts.items() if v.kind == "effect"]
                    if len(prior) == 1:
                        facts.pop(prior[0])
                facts["effect", label] = Claim("effect", label, part)
    return list(facts.values())


# A target noun need not imply an output. Acoustic isolation, microphone input
# and checking for silence are not commands to emit sound.
SOUND_OUTPUT = r"发出(?:一声|短促的?)?(?:声音|提示音|蜂鸣声)|发声|响铃|出声|扬声器|喇叭|蜂鸣器|播放(?:声音|音频|音乐|录音|提示音|音效)|(?:用|通过)声音|声音(?:提醒|提示|输出)"


def _pair(label, parts):
    noun = {
        "按钮": r"(?:按钮|按键)",
        "输出": "路输出",
        "输入": "路输入",
        "旋钮": "旋钮",
        "指示灯": "指示灯",
    }[label]
    # Require both explicit sides. Do not count occurrences: one contact can
    # appear in several blocks, and be mentioned again in every test.
    sides = [
        next((p for p in parts if positive(side + r"(?:边|侧)?" + noun, p)), None)
        for side in ("左", "右")
    ]
    return "；".join(dict.fromkeys(sides)) if all(sides) else None


def _directional_ports(parts, label):
    """An explicit direction and channel count in the same interface clause.

    For text review only. Do not treat a bare device count, signals in a
    different direction or a test procedure as proof of the port count.
    """
    opposite = "输入" if label == "输出" else "输出"
    lead = "向|给|为" if label == "输出" else "从|由"
    # Never jump across another number, a conjunction, a negative or a verb.
    noun = r"(?:(?!输入|输出|不|无须|不能|无需|没有|取消|关闭|共用|合并|分成|再|转|和|及|与|或|的|后|只|向|给|[零一二两三四五六七八九十百千万亿])[A-Za-z\u4e00-\u9fff])+"
    for part in parts:
        phrase = normalize("NFKC", part)
        if (
            opposite in phrase
            or RANGE.search(phrase)
            or re.search(r"不|取消|无需|禁止|未|没有|共用|合并|仅|最多", phrase)
        ):
            continue
        m = re.match(rf"(?:{lead})\s*{NUM}路{noun}{label}", phrase)
        if not m:
            m = re.match(
                rf"{label}\s*{NUM}路(?:$|信号|独立|模拟|数字|电压|电流|驱动|控制)",
                phrase,
            )
        if m:
            yield Claim("count", label, part, number(m[1]))


def _absence_check(label, part):
    """A shared trailing predicate covers a whole list, only in a test clause."""
    if label not in {
        "外放",
        "蜂鸣器",
        "摄像头",
        "屏幕",
        "电池",
        "按钮",
        "蓝牙",
        "手机",
    }:
        return False
    subject = rf"(?:板载|板上|内置|外接)?(?:{AVOID[label]})(?:接口|模块)?"
    group = rf"{subject}(?:(?:或|和|与|及|、){subject}){{0,5}}"
    prefix = r"(?:确认|检查|核对|验证)?"
    if re.fullmatch(rf"{prefix}{group}(?:功能)?(?:均|都)?不存在", part, re.IGNORECASE):
        return True
    if label != "外放":
        return False
    return bool(
        re.fullmatch(
            rf"{prefix}(?:(?:插入|拔出|拔掉|插上)(?:耳机)?后)?{group}"
            r"(?:也|均|都)?(?:不(?:发声|出声|播放)|(?:始终|保持|始终保持)静音)",
            part,
        )
    )


def _match(fact, inputs, outputs, names, checks, lowering, blocks):
    label = fact.label
    if fact.kind == "avoid":
        pattern = SOUND_OUTPUT if label == "声音" else AVOID[label]
        for part in inputs + names + outputs:
            if positive(pattern, part):
                return "conflict", part
        for part in checks:
            if positive(pattern, part) and not _absence_check(label, part):
                return "conflict", part
        return "not_seen", ""
    if fact.kind == "ambiguous":
        return "unclear", ""
    if lowering and (
        fact.kind == "effect"
        or (fact.kind == "count" and label not in GRAPH_COUNTS)
        or (fact.kind == "action" and label != "按压")
    ):
        return "unsupported", ""
    if fact.kind == "count":
        people = group_size(inputs + names + outputs)
        seen = [q for q in _design_counts(blocks, people) if q.label == label]
        if label in ("输入", "输出") and not lowering:
            seen.extend(
                _directional_ports(inputs if label == "输入" else outputs, label)
            )
        for q in seen:
            if q.value != fact.value:
                return "conflict", q.quote
        if seen:
            return "found", seen[0].quote
        if fact.value == 2 and (pair := _pair(label, inputs + names + outputs)):
            return "found", pair
        if lowering and label in GRAPH_COUNTS:
            return "graph", ""
    if fact.kind == "action":
        for block in blocks:
            for part in _input_actions(block["incoming"]):
                if _acts_on(fact, part):
                    return "found", part
        # If the input already names a pushbutton and this is a passive
        # circuit, a bare "press" can be proved on the actual switch graph.
        # Never make this substitution for a specific surface or gesture.
        if (
            lowering
            and label == "按压"
            and fact.value in ("", "按钮")
            and any(positive(OBJECTS["按钮"], p) for p in inputs)
            and any(positive(ACTIONS[label], p) for p in outputs)
        ):
            return "graph", ""
        # Show the actual proposal, not a manufactured interpretation of it.
        other = next(
            (
                p
                for p in inputs
                if any(positive(a, p) for a in ACTIONS.values())
                or re.search(r"识别|投入|放入|刷卡|扫码|举起|卡片", p)
            ),
            "",
        )
        return "missing", other
    if fact.kind == "effect":
        for part in outputs:
            if positive(EFFECTS[label][1], part):
                return "found", part
    return "missing", ""


# Check a small set of conditional behaviors in the *same* block. An echoed
# threshold in the title/checks or a correct event paired with the opposite
# output is not evidence. Never infer Celsius from an angle, or lux from time.
OPERATORS = {
    "超过": ">",
    "高于": ">",
    "大于": ">",
    ">": ">",
    "低于": "<",
    "小于": "<",
    "不足": "<",
    "<": "<",
    "不低于": "≥",
    "至少": "≥",
    "大于等于": "≥",
    "达到": "≥",
    ">=": "≥",
    "≥": "≥",
    "不高于": "≤",
    "不超过": "≤",
    "小于等于": "≤",
    "<=": "≤",
    "≤": "≤",
}
THRESHOLD = re.compile(
    "("
    + "|".join(sorted(OPERATORS, key=len, reverse=True))
    + r")\s*([+\-−]?(?:\d+(?:\.\d+)?|\.\d+))\s*(摄氏度|°\s*C|度(?!角)|勒克斯|lux|lx)(?![a-z])",
    re.IGNORECASE,
)
DAYLIGHT = {
    "天黑": r"天黑|入夜|天色变暗|天暗下来|明显昏暗",
    "天亮": r"白天|天亮|破晓|天色变亮|天蒙蒙亮",
}
LIGHTS = {
    "关灯": r"熄灭(?:指令|信号)?(?=$|及亮度|和亮度)|关(?:掉|闭)?(?:(?!打开|开启|关闭|关掉|点亮|熄灭|不|禁止)[^，,；;。])*?灯|(?:灯|LED)(?:光)?(?:关闭|熄灭|灭掉)|熄(?:灭|掉)?(?:(?!打开|开启|关闭|关掉|点亮|熄灭|不|禁止)[^，,；;。])*?灯",
    "开灯": r"点亮(?:指令|信号)?$|(?:打开|开启|点亮|开(?!关))(?:(?!打开|开启|关闭|关掉|点亮|熄灭|不|禁止)[^，,；;。])*?(?:灯|LED)|亮灯|(?:灯|LED)(?:光)?(?:亮起|点亮|开启|亮)",
}


def triggers(part):
    normal = normalize("NFKC", part)
    for m in THRESHOLD.finditer(normal):
        if negated(normal[: m.start()]):
            continue
        if m[3] == "度" and not re.search(
            r"温度|温湿度|室温|气温|体温|水温|温控|高温|低温", normal
        ):
            continue
        unit = "lx" if m[3].lower() in ("lux", "lx", "勒克斯") else "°C"
        yield unit, OPERATORS[m[1]], Decimal(m[2].replace("−", "-"))
    for name, pattern in DAYLIGHT.items():
        if positive(pattern, normal):
            yield "明暗", name, None


def trigger_label(trigger):
    unit, op, value = trigger
    return op if value is None else f"{op} {value:f} {unit}"


def _actions(part):
    return {key for key, pattern in LIGHTS.items() if positive(pattern, part)}


def _event_clauses(text):
    # Split paired conditions, not ordinary lists under one negation. Keep a
    # comma between a single trigger and its immediate action in the quote.
    for sentence in re.split(CLAUSE_BREAK, text):
        part, *rest = re.split(r"([，,、])", sentence)
        for sep, tail in zip(rest[::2], rest[1::2]):
            if sep == "、":
                join = not (_actions(part) and any(triggers(tail)))
            else:
                join = (
                    part.rstrip().endswith(("时", "后"))
                    and len(list(triggers(part))) == 1
                    and not _actions(part)
                    and not any(triggers(tail))
                    and _actions(tail)
                    and re.match(
                        r"\s*(?:请|就|再|自动|立即|马上)*(?:开|关|点亮|熄|亮灯|灯|LED)",
                        tail,
                        re.IGNORECASE,
                    )
                )
            if join:
                part += sep + tail
            else:
                if part.strip():
                    yield part.strip()
                part = tail
        if part.strip():
            yield part.strip()


def conditions(text, plan, lowering):
    wanted = {}
    for part in user_clauses(text, _event_clauses):
        for event in triggers(part):
            if positive(CHANGE.pattern, part):
                old = [k for k in wanted if k[0] == event[0]]
                if len(old) == 1:
                    wanted.pop(old[0])
            if event not in wanted or _actions(part):
                wanted[event] = part
    if not wanted:
        return
    seen = []
    for b in plan["blocks"]:
        incoming = list(_event_clauses(b["incoming"]))
        outgoing = list(_event_clauses(b["outgoing"]))
        inputs = {e for p in incoming for e in triggers(p)}
        for part in incoming + outgoing:
            for event in triggers(part):
                actions = _actions(part)
                # One unqualified result may be attached to a unique input.
                # With two events, require explicit pairs instead of spreading
                # the first action across both sides of a day/night transition.
                if not actions and part in incoming and len(inputs) == 1:
                    actions = set().union(
                        *(_actions(p) for p in outgoing if not list(triggers(p)))
                    )
                seen.append((event, actions, b["incoming"] + " → " + b["outgoing"]))
    for event, quote in wanted.items():
        effects = _actions(quote)
        label = trigger_label(event)
        if len(effects) == 1:
            label += " → " + next(iter(effects))
        matches = [(a, ev) for e, a, ev in seen if e == event]
        opposite = next((ev for a, ev in matches if effects and a - effects), "")
        changed = next(
            (ev for e, _, ev in seen if e[0] == event[0] and e not in wanted), ""
        )
        proof = next((ev for a, ev in matches if effects <= a), "")
        if lowering:
            state, evidence = "unsupported", ""
        elif opposite or (not matches and changed):
            state, evidence = "conflict", opposite or changed
        elif proof:
            state, evidence = "found", proof
        else:
            state, evidence = "missing", matches[0][1] if matches else ""
        yield {"label": label, "quote": quote, "state": state, "evidence": evidence}


# Capture a model only where the user binds it to the controller. A matching
# product name in a question or acceptance checklist is not a design decision.
_PART_ID = r"(?<![A-Za-z0-9_-])[A-Za-z]+(?:[-_][A-Za-z]+)*[-_]?[0-9][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)*(?![A-Za-z0-9_-])"
_CORE_LIST = re.compile(rf"{_PART_ID}(?:\s*(?:和|、|与|以及|及|\+)\s*{_PART_ID})*")
_CORE_BEFORE = re.compile(
    r"(?:主控(?:芯片|模块)?|微控制器|MCU)\s*(?:(?:必须|务必|只(?:能)?|一定要)\s*)?"
    r"(?:选用|采用|使用|指定为?|换成|改用|改为|用|为|是|选|[:：])?\s*$",
    re.IGNORECASE,
)
_CORE_AFTER = re.compile(
    r"\s*(?:系列\s*)?(?:的\s*)?(?:最小系统|(?:作为|用作|做|当)?主控|微控制器|MCU\b)",
    re.IGNORECASE,
)


_RELEASE_PART = re.compile(
    r"(?:也可(?:以)?(?:使用|用)|(?:也|均)?(?:可以|允许|可)"
    r"(?:(?:(?:使用|用).+?)?替(?:代|换)|换成|改用|换料|更换)|(?:型号|料号)不限(?:定)?$)"
)
_NO_SWAP = re.compile(
    r"(?:禁止|不得|不允许|不可(?:以)?|不能|不准|不要)\s*(?:随意|擅自)?(?:替换|替代|换料|更换|换型)"
)
_OPTIONAL = re.compile(
    r"比如|例如|譬如|举例|可选|参考|备选|优先|任选|不指定|不限定|不强制|不必|示例|"
    r"(?<!不)(?:允许|可以|可)(?:使用|用|选|替代|替换|换成|改用)|或(?:者|是)?\s*(?:选用|采用|用|选)?\s*$"
)
_CONTRAST = re.compile(r"(?<!不)但(?:是)?|而是|不过|然而")


def _optional_choice(before, after):
    # Keep preferences on one side of “但” from weakening an explicit choice
    # on the other. An affirmative alternative can also follow the part number.
    prefix = _CONTRAST.split(before)[-1]
    tail = after.lstrip()
    return bool(
        _OPTIONAL.search(prefix)
        or _RELEASE_PART.match(tail)
        or re.match(r"或|只是示例|仅供参考|作为参考|作为备选|为例", tail)
    )


def controller_specs(text):
    wanted = {}
    previous = set()
    for part in user_clauses(
        re.sub(r"(主控|微控制器|MCU)\s*[:：]", r"\1 ", text, flags=re.IGNORECASE)
    ):
        if _NO_SWAP.fullmatch(part):
            for model in previous:
                wanted[model] += "，" + part
            continue
        if _RELEASE_PART.match(part):
            for model in previous:
                wanted.pop(model, None)
            previous.clear()
            continue
        inherited = bool(previous) and re.fullmatch(
            rf"(?:改成|改用|改为|换成|换为)\s*{_CORE_LIST.pattern}(?:\s*系列)?", part
        )
        previous = set()
        for names in _CORE_LIST.finditer(part):
            before, after = part[: names.start()], part[names.end() :]
            binding = _CORE_BEFORE.search(before)
            following = _CORE_AFTER.match(after)
            if (
                _optional_choice(
                    before, after[following.end() :] if following else after
                )
                or negated(before)
                or (binding and negated(before[: binding.start()]))
                or not (following or binding or inherited)
            ):
                continue
            if CHANGE.search(before):
                wanted.clear()
                previous.clear()
            models = list(re.finditer(_PART_ID, names[0]))
            # “主控用 A1 和 B2 传感器” assigns only A1 to the MCU role.
            if (
                binding
                and len(models) > 1
                and re.match(
                    r"\s*(?:传感器|显示屏|屏幕|电源|稳压|连接器|排针|插座|电阻|电容|驱动|电机|外设|转换器|存储器)",
                    after,
                )
            ):
                models.pop()
            for m in models:
                wanted[m[0].upper()] = part
                previous.add(m[0].upper())
    return wanted


def controller_matches(model, actual, quote):
    """Only a known or explicitly requested family can match a suffix variant."""
    actual = actual.upper()
    if actual == model:
        return True
    if _NO_SWAP.search(quote) or re.search(
        r"裸(?:片|芯片)|精确型号|完整料号|指定料号", quote
    ):
        return False
    if re.search(re.escape(model) + r"\s*系列", quote, re.IGNORECASE):
        return bool(re.match(re.escape(model) + r"[-_A-Z]", actual))
    return actual.startswith(model + "-") and (
        model in controllers.FAMILIES
        or bool(re.fullmatch(r"ESP32(?:-[CSH]\d+)?", model))
    )


# Bind only part numbers in the actual candidate set. A value, designator or
# example elsewhere in the request does not independently prescribe a part.
_CATALOG_TOKEN = re.compile(
    r"[A-Z0-9][A-Z0-9_./+()#-]*(?:,[0-9]{3})?", re.ASCII | re.IGNORECASE
)
_TAKE_PART = re.compile(
    rf"(?:指定|选用|采用|使用|只用|必须用|改用|改为|换成|用|选|配|放|加|型号|料号|订货号)"
    rf"\s*(?:为|是|[:：])?\s*(?:{QUANTITY}\s*[种颗枚只个条组片排]\s*)?"
    r"(?:(?:[零一二两三四五六七八九十\d]+[针脚])?(?:直插|贴片|直排针|排针|排母|连接器|插座|电阻|电容|传感器|芯片|模块|模组))?\s*$"
)
_OPTIONAL_PART = re.compile(r"替代品|自备|板外")


def requested_models(text, candidates):
    """Preserve exact, affirmative selections across automatic replacements."""
    known = {m.upper() for m in candidates if m}
    wanted = set()
    controllers_in_text = controller_specs(text)
    previous = set()
    for part in user_clauses(
        text, lambda s: re.split(r"[，。；;！？!?\n]|,(?![0-9]{3}(?![A-Za-z0-9]))", s)
    ):
        part = part.strip()
        if not part:
            continue
        # A following revision or an explicit alternative releases the
        # immediately preceding choice, without erasing unrelated selections.
        if _RELEASE_PART.match(part) or CHANGE.match(part):
            wanted.difference_update(previous)
        previous = set()
        if _RELEASE_PART.match(part):
            continue
        for token in _CATALOG_TOKEN.finditer(part):
            model = token[0].upper()
            if model not in known or model in controllers_in_text:
                continue
            before, after = part[: token.start()], part[token.end() :]
            if (
                _optional_choice(before, after)
                or _OPTIONAL_PART.search(_CONTRAST.split(before)[-1])
                or _OPTIONAL_PART.match(after.lstrip())
                or (
                    re.fullmatch(_PART_ID, model)
                    and (_CORE_BEFORE.search(before) or _CORE_AFTER.match(after))
                )
            ):
                continue
            binding = _TAKE_PART.search(before)
            if (
                negated(before)
                or (binding and negated(before[: binding.start()]))
                or re.match(r"\s*(?:不要|不用|除外|换成|改为|改用)", after)
            ):
                wanted.discard(model)
            elif binding and not re.match(r"\s*(?:系列|同类|之类|等效|兼容)", after):
                wanted.add(model)
                previous.add(model)
    return sorted(wanted)


def controller_claims(text, plan, lowering):
    for model, quote in controller_specs(text).items():
        evidence = ""
        for block in plan["blocks"]:
            name = block["name"]
            if (
                re.search(
                    r"兼容|适配|替代|转接|备选|可选|不用|不含|排除|不采用|不使用|并非|取消|已移除",
                    name,
                )
                or "exclude" in block
            ):
                continue
            if any(
                controller_matches(model, match[0], quote)
                and not negated(name[: match.start()])
                for match in re.finditer(_PART_ID, name)
            ):
                evidence = name
                break
        state = "unsupported" if lowering else ("found" if evidence else "missing")
        yield {
            "label": f"指定主控 · {model}",
            "quote": quote,
            "state": state,
            "evidence": evidence,
        }


def compare(text, plan, *, lowering=False):
    inputs = [p for b in plan["blocks"] for p in clauses(b["incoming"])]
    outputs = [p for b in plan["blocks"] for p in clauses(b["outgoing"])]
    names = [b["name"] for b in plan["blocks"]]
    checks = [p for c in plan["checks"] for p in clauses(c)]
    rows = []
    for fact in claims(text):
        state, evidence = _match(
            fact, inputs, outputs, names, checks, lowering, plan["blocks"]
        )
        label = fact.label
        if fact.kind == "avoid":
            label = "不用" + label
        elif fact.kind == "count":
            label += f" × {fact.value}"
        elif fact.kind == "action":
            label += str(fact.value)
        rows.append(
            {"label": label, "quote": fact.quote, "state": state, "evidence": evidence}
        )
    rows.extend(controller_claims(text, plan, lowering))
    rows.extend(conditions(text, plan, lowering))
    issues = [
        r
        for r in rows
        if r["state"] in ("conflict", "missing", "unclear", "unsupported")
    ]
    return {"rows": rows, "blocked": bool(issues), "issues": issues}
