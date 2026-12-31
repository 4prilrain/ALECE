"""Validate a bounded state table. No model text is executable or used as C identifiers."""

import re
from decimal import Decimal
from unicodedata import normalize

from . import key_inputs
from .circuit import fields, require
from .synthesis import STRING, array, obj

NUMBER = {"type": "integer"}
SCHEMA = array(
    obj(
        lit=array(STRING),
        events=array(
            obj(
                key=STRING,
                edge={"type": "string", "enum": ["press", "release"]},
                target=NUMBER,
            )
        ),
        after_ms=NUMBER,
        target=NUMBER,
    )
)
PROMPT = """
在同一对象添加 program 数组，用按键和指示灯真实位号表达用户要求的全部动作，不得传代码。
每项是一个状态，字段为 lit（本状态点亮的灯位号数组，其余灯全灭），
events（数组，每项含 key 按键位号、edge 为 press 按下或 release 松开、target 为目标状态序号），
after_ms（进入此状态后等待的整数毫秒），target（到时自动进入的状态序号）。
数组从0编号。状态0为上电等待，灯全灭，无定时，events 必须包含能启动操作的 press 事件。没有定时写 after_ms=0,target=-1。
未列的按键事件不改变状态，计时不中断。重新进入状态会重新开始计时。
1至16个状态，全部可达。计时时长只能换算用户实际指定的值。全部普通按键和灯须有用途，
不把复位和下载键当用户按键。请核对每一条 checks。不能完整表达、需要其他外设或补件时给 program:[]。
未指定跳过等待时，定时期间不能通过按键直接触发到时结果。未规定的操作保持原状态和定时进度。
重新进入定时状态会把起点重置。若用户说到时后按键重新开始，等待中不应提前重置计时，必须保留到时后的再次触发。
"""


def empty_review(description):
    """Expose the same behavior constraints used to test a newly proposed table."""
    guide = (
        "\n原动作表为空。重新提交完整 program。状态序号从 0 起。events 写当前状态下的输入，不是进入它的条件。"
        "状态 0 是上电待操作，灯全灭、after_ms=0、target=-1，events 必须有能进入其他状态的 press。"
        "定时状态是 after_ms>0 的状态，只有超时才自动进入该行的 target。任何按键事件的 target 都立即生效。"
        "先在内部依次演算初次按下、中途按下和松开、超时、超时后再次操作。所有状态都必须从 0 可达。"
    )
    if durations(description) and not manual_override(description):
        guide += "在定时中途按键不得直接触发到时结果。"
        if not restart_during(description):
            guide += (
                "未规定中途动作的定时状态 events 应为空数组，重新进入会重置截止时间。"
                "这不适用于上电待操作或需要响应按键的到时状态。"
            )
        if rearm_after(description):
            guide += (
                "当用户要求到时后按一下立刻重新计时时，逐项对照两次 press 的 target。"
                "首次按下和到时后再次按下都要直接进入同一个 after_ms>0 的定时状态。"
                "若到时按下返回上电待操作状态，就需要多按一次，未实现要求。"
            )
    return guide


def rejected_table(states, description, *, check_cycle=True):
    """Feed back a bounded trace of actual answers, never fabricate states or edits."""
    if type(states) is not list or not 1 <= len(states) <= 16:
        return {}
    for index, state in enumerate(states):
        if (
            type(state) is not dict
            or set(state) != set(SCHEMA["items"]["required"])
            or type(state["lit"]) is not list
            or len(state["lit"]) > 16
            or any(type(s) is not str or len(s) > 32 for s in state["lit"])
            or type(state["events"]) is not list
            or len(state["events"]) > 32
            or type(state["target"]) is not int
            or type(state["after_ms"]) is not int
            or not 0 <= state["after_ms"] <= 604800000
            or not (
                0 <= state["target"] < len(states)
                if state["after_ms"]
                else state["target"] == -1
            )
        ):
            return {}
        if check_cycle and (
            len(set(state["lit"])) != len(state["lit"])
            or any(
                not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*", ref) for ref in state["lit"]
            )
            or (
                state["after_ms"]
                and (state["after_ms"] < 100 or state["target"] == index)
            )
        ):
            return {}
        seen = set()
        for event in state["events"]:
            if (
                type(event) is not dict
                or set(event) != {"key", "edge", "target"}
                or type(event["key"]) is not str
                or len(event["key"]) > 32
                or event["edge"] not in ("press", "release")
                or type(event["target"]) is not int
                or not 0 <= event["target"] < len(states)
            ):
                return {}
            if check_cycle:
                edge = (event["key"], event["edge"])
                if edge in seen or not re.fullmatch(
                    r"[a-zA-Z][a-zA-Z0-9_]*", event["key"]
                ):
                    return {}
                seen.add(edge)
    invalid = timed_bypass(states, description)
    faults = start_faults(states)
    if rearm_after(description) and not any(
        state["after_ms"]
        and any(
            e["edge"] == "press" and e["target"] == i
            for e in states[state["target"]]["events"]
        )
        and any(e["edge"] == "press" and e["target"] == i for e in states[0]["events"])
        for i, state in enumerate(states)
    ):
        faults.append("首次按下与到时后再次按下未能直接进入同一计时状态")
    if check_cycle:
        faults.extend(cycle_faults(states, description))
    if not (invalid or faults):
        return {}
    return {
        "submitted": states,
        "start_faults": faults,
        "timing_conflicts": list(event_evidence(states, invalid)),
    }


