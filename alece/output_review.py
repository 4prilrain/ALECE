"""Evidence for an explicit model decision on an unused output bank.

A single pad labelled after itself is not permission to disconnect anything.
Prove the complete working path first. Only a supported, independently disabled
bank with no other physical or declared endpoint is eligible.
"""

import re
from collections import Counter
from copy import deepcopy

from . import (
    branch_review,
    codec_output,
    electrical,
    passive_repair,
    regulators,
    system_review,
)
from .circuit import fields, require
from .synthesis import STRING, array, obj

DISABLED = "@disabled_output"
MOVE = "独立声道错组"
LOAD = "输出串阻与负载触点"
LOAD_PROMPT = """
load_contacts 只列出原始实接和资料。由每个实查触点反向追踪至对应声道的实际驱动脚，结合 local.single_nets 核对串联器件是否真正位于电流路径中。
若有支路绕过串阻，判断如何仅调整该声道的负载触点。用同一条 fix 同时标明该触点和悬空的串阻物理脚，在 changes 中只提交需改接的触点，active=-1。不得改接地、使用新网、移走其他负载、调换左右或改动正确的一路。不能证明两条完整独立路径时 block。"""
MOVE_PROMPT = """
channel_trace 根据真实脚号反向追踪耳机座，分别列出 tip、ring 的实际负载链以及所有可选择的同组左右输出。sleeve 已单独接地。不能把两个左输出或两个右输出当成立体声，不能从网络名猜测左右。
核对原连接中已经符合声道的那条支路，保留其整组选择。仅当另一条支路确实接错输出时，可以在 changes 中成对移动它的源端。
对原错误脚提交 before=现有网络、after=@disabled_output，并对同组正确的空闲脚提交 before=NC、after=原网名。两条均为 active=-1。用同一 fix 标出两个源脚，不得移动耳机座、隔直电容、串联电阻或正确的一路。
不可使原有网络失去驱动，禁止把两脚接成并联或新建网络。若两路都不能证明则 block。"""
PROMPT = """
output_review 提供实查器件、已接通支路及另组输出的物理事实。occupied 中每条链按输出、隔直、串阻、耳机触点排列。逐脚对照声道、共地、用户用途、实际负载和可独立禁用条件。
若只有输出脚自己的名称占位，确无外接、预留及其他用途，且另一组完整承担所需输出，针对 placeholders 中各脚逐一提交 changes。before 填原占位网，after 填特殊值 @disabled_output，active=-1。用 fix 列明这些物理脚和依据，指出固件只能启用实际接线的组。缺乏证据时 block。
仅这里允许此特殊值，不许将接通的输出、用户要求或其他单端网改为 NC。不依赖 issues 声称已闲置。另行要求验证声道、禁用状态、插拔及假负载实测。
"""
RESERVED = re.compile(
    r"保留|预留|引出|测试点|另接|第二|另一|备用|两副|两组|两套|双耳机|双口|双路|多路|"
    r"[二两双多2]\s*(?:个|路|对|台|份|组|套|副|只|人)?\s*(?:有线|独立|立体声)?耳机|"
    r"线性输出|线路输出|监听口|扬声器|喇叭|平衡|麦克风|话筒|声道|[LR]OUT\d*|"
    r"headphones?\s*(?:x\s*2|pair\s*2)|(?:two|both|2|second|dual|multiple)\b|"
    r"speaker|reserve|spare|line[ -]?out|test[ -]?point|breakout|extra output|balanced|"
    r"TRRS|(?:^|\W)(?:J|U|P|CN|C|R)\d+\b",
    re.IGNORECASE,
)


