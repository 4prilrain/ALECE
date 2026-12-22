"""Small, source-bound checks, not a natural language completeness oracle.

Only the user's words supply obligations. A block can supply positive evidence;
questions, options and restating a goal in a test cannot. A negative
requirement can also be contradicted by the proposed test procedure.
"""

import re
from dataclasses import dataclass
from decimal import Decimal
from unicodedata import normalize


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
        r"(?:听到|播放|播出|放出).{0,9}(?:声音|音频|音乐|录音|音效|语音)",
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
NUM = r"(?<![第.\d零一二两三四五六七八九十百])([1-9]\d{0,3}|[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])\s*"
COUNTS = {
    "按钮": r"(?:个|颗|枚|只|路)?(?:独立的?|实体|机械|物理|常开|图案|独立式|大号?|超大|小号?){0,3}(?:按钮|按键|轻触开关|键(?!盘|启动|开关|操作|切换|控制|复位|播放))",
    "旋钮": r"(?:个|颗|只)?(?:独立的?)?(?:旋钮|旋转编码器)",
    "指示灯": r"(?:个|颗|盏|只)?(?:独立的?)?(?:LED(?:灯)?|指示灯|小灯|灯珠)",
    "输出": r"路(?:独立的?)?(?:信号)?输出",
    "输入": r"路(?:独立的?)?(?:信号)?输入",
}
GRAPH_COUNTS = {"按钮", "输出", "输入"}
NEGATIVE = re.compile(
    r"(?:不(?:应|再|用|想|能|得|需|需要|允许|必|要|可|会|靠|依赖|使用|支持|设置|设|接|含)?|禁止|拒绝|无需|未|没(?:有|带|装|接)|无须|无|不必|免用|去掉|取消|移除|断开|关闭|避免|(?<!分)别)(?:再|有|使用|需要|依赖|配合|通过|经过|借助|借用|占用|占|用|依靠|经由|接入|带|接|装|加|靠|打开|安装|任何|额外|内置|外接|连接|操作|拿出|发出|产生|驱动|播放|可闻|可听见|听到|听见|明显|主动|直接|进行|提供|触发|必须|手动|一个|的|\s){0,6}$"
)
CHANGE = re.compile(r"改成|改为|改用|换成|换为|更改为|更正为|调整为")
RANGE = re.compile(
    r"至少|最多|不超过|不少于|大概|至多|大约|左右|以上|以下|或者|或是|[至或~～\-]\s*[一二三四五六七八九十两\d]|[一二三四五六七八九十两\d]到[一二三四五六七八九十两\d]|[几多约]\s*\d"
)


def number(raw):
    if raw.isdigit():
        return int(raw)
    left, sep, right = raw.replace("两", "二").partition("十")
    if not sep:
        return DIGITS.index(left)
    return (DIGITS.index(left) if left else 1) * 10 + (
        DIGITS.index(right) if right else 0
    )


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
    return bool(NEGATIVE.search(before))


def positive(pattern, part):
    for match in re.finditer(pattern, part, re.IGNORECASE):
        if not negated(part[: match.start()]) and not re.match(
            r"(?:也)?(?:不参与|不接入|不用|无需|除外|已断开)", part[match.end() :]
        ):
            return match
    return None


def quantities(part):
    quote, part = part, normalize("NFKC", part)
    if RANGE.search(part):
        return
    for label, noun in COUNTS.items():
        for match in re.finditer(NUM + noun, part, re.IGNORECASE):
            # “F8键” and “F8键码” identify one function key, not eight buttons.
            if (
                label == "按钮"
                and re.search(r"[Ff]$", part[: match.start()])
                and match[1].isdigit()
            ):
                continue
            if not negated(part[: match.start()]):
                yield Claim("count", label, quote, number(match[1]))


def user_clauses(text, split=clauses):
    initial, *additions = text.split("；补充：")
    yield from split(initial)
    for addition in additions:
        for item in addition.split("；"):
            # The planner's topic before an answer is not a user obligation.
            yield from split(re.sub(r"^[^：，。]{1,20}：", "", item))