def start_faults(states):
    """Describe errors on the submitted machine, never synthesize transitions."""
    if not isinstance(states, list) or not states or not isinstance(states[0], dict):
        return []
    first = states[0]
    faults = []
    if first.get("lit"):
        faults.append("上电等待时仍有点亮的灯")
    if first.get("after_ms"):
        faults.append("上电等待时定时器已启动")
    events = first.get("events")
    if not isinstance(events, list) or not any(
        isinstance(e, dict)
        and e.get("edge") == "press"
        and type(e.get("target")) is int
        and 0 < e["target"] < len(states)
        for e in events
    ):
        faults.append("状态 0 没有能进入其他有效状态的按下事件，第一次按下无法开始")
    return faults


def cycle_faults(states, description):
    """For one explicit repeating countdown, trace the first press through rearm.

    A reachable terminal state alone doesn't prove the interval survives release
    of the button, or that the next press actually starts the next full wait.
    """
    if (
        not delayed_indication(description)
        or manual_override(description)
        or restart_during(description)
        or re.search(
            r"暂停|恢复|继续计时|取消|清零|长按|双击|倒数切换|pause|resume|cancel|hold|double",
            description,
            re.IGNORECASE,
        )
    ):
        return []
    keys = {event["key"] for s in states for event in s["events"]}
    lights = {ref for state in states for ref in state["lit"]}
    if len(keys) != 1 or len(lights) != 1:
        return []
    first = next((e for e in states[0]["events"] if e["edge"] == "press"), None)
    if first is None:
        return []
    selected = first["target"]
    state = states[selected]
    if state["after_ms"] not in durations(description):
        return [f"首次按下进入状态 {selected}，没有直接开始用户指定时长的计时"]
    faults = []
    if state["lit"]:
        faults.append(f"状态 {selected} 等待时已点亮到时提示灯")
    for event in state["events"]:
        faults.append(
            f"状态 {selected} 的 {event['key']} {event['edge']} 会在到时前进入状态 {event['target']}，未保留本轮计时进度"
        )
    end = state["target"]
    if set(states[end]["lit"]) != lights:
        faults.append(f"状态 {selected} 到时进入状态 {end}，未点亮提示灯")
    return faults


UNITS = {
    "毫秒": 1,
    "ms": 1,
    "秒": 1000,
    "秒钟": 1000,
    "s": 1000,
    "sec": 1000,
    "second": 1000,
    "seconds": 1000,
    "分": 60000,
    "分钟": 60000,
    "min": 60000,
    "minute": 60000,
    "minutes": 60000,
    "小时": 3600000,
    "h": 3600000,
    "hour": 3600000,
    "hours": 3600000,
}
DURATION = re.compile(
    r"(?<![.\d+\-])([0-9]{1,9}(?:\.[0-9]{1,3})?)\s*("
    + "|".join(sorted(UNITS, key=len, reverse=True))
    + r")(?![a-zA-Z])"
)


def durations(text):
    """Only explicit wall-clock intervals in the user's own words are evidence."""
    return {
        int(ms)
        for value, unit in DURATION.findall(normalize("NFKC", text).lower())
        if (ms := Decimal(value) * UNITS[unit]) == int(ms) and ms > 0
    }