def check_direct(record, items, *, playback=False):
    """An incomplete or crossed direct pair must not survive a rejected edit."""
    chips = [p for p in items if p["mpn"] in electrical.CODECS]
    jacks = [p for p in items if p["mpn"] in electrical.TRS]
    if not chips or not jacks:
        require(not playback, "播放动作缺少可核实的输出器件和耳机座")
        return
    paths = electrical.passive_headphone_paths(items)
    swapped = electrical.passive_headphone_paths(items, swapped=True)
    description = record["description"]
    if not playback:
        if (
            len(jacks) != 1
            or len(chips) != 1
            or not re.search(r"耳机|headphones?", description, re.IGNORECASE)
            or re.search(
                r"四段|麦克风|话筒|单声|反接|交换|TRRS|swap|reverse|mono|balanced",
                description,
                re.IGNORECASE,
            )
            or electrical.four_pole(description)
        ):
            return
        # A separate amplifier and its control circuitry need a different
        # review. Never mistake an incomplete direct branch for such a stage.
        if not (paths or swapped) and re.search(
            r"独立耳放|外置耳放|专用耳放|耳放芯片|(?:external|dedicated) headphone amp",
            " ".join(
                [
                    record["hardware"].get("audio", ""),
                    record["hardware"].get("topology", ""),
                ]
            ),
            re.IGNORECASE,
        ):
            return
    require(
        len(chips) == len(jacks) == 1 and not swapped,
        "耳机两路必须分别接左、右输出。请从实际插座触点反查两路隔直、串阻及输出脚，不能按网名判定。",
    )
    chip = chips[0]
    pair = codec_output.verified_pair(items, chip, paths)
    if playback:
        pins = electrical.named(chip)
        require(
            not any(
                pins[label]
                for index, labels in enumerate(electrical.CODECS[chip["mpn"]]["pairs"])
                if index != pair
                for label in labels
            ),
            "仍有额外输出用途，无法用单组驱动完成指定功能",
        )


def eligible(record, raw):
    description = record["description"]
    hardware = record["hardware"]
    if (
        not re.search(r"耳机|headphones?", description, re.IGNORECASE)
        or hardware.get("audio") in (None, "", "none")
        or electrical.four_pole(description)
        or RESERVED.search(description)
        or re.search(
            r"第二|另一路|预留|引出|双路|双耳机|扬声器输出|线路输出|第二组|dual|line[ -]?out|breakout",
            " ".join(
                [hardware["audio"], hardware.get("topology", "")]
                + [r["reason"] for r in record["assignments"]]
            ),
            re.IGNORECASE,
        )
    ):
        return None
    catalog, items = branch_review.inventory(record, raw)
    chips = [p for p in items if p["mpn"] in electrical.CODECS]
    jacks = [p for p in items if p["mpn"] in electrical.TRS]
    if len(chips) != 1 or len(jacks) != 1:
        return None
    chip, jack = chips[0], jacks[0]
    model = chip["mpn"]
    profile = electrical.CODECS[model]
    if (
        model not in codec_output.DRIVERS
        or len(profile["pairs"]) != 2
        or not electrical.PORT.fullmatch(jack["ref"])
        or [r["ref"] for r in raw["mechanical"]].count(jack["ref"]) != 1
        or any(p["mpn"] in electrical.SOUNDERS for p in items)
    ):
        return None
    return catalog, items, chip, jack


def inspect(record, raw, *, moved=False):
    if not (observed := eligible(record, raw)):
        return {}
    return paired_evidence(record, raw, observed, require_open=moved)


