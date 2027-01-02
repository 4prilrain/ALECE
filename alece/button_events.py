"""Prove which same-sample events can safely be combined in a state machine."""

import re
from itertools import combinations, product
from unicodedata import normalize

from .circuit import require

PROMPT = """
检查同一个采样时刻出现多个按键变化的情况。用户要求各键独立时，按住其中一个键再按或松开另一个，不能改变前者的灯。逐个追踪同时按下、同时松开和一按一松。无定时且不同键事件从每个状态按任一顺序执行都到达同一状态时，固件会依次处理该次采样的全部稳定变化，最后一次性更新指示灯。其余情况为定时到期优先，其次只处理一个有效事件，不能借此忽略用户明确要求的同时操作。
若需要同时操作而当前表不满足，须修订完整表并保留全部功能。严格同时触发的时间窗、多路独立定时、长按检测不能由普通边沿事件冒充，不能实现时明确指出阻断项。
"""

_KEY = r"(?:按钮|按键|开关|键|人|手|buttons?|keys?|switch(?:es)?)"
_SIMULTANEOUS = re.compile(
    rf"(?:同时|一起|一齐|一同|同步).{{0,6}}(?:按|松|放开)|"
    rf"(?:按住|按下|松开).{{0,14}}(?:同时|一起|一齐)|"
    rf"{_KEY}.{{0,12}}(?:互不影响|同时操作|独立操作|各自独立)|"
    rf"(?:组合键|多键并发|按键组合)|"
    rf"\b(?:press|release|hold|push)\w*\b.{{0,42}}\b(?:together|at once|simultaneously|at the same time)\b|"
    rf"\b(?:simultaneously|independent(?:ly)?)\b.{{0,30}}\b(?:press|hold|release|buttons?|keys?)\b",
    re.IGNORECASE,
)
_DIRECT = re.compile(
    r"对应|各自|分别控制|各管|各控制|互不影响|一一对应|各管各|each|respective|corresponding|independently",
    re.IGNORECASE,
)
_HELD = re.compile(
    r"松(?:开|手)?.{0,12}(?:熄|灭|关)|放开.{0,10}(?:熄|灭|关)|"
    r"release.{0,20}(?:off|dark)|(?:off|dark).{0,24}release|only while (?:pressed|held)",
    re.IGNORECASE,
)
_TOO_PRECISE = re.compile(
    r"(?:必须|仅在|只能|要求|严格|恰好|精确).{0,5}(?:同时|同一时刻).{0,6}按|"
    r"(?:同一时刻|同时).{0,4}按.{0,8}(?:才算|误差|以内)|"
    r"(?:exactly|strictly) (?:together|simultaneously)|within \d+ ?ms of each other",
    re.IGNORECASE,
)