class TimingConflict(ValueError):
    """Structurally valid actions which contradict a required wait."""

    def __init__(self, conflicts):
        self.invalid = set(conflicts)
        super().__init__("；".join(conflicts.values()) + "，不能跳过用户指定的等待时间")


class PrematureIndication(ValueError):
    """A valid state graph has at least one identical alert lit while waiting."""

    def __init__(self, states):
        self.early = {
            ref: [i for i, s in enumerate(states) if s["after_ms"] and ref in s["lit"]]
            for ref in sorted({r for s in states if s["after_ms"] for r in s["lit"]})
        }
        super().__init__("相同型号的到时提示灯在等待中已点亮，须按用户要求核实亮灯时机")


class ServiceEvents(ValueError):
    """The state table uses a physically identified maintenance switch."""

    def __init__(self, conflicts):
        self.conflicts = conflicts
        first = conflicts[0]
        purpose = {"reset": "复位", "download": "下载", "download_aux": "辅助下载"}
        kind = purpose.get(first["kind"], "维护")
        super().__init__(
            f"状态 {first['state']} 使用的 {first['switch']} 实接到 "
            f"{first['pin']}（{first['net']}），属于{kind}控制。"
            "请核对开关用途和实接端点，不能把维护键当用户输入"
        )


def service_events(states, controls):
    """Report the observed path. A different switch is not necessarily suitable."""
    by_key = {
        path["switch"]: {"pin": pin, **path}
        for pin, path in controls.items()
        if path.get("switch")
    }
    if not by_key:
        return []
    conflicts = []
    for index, state in enumerate(states):
        if type(state) is not dict or type(state.get("events")) is not list:
            return []
        if len(state["events"]) > 32:
            return []
        for event in state["events"]:
            if type(event) is not dict or type(event.get("key")) is not str:
                return []
            if path := by_key.get(event["key"]):
                conflicts.append({"state": index, **path})
    return conflicts


def preserve_service_actions(before, after, conflicts):
    """A mistaken switch reference cannot justify dropping or merging actions."""
    require(len(before) == len(after), "纠正维护键引用时须保留全部动作状态")
    for old, new in zip(before, after, strict=True):
        require(
            all(old[k] == new[k] for k in ("after_ms", "target"))
            and sorted(old["lit"]) == sorted(new["lit"]),
            "纠正维护键引用时须保留灯光、等待时间与到时目标",
        )

    def paths(states):
        result = {}
        for i, row in enumerate(states):
            for event in row["events"]:
                result.setdefault(event["key"], []).append(
                    (i, event["edge"], event["target"])
                )
        return {key: sorted(events) for key, events in result.items()}

    original, updated = paths(before), paths(after)
    service = {item["switch"] for item in conflicts}
    require(
        all(updated.get(k) == original[k] for k in original.keys() - service)
        and sorted(original.values()) == sorted(updated.values()),
        "维护键引用须逐键纠正，不能合并按键、删除事件或改动其他操作",
    )


class MissingActions(ValueError):
    """Report actual unhandled parts, including outputs sharing a part number."""

    def __init__(self, inputs, outputs):
        self.inputs = sorted(inputs)
        self.outputs = sorted(outputs)
        missing = []
        if self.inputs:
            missing.append("没有输入事件的按键 " + "、".join(self.inputs))
        if self.outputs:
            missing.append("所有状态均未点亮的指示灯 " + "、".join(self.outputs))
        super().__init__("动作表遗漏按键或指示灯，" + "，".join(missing))


NEGATIVE = re.compile(
    r"不|别|禁止|避免|防止|无需|勿|严禁|\b(?:no|not|never|without|cannot|avoid|prevent|forbid)\b|n['’]t",
    re.IGNORECASE,
)
RESTART = re.compile(
    r"(?:期间|过程中|中途|计时中|完成前|到时前|到点前|随时).{0,22}?(?:重启|重新计时|重新开始|重置|重计|从头)|"
    r"\b(?:restart|reset)\w*.{0,36}?\b(?:during|while|at any time|midway)\b|"
    r"\b(?:during|while|midway|at any time)\b.{0,40}?\b(?:restart|reset)\w*",
    re.IGNORECASE,
)