def paired_evidence(record, raw, observed, *, require_open):
    catalog, items, chip, jack = observed
    description = record["description"]
    model, ref = chip["mpn"], chip["ref"]
    profile = electrical.CODECS[model]
    paths = electrical.passive_headphone_paths(items)
    try:
        pair = codec_output.verified_pair(items, chip, paths)
    except ValueError:
        return {}
    parts = {p["ref"]: p for p in items}
    relevant = {p[k] for p in paths for k in ("ref", "jack", "capacitor", "resistor")}
    if any(
        not electrical.observed_part(parts[r], catalog[parts[r]["code"]])
        or any(parts[r][k].lower() in description.lower() for k in ("code", "mpn"))
        for r in relevant
    ) or any(s["pin"].split(".")[0] in relevant for s in raw["signals"]):
        return {}
    pins = {v: f"{ref}.{n}" for n, v in chip["labels"].items()}
    named = electrical.named(chip)
    counts = Counter(
        net.strip().upper() for p in items for net in p["pins"].values() if net
    )
    inactive = profile["pairs"][1 - pair]
    proposed = {}
    for label in inactive:
        net = named[label]
        if net is None:
            continue
        if (
            net.upper() != label
            or counts[label] != 1
            or any(label in s["role"].upper() for s in raw["signals"])
        ):
            return {}
        proposed[pins[label]] = {"before": net, "label": label, "loads": 0}
    if bool(proposed) == require_open:
        return {}
    contacts = electrical.TRS[jack["mpn"]]
    occupied = {}
    for path in paths:
        cap, series = path["capacitor"], path["resistor"]
        nets = set(parts[cap]["pins"].values()) | set(parts[series]["pins"].values())
        if (
            len(nets) != 3
            or nets & {None, "GND", *regulators.INPUT_5V, *regulators.OUTPUT_3V3}
            or any(system_review.power_label(n) or counts[n.upper()] != 2 for n in nets)
        ):
            return {}
        terminal = path["terminal"]
        occupied[terminal] = [
            pins[path["pin"]],
            cap,
            series,
            jack["ref"] + "." + contacts[terminal],
        ]
    return {
        "device": ref,
        "code": chip["code"],
        "model": model,
        "jack": jack["ref"],
        "sleeve_ground": jack["ref"] + "." + contacts["sleeve"],
        "occupied": occupied,
        "enabled_labels": profile["pairs"][pair],
        "inactive_pins": [pins[n] for n in inactive],
        "placeholders": proposed,
        "source": codec_output.DRIVERS[model](pair)["source"],
        "contacts_source": contacts["source"],
        "rule": "各输出组可独立禁止，未使用组须保持关闭，仍须实测上电静音和负载。",
    }


OPEN_PROMPT = """
open_channel 说明插座有一侧完全空接。核对原厂分组、插座端子、已通的一侧、独立实物和用户要求。不得按网名或初稿的文字猜脚号，不可把两组混用。
只有在另一侧确有独立的隔直和限流器件、同组输出与触点都能核实时才允许在 changes 中逐脚补全。保持已通侧和地不变。根据实查标签选择一个同组输出、两颗双端器件的全部脚及一个空触点，共六行，before=NC，active=-1。每个 available_nodes 名称恰用两次，分别组成三个独立节点。每个改动脚都列在 fix 中。缺证据或有用途冲突列 block，不得短接左右或占用备用输出。"""