def _object_text(part, action):
    # A consequence is not the object (pressing a switch to *show* a picture).
    return re.split(
        r"时|后|就|然后|能|会|播放|让|点亮|呼出|触发|听到|显示",
        part[action.end() : action.end() + 10],
    )[0]


def _acts_on(fact, part):
    action = positive(ACTIONS[fact.label], part)
    if not action or not fact.value:
        return bool(action)
    noun = OBJECTS[fact.value]
    # Both “踏板被踩下” and “踩下踏板” are legitimate descriptions.
    return bool(positive(noun, part[: action.end()] + _object_text(part, action)))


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
        for fact in quantities(part):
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
    noun = r"(?:(?!输入|输出|不|无须|不能|无需|没有|取消|关闭|共用|合并|分成|再|转|和|及|与|或|的|后|只|向|给|[一二两三四五六七八九十百])[A-Za-z\u4e00-\u9fff]){1,12}"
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


def _match(fact, inputs, outputs, names, checks, lowering):
    label = fact.label
    if fact.kind == "avoid":
        pattern = SOUND_OUTPUT if label == "声音" else AVOID[label]
        for part in inputs + names + outputs + checks:
            if label == "外放" and part in checks:
                # Silence is an acceptance condition, not a speaker request.
                part = re.sub(r"(?:扬声器|喇叭)(?:也)?不(?:发声|出声|播放)$", "", part)
            if positive(pattern, part):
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
        seen = [
            q
            for part in inputs + names + outputs
            for q in quantities(part)
            if q.label == label
        ]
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
        for part in inputs:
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
    + r")\s*([+\-−]?\d{1,6}(?:\.\d{1,4})?)\s*(摄氏度|°\s*C|度(?!角)|勒克斯|lux|lx)(?![a-z])",
    re.IGNORECASE,
)
DAYLIGHT = {
    "天黑": r"天黑|入夜|天色变暗|天暗下来|明显昏暗",
    "天亮": r"白天|天亮|破晓|天色变亮|天蒙蒙亮",
}
LIGHTS = {
    "关灯": r"熄灭(?:指令|信号)?(?=$|及亮度|和亮度)|关(?:掉|闭)?[^，；。]{0,6}灯|(?:灯|LED)(?:光)?(?:关闭|熄灭|灭掉)|熄(?:灭|掉)?[^，；。]{0,5}灯",
    "开灯": r"点亮(?:指令|信号)?$|(?:打开|开启|点亮|开(?!关))[^，；。]{0,6}(?:灯|LED)|亮灯|(?:灯|LED)(?:光)?(?:亮起|点亮|开启|亮)",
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
_PART_ID = r"(?<![A-Za-z0-9_-])[A-Za-z]{2,}[0-9][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)*(?![A-Za-z0-9_-])"
_CORE_BEFORE = re.compile(
    r"(?:主控(?:芯片|模块)?|微控制器|MCU)\s*(?:选用|采用|使用|指定为|换成|改用|改为|用|为|是|选|[:：])?\s*$",
    re.IGNORECASE,
)
_CORE_AFTER = re.compile(
    r"\s*(?:的\s*)?(?:最小系统|(?:作为|用作|做|当)?主控|微控制器|MCU\b)", re.IGNORECASE
)


def controller_specs(text):
    wanted = {}
    for part in user_clauses(
        re.sub(r"(主控|微控制器|MCU)\s*[:：]", r"\1 ", text, flags=re.IGNORECASE)
    ):
        for m in re.finditer(_PART_ID, part):
            before, after = part[: m.start()], part[m.end() :]
            if negated(before) or not (
                _CORE_AFTER.match(after) or _CORE_BEFORE.search(before)
            ):
                continue
            if CHANGE.search(before):
                wanted.clear()
            wanted[m[0].upper()] = part
    return wanted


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
                match[0].upper() == model and not negated(name[: match.start()])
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
        state, evidence = _match(fact, inputs, outputs, names, checks, lowering)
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