def restart_intent(description):
    """An unrelated instruction such as 'no sound' may follow the timing rule."""
    intent = None
    for sentence in re.split(r"[。；;.!！?？\n]", description):
        for match in RESTART.finditer(sentence):
            start, end = match.span()
            left = re.split(r"[,，]", sentence[:start])[-1]
            right = re.split(r"[,，]", sentence[end:])[0]
            if NEGATIVE.search(left + match[0] + right):
                return False
            intent = True
    return intent


def restart_during(description):
    return restart_intent(description) is True


def rearm_after(description):
    for sentence in re.split(r"[。；;.!！?？\n]", description):
        match = re.search(
            r"(?:亮(?:起|了)?|时间到(?:了)?|到时|结束|完成|到点)"
            r"(?:(?:之|以)?后.{0,16}?(?:按|点|触发)|[,， ]*再按).{0,12}?(?:重新|重启|再计|重计|新一轮|从头)|"
            r"(?:after|once|when).{0,32}?(?:light|led|time|timer|countdown).{0,48}?"
            r"(?:press|push|tap).{0,24}?(?:restart|start again|start over)",
            sentence,
            re.IGNORECASE,
        )
        if match and not NEGATIVE.search(match[0]):
            return True
    return False


def state_entries(states):
    """Index a validated zero-based table by destination, including re-entry."""
    entries = {
        str(i): {
            "lit": list(s["lit"]),
            "after_ms": s["after_ms"],
            "entered_by": ["power_on"] if i == 0 else [],
        }
        for i, s in enumerate(states)
    }
    for i, state in enumerate(states):
        for event in state["events"]:
            entries[str(event["target"])]["entered_by"].append(
                f"{i}:{event['key']}.{event['edge']}"
            )
        if state["after_ms"]:
            entries[str(state["target"])]["entered_by"].append(f"{i}:timeout")
    return entries


def event_evidence(states, invalid):
    """Replay one stable edge halfway through each conflicting wait, in milliseconds."""
    for i, key, edge in sorted(invalid):
        state = states[i]
        event = next(e for e in state["events"] if (e["key"], e["edge"]) == (key, edge))
        elapsed = state["after_ms"] // 2
        target = states[event["target"]]
        lights = set(states[state["target"]]["lit"]) - set(state["lit"])
        yield {
            "state": i,
            "key": key,
            "edge": edge,
            "before": event["target"],
            "elapsed_ms": elapsed,
            "delayed_lights": sorted(lights),
            "without_event_ms": state["after_ms"],
            "with_event_ms": elapsed
            if lights.intersection(target["lit"])
            else elapsed + target["after_ms"],
        }


def timed_bypass(states, description, *, check_restart=True):
    """Find an input that immediately produces the explicitly delayed light."""
    countdown = re.search(
        r"时间到|到时|到点|倒计时|计时结束|计时满|计时完成|定时结束|countdown|when (?:time|timer)|time(?:r)? (?:is up|ends|expires)",
        description,
        re.IGNORECASE,
    ) and not manual_override(description)
    restart = restart_intent(description)
    protect = check_restart and (
        restart is False or (rearm_after(description) and restart is None)
    )
    conflicts = {}
    for i, state in enumerate(states):
        if not state["after_ms"]:
            continue
        delayed = set(states[state["target"]]["lit"]) - set(state["lit"])
        for event in state["events"]:
            overlap = delayed.intersection(states[event["target"]]["lit"])
            if countdown and overlap:
                conflicts[i, event["key"], event["edge"]] = (
                    f"状态 {i} 的 {event['key']} {event['edge']} 会让 {','.join(sorted(overlap))} 提前点亮"
                )
            elif (
                protect
                and delayed
                and (
                    event["target"] == i
                    or (
                        states[event["target"]]["after_ms"] == state["after_ms"]
                        and states[event["target"]]["target"] == state["target"]
                        and set(states[event["target"]]["lit"]) == set(state["lit"])
                    )
                )
            ):
                conflicts[i, event["key"], event["edge"]] = (
                    f"状态 {i} 的 {event['key']} {event['edge']} 会重置计时起点，"
                    "等待中的按键不应推迟到时结果"
                )
    return conflicts