def open_channel(record, raw):
    """Only one vacant side with an intact, matching peer and unambiguous bill."""
    if not (observed := eligible(record, raw)):
        return {}
    catalog, items, chip, jack = observed
    description = record["description"]
    if (
        passive_repair.FIXED.search(description)
        or re.search(
            r"单声|只听|左耳|右耳|反接|交换|耳放芯片|独立耳放|外置耳放|仅一侧|mono|left|right|swap|reverse|bypass|one ear",
            description,
            re.IGNORECASE,
        )
        or REQUIRES_STAGE.search(description)
        or re.search(
            r"(?:单独|外置|独立|外接|分立|另配)(?:耳放|耳机驱动|放大器)|耳放芯片|(?:external|dedicated|separate) headphone amp",
            " ".join(record["hardware"].get(k, "") for k in ("audio", "topology")),
            re.IGNORECASE,
        )
    ):
        return {}
    paths = electrical.passive_headphone_paths(items)
    if len(paths) != 1 or electrical.passive_headphone_paths(items, swapped=True):
        return {}
    peer = paths[0]
    profile = electrical.CODECS[chip["mpn"]]
    contacts = electrical.TRS[jack["mpn"]]
    labels = electrical.named(chip)
    if (
        sum(bool(labels[label]) for group in profile["pairs"] for label in group) != 1
        or peer["nominal_uf"] != profile["coupling_uF"]
        or peer["ohms"] != profile["series_ohm"]
        or jack["pins"][contacts["sleeve"]] != "GND"
    ):
        return {}
    side = "ring" if peer["terminal"] == "tip" else "tip"
    if jack["pins"][contacts[side]] is not None:
        return {}
    by_ref = {p["ref"]: p for p in items}
    roles = {ref: r["reason"] for r in record["assignments"] for ref in r["refs"]}
    vacant = [p for p in items if set(p["pins"].values()) == {None}]
    if len(vacant) != 2:
        return {}
    spare = {}
    for key, prefix, pattern in (
        ("capacitor", "C", r"隔直|耦合|coupling"),
        ("resistor", "R", r"串联|串阻|series"),
    ):
        other = by_ref[peer[key]]
        candidates = [
            p
            for p in vacant
            if re.fullmatch(prefix + r"\d+", p["ref"]) and p["code"] == other["code"]
        ]
        if len(candidates) != 1:
            return {}
        p = candidates[0]
        role = roles[p["ref"]]
        if (
            len(p["pins"]) != 2
            or not re.search(pattern, role, re.IGNORECASE)
            or not re.search(r"耳机|声道|headphone|channel", role, re.IGNORECASE)
            or re.search(
                r"预留|备用|不接|不装|可选|禁用|共用|并联|旁路|短接|改用|DNP|optional|shared|spare|bypass",
                role,
                re.IGNORECASE,
            )
            or re.search(
                r"左|left" if side == "ring" else r"右|right", role, re.IGNORECASE
            )
            or any(row["ref"] == p["ref"] for row in raw["mechanical"])
        ):
            return {}
        spare[p["ref"]] = {
            "role": role,
            "nominal": p["nominal"],
            "code": p["code"],
            "pins": list(p["pins"]),
        }
    relevant = [
        chip,
        jack,
        *vacant,
        by_ref[peer["capacitor"]],
        by_ref[peer["resistor"]],
    ]
    if any(
        not codec_output.verified_component(p)
        or not electrical.observed_part(p, catalog[p["code"]])
        or any(p[k].lower() in description.lower() for k in ("code", "mpn"))
        or any(s["pin"].split(".")[0] == p["ref"] for s in raw["signals"])
        for p in relevant
    ):
        return {}
    pads = {label: chip["ref"] + "." + n for n, label in chip["labels"].items()}
    occupied = {net.upper() for p in items for net in p["pins"].values() if net}
    available = [f"LINK{i}" for i in range(1, 1000) if f"LINK{i}" not in occupied][:3]
    if len(available) != 3:
        return {}
    return {
        "device": chip["ref"],
        "jack": jack["ref"],
        "groups": [
            [
                {"label": label, "pin": pads[label], "net": labels[label] or "NC"}
                for label in group
            ]
            for group in profile["pairs"]
        ],
        "peer": peer,
        "vacant_passives": spare,
        "contact": jack["ref"] + "." + contacts[side],
        "terminal": side,
        "available_nodes": available,
        "source": profile["source"],
        "order": profile["output_path"],
        "contact_source": contacts["source"],
    }


def open_pins(facts):
    if not facts:
        return []
    return [
        facts["contact"],
        *(p["pin"] for group in facts["groups"] for p in group if p["net"] == "NC"),
        *(
            ref + "." + n
            for ref, part in facts["vacant_passives"].items()
            for n in part["pins"]
        ),
    ]