def classify(states, inputs, description):
    """Use existing, validated table transitions. Never synthesize missing actions."""
    require(states and inputs, "没有可核对的状态或输入")
    text = normalize("NFKC", description)
    keys = sorted(inputs)
    requested = bool(_SIMULTANEOUS.search(text))
    direct = bool(_DIRECT.search(text) and _HELD.search(text))
    if len(keys) < 2:
        require(not requested, "需要同时操作的多个独立按键，不能只提供一个")
        if (
            re.search(
                r"(?:松(?:开|手)?|放开|释放|断开).{0,10}(?:熄|灭|关灯|关闭(?:指示)?灯)|"
                r"release\w*.{0,20}(?:off|dark)|(?:off|dark).{0,24}release|only while (?:pressed|held)",
                text,
                re.IGNORECASE,
            )
            and re.search(
                r"(?:按住|按下|闭合).{0,14}(?:亮|点灯|开灯)|only while (?:pressed|held)|(?:press|hold).{0,18}(?:lights? up|turns? on)",
                text,
                re.IGNORECASE,
            )
            and not re.search(
                r"切换|翻转|延时|定时|秒|长按|闪烁|不.{0,4}(?:亮|熄|灭|关灯)|toggle|blink|delay|timer|never|not (?:turn|light)",
                text,
                re.IGNORECASE,
            )
        ):
            edges = [
                {(e["key"], e["edge"]): e["target"] for e in s["events"]}
                for s in states
            ]
            key = keys[0]
            require(
                not states[0]["lit"] and not any(s["after_ms"] for s in states),
                "按住亮灯、松开熄灭需要灭灯初态和按键边沿控制",
            )
            for i, row in enumerate(edges):
                require(
                    states[row.get((key, "press"), i)]["lit"]
                    and not states[row.get((key, "release"), i)]["lit"],
                    f"状态 {i} 的 {key} 必须按下亮灯、松开熄灭",
                )
        return "priority"
    require(
        not _TOO_PRECISE.search(text), "动作表无法证明按下时间窗，不能用同轮采样代替"
    )
    if any(s["after_ms"] for s in states):
        require(
            not (requested or direct),
            "该动作表的定时到期优先，无法保证多键独立同时操作",
        )
        return "priority"
    edges = [{(e["key"], e["edge"]): e["target"] for e in s["events"]} for s in states]

    def step(i, key, edge):
        return edges[i].get((key, edge), i)

    if direct:
        lamps = [set(s["lit"]) for s in states]
        owned = {k: lamps[step(0, k, "press")] for k in keys}
        require(
            all(owned.values())
            and all(a.isdisjoint(b) for a, b in combinations(owned.values(), 2)),
            "逐键按下时应点亮各自的灯，不得无响应或共用同一输出",
        )
        for i, lit in enumerate(lamps):
            for k, group in owned.items():
                for edge, wanted in (("press", lit | group), ("release", lit - group)):
                    actual = lamps[step(i, k, edge)]
                    require(
                        actual == wanted,
                        f"状态 {i} 的 {k} {edge} 导致亮灯 {sorted(actual)}，与按住各自亮、松开各自灭冲突",
                    )
    # Pairwise commutation on every state proves order independence for
    # any subset of debounced events, including mixed presses and releases.
    for left, right in combinations(keys, 2):
        for i, a, b in product(
            range(len(states)), ("press", "release"), ("press", "release")
        ):
            x = step(step(i, left, a), right, b)
            y = step(step(i, right, b), left, a)
            if x != y:
                require(
                    not (requested or direct),
                    f"状态 {i} 下 {left} {a} 和 {right} {b} 的先后顺序会分别产生状态 {x} 和 {y}，无法保证同时操作",
                )
                return "priority"
    return "combined"


def lamp_pairs(states, inputs, outputs):
    """Only return unambiguous one-to-one, press-and-hold light assignments."""
    if (
        not states
        or states[0]["lit"]
        or len(inputs) < 2
        or len(inputs) != len(outputs)
        or len(set(inputs)) != len(inputs)
        or len(set(outputs)) != len(outputs)
        or set(inputs).intersection(outputs)
        or any(s["after_ms"] for s in states)
    ):
        return {}
    table = [{(e["key"], e["edge"]): e["target"] for e in s["events"]} for s in states]
    if any(
        len(row) != len(s["events"])
        or any(
            k not in inputs
            or e not in ("press", "release")
            or type(target) is not int
            or not 0 <= target < len(states)
            for (k, e), target in row.items()
        )
        or not set(s["lit"]) <= set(outputs)
        for row, s in zip(table, states, strict=True)
    ):
        return {}
    pairs = {}
    for key in inputs:
        group = states[table[0].get((key, "press"), 0)]["lit"]
        if len(group) != 1:
            return {}
        lamp = group[0]
        for i, row in enumerate(table):
            before = set(states[i]["lit"])
            if set(states[row.get((key, "press"), i)]["lit"]) != before | {lamp} or set(
                states[row.get((key, "release"), i)]["lit"]
            ) != before - {lamp}:
                return {}
        pairs[key] = lamp
    return (
        pairs
        if set(pairs.values()) == set(outputs)
        and classify(states, inputs, "") == "combined"
        else {}
    )


def description(mode):
    return (
        "同一轮采样中处理全部已消抖的按下与释放，核对过处理顺序不影响最终状态，按最终状态更新灯光。"
        if mode == "combined"
        else "同一轮采样中，定时到期优先，其次按 controls.json 中输入顺序处理一个有效事件。"
    )