def manual_override(description):
    """A prohibition on skipping the wait is not permission to skip it."""
    for clause in re.split(r"[，。；,;.!！?？\n]", description):
        if NEGATIVE.search(clause):
            continue
        if re.search(
            r"提前(?:结束|点亮|亮灯|亮起|跳到)|跳过(?:计时|倒计时|等待)|手动(?:结束|点亮|切换)|"
            r"立即(?:结束|点亮)|强制(?:结束|点亮)|测试灯|"
            r"\bskip (?:the )?(?:timer|countdown|wait)|\b(?:light|finish|end|stop) (?:it )?early\b|"
            r"\bmanual override\b",
            clause,
            re.IGNORECASE,
        ):
            return True
    return False


def validate(
    states, inputs, outputs, description, *, check_restart=True, controls=None
):
    require(type(states) is list and 1 <= len(states) <= 16, "缺少可核对的动作表")
    if controls and (conflicts := service_events(states, controls)):
        raise ServiceEvents(conflicts)
    require(
        0 < len(inputs) <= 16 and 0 < len(outputs) <= 16, "未核实全部输入与灯光输出"
    )
    used_keys, used_lights, delays = set(), set(), set()
    links = []

    def valid(target):
        return type(target) is int and 0 <= target < len(states)

    for i, state in enumerate(states):
        fields(state, "lit", "events", "after_ms", "target")
        lit, events = state["lit"], state["events"]
        require(
            type(lit) is list
            and len(lit) <= len(outputs)
            and all(type(r) is str and r in outputs for r in lit)
            and len(set(lit)) == len(lit),
            "未核实灯光位号",
        )
        used_lights.update(lit)
        require(
            type(events) is list and len(events) <= 2 * len(inputs), "按键事件不完整"
        )
        seen = set()
        targets = set()
        for event in events:
            fields(event, "key", "edge", "target")
            key, edge = event["key"], event["edge"]
            require(
                type(key) is str
                and key in inputs
                and edge in ("press", "release")
                and (key, edge) not in seen
                and valid(event["target"]),
                "按键事件重复或目标不符",
            )
            used_keys.add(key)
            seen.add((key, edge))
            targets.add(event["target"])
        delay, target = state["after_ms"], state["target"]
        require(
            type(delay) is int
            and type(target) is int
            and (
                (delay == 0 and target == -1)
                or (100 <= delay <= 604800000 and valid(target) and target != i)
            ),
            "定时动作或范围不符",
        )
        require(
            i or (not lit and not delay and any(e[1] == "press" for e in seen)),
            "上电动作未核实",
        )
        if delay:
            targets.add(target)
            delays.add(delay)
        links.append(targets)
    if used_keys != set(inputs) or used_lights != set(outputs):
        raise MissingActions(set(inputs) - used_keys, set(outputs) - used_lights)
    require(delays == durations(description), "计时与用户指定时长不一致")
    reached = {0}
    for _ in states:
        reached |= set().union(*(links[n] for n in reached))
    require(len(reached) == len(states), "动作表存在无法到达的状态")
    conflicts = timed_bypass(states, description, check_restart=check_restart)
    if conflicts:
        raise TimingConflict(conflicts)
    if not check_restart or len(inputs) != 1 or len(delays) != 1:
        return
    if restart_during(description):
        require(
            any(
                state["after_ms"]
                and any(
                    event["edge"] == "press" and event["target"] == i
                    for event in state["events"]
                )
                for i, state in enumerate(states)
            ),
            "用户要求计时中再次按下可重置计时，动作表缺少这个操作",
        )
    if rearm_after(description):
        require(
            any(
                state["after_ms"]
                and set(states[state["target"]]["lit"]) - set(state["lit"])
                and any(
                    e["edge"] == "press" and e["target"] == i
                    for e in states[state["target"]]["events"]
                )
                and any(
                    e["edge"] == "press" and e["target"] == i
                    for e in states[0]["events"]
                )
                for i, state in enumerate(states)
            ),
            "到时提示后缺少按下同一按键再次开始完整计时的动作",
        )


def delayed_indication(description):
    """Use only the user's words, never an inferred display in a previous plan."""
    return bool(
        len(durations(description)) == 1
        and rearm_after(description)
        and re.search(
            r"(?:时间到|到时|结束|到点|完成).{0,8}?(?:亮|点亮)|(?:time is up|expires).{0,25}(?:light|led)",
            description,
            re.IGNORECASE,
        )
        and not re.search(
            r"状态灯|进度|闪|分段|交替|运行灯|提前|常亮|另一|时间内|指示计时|status|progress|blink|during|before",
            description,
            re.IGNORECASE,
        )
    )