def verify_completion(record, raw, facts, submitted):
    """Check actual connectivity, allowing the model to choose both terminal orientations."""
    require(
        facts == open_channel(record, raw), "输出脚、原有负载或空接支路与原始证据不同"
    )
    edits = {p: submitted[p] for p in open_pins(facts) if p in submitted}
    require(
        len(edits) == 6
        and all(before == "NC" for before, _ in edits.values())
        and Counter(after for _, after in edits.values())
        == {node: 2 for node in facts["available_nodes"]},
        "整条空接支路须有六个实际空脚，分成三个独立的双端节点",
    )
    trial = branch_review.project_contacts(raw, edits)
    proof = inspect(record, trial, moved=True)
    require(
        proof
        and proof["device"] == facts["device"]
        and proof["jack"] == facts["jack"]
        and set(proof["occupied"][facts["terminal"]][1:3])
        == set(facts["vacant_passives"]),
        "输出须为原有声道的同组另一侧，各自经独立隔直和串阻至正确插座触点，核对实物脚号",
    )
    return proof, edits


def bypassed_load(record, raw):
    """Witness a jack tapping the middle of a series path with a floating end.

    Infer neither side nor purpose from net names. A unique dangling end
    only permits testing a projection. Both full paths must then independently
    match the measured parts, documented channel order and inactive outputs.
    """
    description = record["description"]
    if (
        passive_repair.FIXED.search(description)
        or re.search(
            r"左右|反接|单声|对调|调换|检测|旁路|短接|直连|隔直|插座脚|脚号|耳放|"
            r"tip|ring|sleeve|mono|swap|reverse|left|right|detect|bypass|shorted",
            description,
            re.IGNORECASE,
        )
        or not (observed := eligible(record, raw))
    ):
        return {}, {}
    _, items, chip, jack = observed
    contacts = electrical.TRS[jack["mpn"]]
    if jack["pins"][contacts["sleeve"]] != "GND":
        return {}, {}
    roles = {ref: row["reason"] for row in record["assignments"] for ref in row["refs"]}
    exposed = {row["ref"] for row in raw["mechanical"]}
    counts = Counter(
        net.upper() for item in items for net in item["pins"].values() if net
    )
    delta, taps = {}, {}
    for side in ("tip", "ring"):
        net = jack["pins"][contacts[side]]
        if not net or counts[net.upper()] != 3:
            continue
        candidates = [
            (part, pin, other)
            for part in items
            if net in part["pins"].values()
            and len(part["pins"]) == 2
            and part["ref"] not in exposed
            for pin, other in part["pins"].items()
            if other and counts[other.upper()] == 1
        ]
        if len(candidates) != 1:
            return {}, {}
        part, pin, other = candidates[0]
        tap = jack["ref"] + "." + contacts[side]
        taps[side] = {
            "contact": tap,
            "before": net,
            "open_pin": part["ref"] + "." + pin,
        }
        delta[tap] = [net, other]
    if not delta:
        return {}, {}
    projection = branch_review.project_contacts(raw, delta)
    if not (binding := inspect(record, projection, moved=True)):
        return {}, {}
    for side, path in taps.items():
        _, cap, resistor, load = binding["occupied"][side]
        if (
            path["contact"] != load
            or path["open_pin"].split(".")[0] != resistor
            or cap in exposed
            or not re.search(r"隔直|耦合|coupling|DC.block", roles[cap], re.IGNORECASE)
            or not re.search(r"串联|串阻|series", roles[resistor], re.IGNORECASE)
            or any(
                re.search(
                    r"分流|并联|短接|旁路|不接|备用|预留|可选|共用|复用|兼作|检测|去耦|"
                    r"bypass|shunt|optional|DNP|shared|detect|decoupl|spare",
                    roles[ref],
                    re.IGNORECASE,
                )
                for ref in (cap, resistor, jack["ref"])
            )
        ):
            return {}, {}
    binding["load_contacts"] = {
        "taps": taps,
        "sleeve": binding["sleeve_ground"],
        "contacts_source": binding["contacts_source"],
        "source": electrical.CODECS[chip["mpn"]]["source"],
        "reference_order": electrical.CODECS[chip["mpn"]]["output_path"],
    }
    return binding, delta


def misplaced(record, raw):
    """Two passive chains, one correct channel, one output in the wrong bank.

    The projected route is only a witness for validating the model's edits.
    Never publish that projection as the draft or auto-apply its changes.
    """
    if not (observed := eligible(record, raw)):
        return {}, {}
    _, items, chip, jack = observed
    good = electrical.passive_headphone_paths(items)
    other = electrical.passive_headphone_paths(items, swapped=True)
    if len(good) != 1 or len(other) != 1 or good[0]["terminal"] == other[0]["terminal"]:
        return {}, {}
    good, wrong = good[0], other[0]
    pairs = electrical.CODECS[chip["mpn"]]["pairs"]
    group = next(p for p in pairs if good["pin"] in p)
    if wrong["pin"] in group:
        return {}, {}
    chip_ref = chip["ref"]
    pads = {label: n for n, label in chip["labels"].items()}
    names = electrical.named(chip)
    old, target = wrong["pin"], group[int(wrong["terminal"] == "ring")]
    if (
        not names[old]
        or names[target]
        or any(
            names[label]
            for pair in pairs
            for label in pair
            if label not in (good["pin"], old)
        )
    ):
        return {}, {}
    trial = deepcopy(raw)
    row = next(r for r in trial["connections"] if r["ref"] == chip_ref)
    move = {pads[old]: "NC", pads[target]: names[old]}
    row["nets"] = [
        n + "=" + move.get(n, value)
        for n, value in (s.split("=", 1) for s in row["nets"])
    ]
    if not (proof := inspect(record, trial, moved=True)):
        return {}, {}
    contacts = electrical.TRS[jack["mpn"]]
    proof["channel_trace"] = {
        "source": proof["source"],
        "contacts_source": contacts["source"],
        "sleeve": {"pin": proof["sleeve_ground"], "net": "GND"},
        "groups": [
            [
                {
                    "side": side,
                    "label": label,
                    "pin": f"{chip_ref}.{pads[label]}",
                    "net": names[label] or "NC",
                }
                for side, label in zip(("left", "right"), pair, strict=True)
            ]
            for pair in pairs
        ],
        "routes": {
            path["terminal"]: {
                "driver": f"{chip_ref}.{pads[path['pin']]}",
                "label": path["pin"],
                "net": names[path["pin"]],
                "capacitor": path["capacitor"],
                "resistor": path["resistor"],
                "contact": jack["ref"] + "." + contacts[path["terminal"]],
            }
            for path in (good, wrong)
        },
    }
    return proof, {
        f"{chip_ref}.{pads[old]}": [names[old], DISABLED],
        f"{chip_ref}.{pads[target]}": ["NC", names[old]],
    }


def verify(facts, items):
    """Recheck every active channel as well as the absence of a spare load."""
    parts = {p["ref"]: p for p in items}
    chip = parts[facts["device"]]
    paths = electrical.passive_headphone_paths(items)
    pair = codec_output.verified_pair(items, chip, paths)
    require(
        chip["mpn"] == facts["model"]
        and chip["code"] == facts["code"]
        and all(not chip["pins"][p.split(".")[1]] for p in facts["inactive_pins"])
        and [p["pin"] for p in paths] == facts["enabled_labels"]
        and all(
            p["jack"] == facts["jack"]
            and [p["capacitor"], p["resistor"]] == facts["occupied"][p["terminal"]][1:3]
            for p in paths
        ),
        "原模型确认闲置后，已用输出、负载或隔直支路发生变化",
    )
    return codec_output.DRIVERS[chip["mpn"]](pair)