def indication_scope(description):
    """Keep the same requirements boundary from planning to the bill."""
    if not re.search(r"灯|亮|熄灭|led\b|light", description, re.IGNORECASE):
        return ""
    rule = (
        "逐项对照用户原话中的灯光用途、数量、触发条件和禁止条件。"
        "开始、等待、结束等内部状态不等于用户要求独立指示或显示。"
        "不可把早期设想的状态灯、闪烁或进度显示当作用户需求。"
        "用户明确要求的指示、独立控制、数量和效果全部保留。"
    )
    if delayed_indication(description):
        rule += "核对到时点亮与再次触发的先后关系。勿把到时提示提前到等待期间。"
    return rule


def verify_indication(states, outputs, description):
    """Only guard identical, confirmed indicators when their sole requested use is delayed."""
    if (
        len(outputs) < 2
        or len({row["mpn"] for row in outputs}) != 1
        or not delayed_indication(description)
    ):
        return
    if any(s["after_ms"] and s["lit"] for s in states):
        raise PrematureIndication(states)


def indication_coverage(states, outputs, description):
    """Describe the submitted table, even when the circuit is not yet compilable."""
    if not outputs or type(states) is not list or len(states) > 16:
        return {}
    if any(
        type(s) is not dict
        or type(s.get("lit")) is not list
        or any(type(r) is not str for r in s["lit"])
        or type(s.get("after_ms")) is not int
        or type(s.get("target")) is not int
        for s in states
    ):
        return {}
    waiting = [i for i, state in enumerate(states) if state["after_ms"] > 0]
    return {
        "observed_models": outputs,
        "lit_in_draft": {
            ref: [i for i, state in enumerate(states) if ref in state["lit"]]
            for ref in outputs
        },
        "waiting": waiting,
        "timeout_targets": [states[i]["target"] for i in waiting],
        "same_model_delayed_only": len(outputs) >= 2
        and len(set(outputs.values())) == 1
        and delayed_indication(description),
        "check": (
            "按原话核实每个灯在可达状态中的用途。状态序号和点亮情况来自待审原表。"
            "每个实物灯都要在符合用户要求的时刻点亮，不能以全程熄灭消除提前点亮。"
            "物料用途不能新增用户未提及的显示要求，保留用户要求的所有动作和时长。"
        ),
    }


def summary(states):
    lines = []
    for i, state in enumerate(states):
        label = "上电" if not i else f"状态 {i}"
        light = "点亮 " + "、".join(state["lit"]) if state["lit"] else "灯灭"
        actions = [
            ("按下 " if e["edge"] == "press" else "松开 ")
            + e["key"]
            + f" → {e['target']}"
            for e in state["events"]
        ]
        if delay := state["after_ms"]:
            amount, unit = (
                (delay / 60000, "分钟") if delay % 60000 == 0 else (delay / 1000, "秒")
            )
            actions.append(f"{amount:g} {unit}后 → {state['target']}")
        lines.append(" · ".join([label + ("（0）" if not i else ""), light, *actions]))
    return lines