STAGE_SCHEMA = array(
    obj(
        ref=STRING,
        mpn=STRING,
        implementation={
            "type": "string",
            "enum": ["integrated", "separate", "unresolved"],
        },
        left=STRING,
        right=STRING,
        jack=STRING,
        reason=STRING,
        verification=STRING,
    )
)
STAGE_PROMPT = """
另交 output_stage 数组，只写一项。stage_review 给出早期方案与实查器件资料，两者有出入。以用户原话和实际物料独立审查耳机放大级、左/右支路、未启用输出与负载。不得假装存在未采购的芯片，也不能忽略用户指定的设备。
{"ref":"实际驱动位号","mpn":"完整型号","implementation":"integrated 或 separate 或 unresolved","left":"左输出位号.物理脚号","right":"右输出位号.物理脚号","jack":"耳机座位号","reason":"放大级与旧方案的差异和依据","verification":"上电前的负载与静音检查"}
若确认应修订为片内放大，需明确写出集成依据，findings 另列一条 fix 包含左右两个输出脚，不改已接通的声道。先用假负载实测静音、瞬态、驱动和电平，再判断能否连接耳机。若须独立放大或不能确认则 block。
"""
REQUIRES_STAGE = re.compile(
    r"耳放|功放|放大|外接|单独|独立|分立|另配|线出|线性|驱动级|禁用|禁止|不要用|固定|只用|指定|保留|"
    r"负载|阻抗|音量|增益|声压|功率|[Ω欧]|[0-9]\s*(?:mW|W|dB|ohm)|"
    r"amplif|\bamps?\b|headphone amp|dedicated|discrete|separate|external|gain|impedance|volume|"
    r"\b[A-Z]{2,}\d{2,}[A-Z0-9-]*\b",
    re.IGNORECASE,
)


def respect_exclusions(record):
    # Retain the original interpretation for previously sealed records.
    current = (record.get("review_inputs") or [{}])[-1]
    return current.get("draft_checks", 0) >= 5


def stage(record, raw):
    """Recognize an explicit architectural conflict without assuming equivalence."""
    desc = record["description"]
    hardware = record["hardware"]
    scope = " ".join(hardware.get(k, "") for k in ("audio", "topology"))
    if (
        not electrical.separate_amplifier(
            scope, respect_exclusions=respect_exclusions(record)
        )
        or not re.search(r"耳机|headphones?", desc, re.IGNORECASE)
        or RESERVED.search(desc)
        or REQUIRES_STAGE.search(desc)
        or electrical.four_pole(desc)
        or re.search(
            r"双耳机|第二组|双路输出|额外输出|另一路|耳机检测|插入检测|平衡输出|扬声器输出|检测脚|直流无电容",
            scope,
        )
    ):
        return {}
    catalog, items = branch_review.inventory(record, raw)
    chips = [p for p in items if p["mpn"] in electrical.CODECS]
    jacks = [p for p in items if p["mpn"] in electrical.TRS]
    if (
        len(chips) != 1
        or len(jacks) != 1
        or any(p["mpn"] in electrical.SOUNDERS for p in items)
    ):
        return {}
    chip, jack = chips[0], jacks[0]
    model = chip["mpn"]
    profile = electrical.CODECS[model]
    spec = profile.get("headphone_stage")
    if (
        not spec
        or model not in codec_output.DRIVERS
        or len(profile["pairs"]) != 2
        or not electrical.PORT.fullmatch(jack["ref"])
        or [r["ref"] for r in raw["mechanical"]].count(jack["ref"]) != 1
        or any(
            electrical.SEPARATE_AMP.search(row["reason"])
            or re.search(
                r"外放|喇叭|扬声器|功放|外置放大|另接耳机|双耳机|speaker|line[ -]?out",
                row["reason"],
                re.IGNORECASE,
            )
            for row in record["assignments"]
            if chip["ref"] not in row["refs"]
        )
    ):
        return {}
    observed = paired_evidence(
        record, raw, (catalog, items, chip, jack), require_open=True
    )
    if not observed:
        return {}
    return {"stage": spec, "binding": observed}


def decision(facts, answer, fixes):
    choices = answer["output_stage"]
    require(len(choices) == 1, "必须逐项复核早期放大级与实际物料的差异")
    (row,) = choices
    fields(
        row,
        "ref",
        "mpn",
        "implementation",
        "left",
        "right",
        "jack",
        "reason",
        "verification",
    )
    binding = facts["binding"]
    require(
        all(type(v) is str and v.strip() and len(v) <= 240 for v in row.values())
        and row["implementation"] == "integrated"
        and row["ref"] == binding["device"]
        and row["mpn"] == binding["model"]
        and row["jack"] == binding["jack"]
        and row["left"] == binding["occupied"]["tip"][0]
        and row["right"] == binding["occupied"]["ring"][0]
        and {row["left"], row["right"]} <= fixes
        and any(
            item["kind"] == "fix" and {row["left"], row["right"]} <= set(item["pins"])
            for item in answer["findings"]
        )
        and re.search(
            r"集成|内置|片内|内含|内建|integrated|on[- ]chip|built.in",
            row["reason"],
            re.IGNORECASE,
        )
        and re.search(r"负载|load", row["verification"], re.IGNORECASE)
        and re.search(r"静音|mut[ei]", row["verification"], re.IGNORECASE),
        "耳机放大级需要原模型核对实际驱动型号、左右输出脚、插座、负载和静音，并在 fix 中指出两路",
    )
    return {row["left"], row["right"]}


def review_gaps(record, result, rows, audit, entry):
    """Only an explicit decision backed by both paths can revise the proposed stage."""
    hw, desc = record["hardware"], record["description"]
    unresolved = electrical.implementation_gaps(
        result, hw, desc, respect_exclusions=respect_exclusions(record)
    )
    facts = (entry or {}).get("stage_review")
    if not facts:
        audit["implementation_gaps"] = unresolved
        return
    binding = facts["binding"]
    answer = entry["response"]
    fixes = {
        pin
        for item in answer["findings"]
        if item["kind"] == "fix"
        for pin in item["pins"]
    }
    decision(facts, answer, fixes)
    items = electrical.inventory(result, rows)
    verify(binding, items)
    chip = result["devices"][binding["device"]]
    rule = electrical.CODECS[chip["mpn"]]
    pins = electrical.named(chip)
    source = electrical.source_rails({p["ref"]: p for p in items})
    paths = electrical.passive_headphone_paths(items)
    require(
        len(source) == 1
        and all(pins[k] == source[0] for k in rule["supply"])
        and all(pins[k] == "GND" for k in rule["grounds"])
        and pins["CE"] in {"GND", source[0]}
        and all(pins[k] for k in ("CCLK", "CDATA", "MCLK", "DSDIN", "SCLK", "LRCK"))
        and paths == audit["headphone_paths"]
        and not audit["issues"]
        and not REQUIRES_STAGE.search(desc)
        and not RESERVED.search(desc)
        and not electrical.four_pole(desc)
        and re.search(r"耳机|headphones?", desc, re.IGNORECASE)
        and facts["stage"] == rule["headphone_stage"],
        "实际供电、启用条件、负载通路或用户要求与放大级复核不符",
    )
    resolved = binding["device"], binding["jack"], binding["enabled_labels"]
    remaining = electrical.implementation_gaps(
        result,
        hw,
        desc,
        reviewed_output=resolved,
        respect_exclusions=respect_exclusions(record),
    )
    require(len(remaining) + 1 == len(unresolved), "输出级修订无法对应原始方案差异")
    note = (
        f"早期方案提及独立耳放。原模型已按实查物料修订为 {binding['device']}（{binding['model']}）"
        f"的片内耳机放大器，经逐路隔直和串阻接 {binding['jack']}。没有另装独立耳放。"
        "在假负载上核对上电静音、波形、输出电平、低阻负载和插拔瞬态，实测合格前请勿佩戴耳机。"
    )
    audit["output_revision"] = {
        "previous": next(v for v in unresolved if v not in remaining),
        "actual": note,
        "source": facts["stage"]["source"],
        "decision": entry["response"]["output_stage"][0],
    }
    audit["pending"].append(note)
    audit["implementation_gaps"] = remaining