def header(states, inputs, outputs, *, combined=False):
    """Render integers only. The exact same state machine can run in a host test."""
    if combined:
        from . import button_events

        require(
            button_events.classify(states, inputs, "") == "combined",
            "同次采样存在相互冲突的事件",
        )
    comment = (
        "// All stable events commute. Publish only the final LED mask."
        if combined
        else "// A due timer wins; otherwise take at most one transition in physical key order."
    )
    edge = (
        """            int next = s->edge[2u*k + ((down & mask) ? 0u : 1u)];
            if (next >= 0) {
                target = next;
                s = &states[next];
            }"""
        if combined
        else "            if (target < 0) target = s->edge[2u*k + ((down & mask) ? 0u : 1u)];"
    )
    rows = []
    for state in states:
        lights = sum(1 << i for i, ref in enumerate(outputs) if ref in state["lit"])
        events = {(e["key"], e["edge"]): e["target"] for e in state["events"]}
        targets = ", ".join(
            str(events.get((key, edge), -1))
            for key in inputs
            for edge in ("press", "release")
        )
        rows.append(
            f"    {{{lights}u, {state['after_ms']}u, {state['target']}, {{{targets}}}}}"
        )
    return (
        "#pragma once\n#include <stdint.h>\n"
        f"#define INPUT_COUNT {len(inputs)}u\n#define LIGHT_COUNT {len(outputs)}u\n"
        + """#define FILTER_MS 25u
typedef struct {
    uint32_t lights, delay_ms;
    int8_t timeout, edge[2 * INPUT_COUNT];
} state_t;
typedef struct {
    unsigned state;
    uint32_t sample, stable, armed;
    uint64_t entered, changed[INPUT_COUNT];
} control_t;
static const state_t states[] = {
"""
        + ",\n".join(rows)
        + """
};

// Use monotonic milliseconds. Ignore keys held at boot until a stable release.
"""
        + comment
        + """
static inline uint32_t control_step(control_t *c, uint64_t now, uint32_t down) {
    const state_t *s = &states[c->state];
    int target = (s->delay_ms && now - c->entered >= s->delay_ms) ? s->timeout : -1;
    for (unsigned k = 0; k < INPUT_COUNT; ++k) {
        uint32_t mask = 1u << k;
        if ((down ^ c->sample) & mask) {
            c->changed[k] = now;
            c->sample ^= mask;
        }
        if (now - c->changed[k] < FILTER_MS) continue;
        if (!(c->armed & mask)) {
            if (!(down & mask)) c->armed |= mask;
            continue;
        }
        if ((down ^ c->stable) & mask) {
            c->stable ^= mask;
"""
        + edge
        + """
        }
    }
    if (target >= 0) {
        c->entered = now;
        c->state = (unsigned)target;
    }
    return states[c->state].lights;
}
"""
    )


def main(inputs, outputs, setup, high=()):
    keys = ", ".join(f"GPIO_NUM_{pin}" for pin in inputs.values())
    lamps = ", ".join(f"GPIO_NUM_{p['gpio']}" for p in outputs.values())
    active = ", ".join(str(p["active_level"]) for p in outputs.values())
    return (
        """// Review the PCB and actual polarities before any hardware test.
#include "control.h"
#include "driver/gpio.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
"""
        + f"static const gpio_num_t keys[INPUT_COUNT] = {{{keys}}};\n"
        + f"static const gpio_num_t lamps[LIGHT_COUNT] = {{{lamps}}};\n"
        + f"static const unsigned active[LIGHT_COUNT] = {{{active}}};\n"
        + """
void app_main(void) {
"""
        + setup
        + """
    for (unsigned i = 0; i < LIGHT_COUNT; ++i) {
        ESP_ERROR_CHECK(gpio_reset_pin(lamps[i]));
        ESP_ERROR_CHECK(gpio_set_level(lamps[i], !active[i]));
        ESP_ERROR_CHECK(gpio_set_pull_mode(lamps[i], GPIO_FLOATING));
        ESP_ERROR_CHECK(gpio_set_direction(lamps[i], GPIO_MODE_OUTPUT));
    }
"""
        + (
            key_inputs.setup(inputs, high)
            if high
            else """    gpio_config_t cfg = {.mode = GPIO_MODE_INPUT, .pull_up_en = GPIO_PULLUP_ENABLE};
    for (unsigned i = 0; i < INPUT_COUNT; ++i) cfg.pin_bit_mask |= 1ULL << keys[i];
    ESP_ERROR_CHECK(gpio_config(&cfg));
"""
        )
        + """    control_t control = {0};
    uint32_t current = 0;
    for (;;) {
        uint32_t down = 0;
        for (unsigned i = 0; i < INPUT_COUNT; ++i)
            if ("""
        + key_inputs.pressed(high, "i")
        + """) down |= 1u << i;
        uint32_t next = control_step(&control, (uint64_t)esp_timer_get_time() / 1000u, down);
        for (unsigned i = 0; i < LIGHT_COUNT; ++i) {
            uint32_t bit = 1u << i;
            if ((current ^ next) & bit)
                ESP_ERROR_CHECK(gpio_set_level(lamps[i], (next & bit) ? active[i] : !active[i]));
        }
        current = next;
        vTaskDelay(1);
    }
}
"""
    )
