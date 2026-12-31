"""Review an auxiliary boot strap wired in parallel with a maintenance button.

Only expose a candidate if the primary control, external pull and all of the
loads can be proved from the input table. Never edit the original assignment.
"""

import re

from . import electrical, som_catalog, strap_repair
from .circuit import fields, require
from .synthesis import STRING, array, obj

STATES = array(
    obj(
        pin=STRING,
        released={"type": "integer"},
        held={"type": "integer"},
        bias=STRING,
        switch=STRING,
    )
)

PROMPT = """
shared_sample 是原表的共网证据。根据 required_sample_levels 分别推演松开、按住及复位后的两个脚，核对同网是否依赖未经核实的上下拉分压、有无两个 GPIO 相连的风险。物料理由未必与实际用途相符。不要把下载键算作用户操作键。
若依据资料确认辅助采样脚只用内部弱下拉、不再外接且仍保留独立下载路径，必须在 changes 对该脚明确提交 before=原网、after="@internal_low"、active=-1，禁止填 NC。其他器件和主启动脚不能改动。用同一条 fix 的 pins 定位两个实际采样脚，说明物理依据、上拉实际用途和维护键按下行为。仍需实测复位波形、采样和下载。若判断不成立就写 block，不能忽略这条支路。
另交 sample_states 数组，两项分别写修订后的两个采样脚，每项 {"pin":"物理脚","released":松开时0或1,"held":按住时0或1,"bias":"实际偏置电阻位号或internal","switch":"仍然实际连接的按键位号或none"}。电平指复位释放时的预期逻辑值。两脚电平相同并不能证明按键同时控制两脚。重新核对每条说明，不要把原表的按下动作套用到已分离的脚。
"""


EXTERNAL_PROMPT = """
separate_samples.maintenance 是共网的原始触点、维护用途和两个启动采样条件。原稿文字可能与端点相反。请依据 required_sample_levels 分别推演正常启动与联合下载，区分“需要某电平”和“需要独立按键”。不得给未声明的 GPIO 添加维护功能。
以物理触点追溯按键控制了哪些脚，保留现有维护键和每颗电阻原定用途。bias_review 只在分离条件成立后适用。判断正常启动偏置是否可靠并自行选件，不得把原有下拉当成上拉。若不能证明，请保留 block。
单列一条 fix 同时定位两个采样脚和实际改动的电阻端点。未移动的脚只写入 fix，不写入 changes。另交 sample_states 数组，分别记录两个采样脚修订后的复位采样状态。每项 {"pin":"物理脚","released":松开时0或1,"held":按住时0或1,"bias":"修订后实际偏置电阻位号","switch":"修订后仍直接连接的按键位号或none"}。保留实测复位时序与下载的 verify。
"""


PAIRED_PROMPT = """
separate_samples.maintenance 记录同一实接节点上的两个独立采样用途、两只原有偏置电阻和维护键。对照原厂采样条件、真实负载和各自选料理由，独立判断有没有按键按下时无法同时满足的电平。不要把维护键添加到用户动作中。
若能恢复各自的用途，保留两只原电阻和维护键的使用方式，不得再补一只或改变任何供电端。用一条 fix 同时定位两个采样脚与改动的电阻端。保留原网的物理脚只写入依据，不写入 changes。
另交 sample_states 数组，分别记录两脚修订后的采样值。每项 {"pin":"物理脚","released":松开时0或1,"held":按住时0或1,"bias":"现有偏置电阻位号","switch":"修订后真正相连的按键位号或none"}。保留复位波形、下载操作的实测要求。无法证明时提交 block。
"""


def verify_states(facts, answer, seen, *, external=False):
    """The designer must check both modes, not just mark a pad NC."""
    primary, sample = facts["primary"], facts["sample"]
    required = {primary, sample}
    require(
        sample in seen
        and any(
            f["kind"] == "fix" and required <= set(f["pins"])
            for f in answer["findings"]
        ),
        f"启动采样 fix 的 pins 必须同时包含 {primary} 和 {sample}。主启动脚仍接原网，仅在依据里列出。",
    )
    rows = answer["sample_states"]
    require(len(rows) == 2, "分别核对两个启动脚在按下和松开时的采样电平")
    main_pull, aux_pull = facts["pull"], "internal"
    paired = external and "primary_pull" in facts
    if paired:
        main_pull, aux_pull = facts["primary_pull"], facts["pull"]
        require(
            primary not in seen
            and main_pull != aux_pull
            and not any(p["pin"] in required for p in answer.get("add_pulls", []))
            and any(
                f["kind"] == "fix" and required | {facts["terminal"]} <= set(f["pins"])
                for f in answer["findings"]
            ),
            "独立采样须保留原来的两只上拉和下载键，在同一条 fix 标明两脚和改线电阻端",
        )
    elif external:
        proposed = [
            r
            for r in answer.get("add_pulls", [])
            if isinstance(r, dict) and r.get("pin") == primary
        ]
        require(
            len(proposed) == 1
            and isinstance(proposed[0].get("ref"), str)
            and proposed[0]["ref"] != facts["pull"]
            and primary not in seen
            and any(
                f["kind"] == "fix" and required | {facts["terminal"]} <= set(f["pins"])
                for f in answer["findings"]
            ),
            "分离后须核实原下拉和独立启动上拉的用途与物料，且在同一条 fix 中定位两个采样脚和改线电阻端",
        )
        main_pull, aux_pull = proposed[0]["ref"], facts["pull"]
    checked = set()
    for row in rows:
        fields(row, "pin", "released", "held", "bias", "switch")
        pin = row["pin"]
        require(
            type(pin) is str and pin in required and pin not in checked,
            "采样表脚号重复或不符",
        )
        checked.add(pin)
        require(
            type(row["released"]) is int
            and type(row["held"]) is int
            and row["held"] == int(paired and pin == sample)
            and row["released"] == int(paired or pin == primary)
            and row["bias"] == (main_pull if pin == primary else aux_pull)
            and row["switch"] == (facts["switch"] if pin == primary else "none"),
            f"{pin} 的采样表与所提修订不符。分别推演真实触点、偏置来源和两个状态",
        )
    for f in answer["findings"]:
        if not required.intersection(f["pins"]):
            continue
        claims = f["action"] if f["kind"] == "fix" else f["action"] + f["problem"]
        require(
            not re.search(
                r"仍(?:然|会)?(?:同时|一起)?拉低(?:两|二|双|这两个|这两)|(?:仍|修订后).{0,10}(?:同时|一起)(?:被)?拉低|仍(?:然)?(?:共网|并接|同网)",
                claims,
            ),
            "修订后的按下动作说明与独立采样表冲突，重新追踪哪些脚仍接在维护键上",
        )


def selection(profile):
    """Describe component constraints before part selection, without naming a circuit."""
    return {
        profile.pins[str(pin)]: {
            "pad": str(pin),
            "normal": 1
            if pin in profile.boot_high
            else "0 or 1"
            if pin in profile.boot_any
            else "unspecified",
            "download": target,
            "default_low": pin in profile.default_low,
            "floating": pin in profile.floating_straps,
        }
        for pin, target in profile.download_straps
    }


def _paired_roles(record, raw, pulls, key, profile, main, aux, signals):
    """Only admit two individually assigned, populated pull-ups and a service key."""
    names = {profile.pins[n] for n in (main, aux)}
    assigned = {}
    for p in [*pulls, key]:
        ref = p["ref"]
        roles = [g for g in record["assignments"] if ref in g["refs"]]
        if (
            len(roles) != 1
            or roles[0]["refs"] != [ref]
            or roles[0]["mpn"] != p["mpn"]
            or any(pin.startswith(ref + ".") for pin in signals)
        ):
            return {}
        text = roles[0]["reason"]
        labels = strap_repair.GPIO.findall(text.upper())
        if (
            len(labels) != 1
            or labels[0] not in names
            or strap_repair.OTHER.search(text)
            or re.search(
                r"备用|选装|可选|不装|不焊|分压|兼作|共用|引出|测试点|未装|禁止|串联|"
                r"并联|外接|DNP|optional|spare|divider|external|share|test ?point",
                text,
                re.IGNORECASE,
            )
        ):
            return {}
        if p is key:
            if labels != [profile.pins[main]] or not strap_repair.DOWNLOAD.search(text):
                return {}
            continue
        if (
            not strap_repair.PULL_UP.search(text)
            or strap_repair.PULL_DOWN.search(text)
            or not re.search(
                r"启动|下载|采样|绑带|boot|download|strap", text, re.IGNORECASE
            )
            or re.search(
                r"不|勿|取消|低电平|(?:=|为)\s*0|never|not\b", text, re.IGNORECASE
            )
            or any(m["ref"] == ref for m in raw["mechanical"])
        ):
            return {}
        assigned[labels[0]] = p
    if set(assigned) != names or len(names) != 2:
        return {}
    return assigned


def inspect(record, raw, *, existing=False, external_low=False, external_high=False):
    """Use only documented sampling levels and an unambiguous set of loads."""
    desc = record["description"]
    if strap_repair.FIXED.search(desc) or re.search(
        r"保持(?:原|现有|接法|接线|线路)|保留原|不得改|禁止改|测试点|引出|共用下载|共用维护|固定接|breakout|test ?point|do not change|keep wiring",
        desc,
        re.IGNORECASE,
    ):
        return {}
    catalog = electrical.repair_catalog(record["catalog"])
    items = electrical.pending_inventory(raw, record["instances"], catalog)
    chips = [p for p in items if p["mpn"] in som_catalog.CATALOG]
    if len(chips) != 1:
        return {}
    (chip,) = chips
    ref = chip["ref"]
    model = chip["mpn"]
    profile = som_catalog.CATALOG[model]
    if not (
        model == (record.get("pin_contract") or {}).get("model")
        and model == record["hardware"]["mpn"]
        and electrical.observed_module(chip, catalog[chip["code"]])
    ):
        return {}
    primary = [
        str(n) for n, v in profile.download_straps if v == 0 and n in profile.boot_high
    ]
    secondary = [
        str(n)
        for n, v in profile.download_straps
        if v == 0
        and n in profile.boot_any
        and n in profile.default_low
        and n in profile.straps
        and n
        not in (
            *profile.reserved,
            *profile.usb_pads,
            *profile.boot_high,
            *profile.floating_straps,
        )
        and not (profile.usb_debug_select and n == profile.usb_debug_select[0])
    ]
    if external_high:
        secondary = [
            str(n)
            for n, v in profile.download_straps
            if v == 1
            and n in profile.floating_straps
            and n in profile.straps
            and n
            not in (
                *profile.reserved,
                *profile.usb_pads,
                *profile.boot_high,
                *profile.default_low,
            )
            and not (profile.usb_debug_select and n == profile.usb_debug_select[0])
        ]
    if len(primary) != 1 or len(secondary) != 1:
        return {}
    main, aux = primary[0], secondary[0]
    net = chip["pins"][main]
    rail = electrical.named(chip)["3V3"]
    signals = {s["pin"] for s in raw["signals"]}
    main_pin, aux_pin = ref + "." + main, ref + "." + aux
    if (
        not rail
        or rail == "GND"
        or net in (None, "GND", rail)
        or {p for p, n in chip["pins"].items() if n == net} != {main, aux}
        or {main_pin, aux_pin} & signals
        or electrical.source_rails({p["ref"]: p for p in items}) != [rail]
    ):
        return {}
    loads = [p for p in items if p is not chip and net in p["pins"].values()]
    switches = [
        p
        for p in loads
        if electrical.switch_matches(p, p)
        and electrical.switch_valid(p)
        and set(p["pins"].values()) == {net, "GND"}
        and electrical.observed_part(p, catalog[p["code"]])
    ]
    pulls = [
        p
        for p in loads
        if set(p["pins"].values()) == {net, "GND" if external_low else rail}
        and electrical.verified_resistor(
            p, catalog[p["code"]], "10kΩ", existing=existing
        )
    ]
    if (
        len(loads) != 2 + int(external_high)
        or len(switches) != 1
        or len(pulls) != 1 + int(external_high)
    ):
        return {}
    key, pull = switches[0], pulls[0]
    extra = {}
    if external_high:
        assigned = _paired_roles(record, raw, pulls, key, profile, main, aux, signals)
        if not assigned:
            return {}
        pull = assigned[profile.pins[aux]]
        kept = assigned[profile.pins[main]]
        extra = {"primary_pull": kept["ref"]}
    roles = {r: g["reason"] for g in record["assignments"] for r in g["refs"]}
    access = [m["access"] for m in raw["mechanical"] if m["ref"] == key["ref"]]
    use = roles.get(key["ref"], "")
    original = roles.get(pull["ref"], "")
    if external_high:
        if len(access) != 1 or (
            set(strap_repair.GPIO.findall(access[0].upper())) - {profile.pins[main]}
            or re.search(
                r"复用|兼|共用|普通操作键兼|游戏|玩家|双用|user button|dual",
                access[0],
                re.IGNORECASE,
            )
            or any(
                isinstance(state, dict)
                and any(
                    isinstance(event, dict) and event.get("key") == key["ref"]
                    for event in state.get("events", [])
                )
                for program in record.get("program_history", [])
                if isinstance(program, list)
                for state in program
            )
        ):
            return {}
        extra["primary_role"] = roles[kept["ref"]]
    if (
        len(access) != 1
        or not strap_repair.DOWNLOAD.search(use)
        or not re.search(
            r"维护|下载|启动|boot|download|service", access[0], re.IGNORECASE
        )
        or strap_repair.OTHER.search(use + " " + original)
        or re.search(
            r"复用|兼作|同时用于|兼用|共用|dual.use|also used", access[0], re.IGNORECASE
        )
        or (strap_repair.PULL_UP if external_low else strap_repair.PULL_DOWN).search(
            original
        )
        or not re.search(
            r"下拉|低电平|pull[ -]?down"
            if external_low
            else r"上拉|高电平|pull[ -]?up",
            original,
            re.IGNORECASE,
        )
        or not re.search(
            r"启动|采样|下载|绑带|boot|download|strap", original, re.IGNORECASE
        )
        or set(strap_repair.GPIO.findall(original.upper()))
        - {profile.pins[main], profile.pins[aux]}
        or any(
            v.get("key") == key["ref"]
            for voice in record.get("voice_history", [])
            if type(voice) is list
            for v in voice
            if type(v) is dict
        )
    ):
        return {}
    if external_low and (
        strap_repair.GPIO.findall(original.upper()) != [profile.pins[aux]]
        or strap_repair.GPIO.findall(use.upper()) != [profile.pins[main]]
        or re.search(
            r"高电平|分压|外接|兼|共用|可选|未装|不装|禁止|引出|备用|测试点|DNP|optional|spare|divider|external|share",
            original + use,
            re.IGNORECASE,
        )
        or any(s.startswith((key["ref"] + ".", pull["ref"] + ".")) for s in signals)
        or any(m["ref"] == pull["ref"] for m in raw["mechanical"])
        or any(
            len(
                [
                    g
                    for g in record["assignments"]
                    if g["refs"] == [p["ref"]] and g["mpn"] == p["mpn"]
                ]
            )
            != 1
            for p in (pull, key)
        )
    ):
        return {}
    return {
        "primary": main_pin,
        "sample": aux_pin,
        "labels": {main_pin: profile.pins[main], aux_pin: profile.pins[aux]},
        "model": model,
        "before": net,
        "rail": rail,
        "pull": pull["ref"],
        "original_role": original,
        "switch": key["ref"],
        "role": use,
        **extra,
        "codes": {p["ref"]: p["code"] for p in (chip, *loads)},
        "terminals": {
            p["ref"] + "." + n: v for p in loads for n, v in p["pins"].items()
        },
        "source": f"{model} v{profile.revision} Tables 4-1, 4-3",
    }


def check(facts, items, signals):
    """Verify the final and reopened branches, including every switch contact."""
    parts = {p["ref"]: p for p in items}
    main, sample = facts["primary"], facts["sample"]
    ref, n = sample.split(".")
    chip = parts[ref]
    control = electrical.service_controls(items).get(main, {})
    net = control.get("net")
    rail = electrical.named(chip)["3V3"]
    key, pull = facts["switch"], facts["pull"]
    expected = {
        main,
        *(pin for pin, v in facts["terminals"].items() if v == facts["before"]),
    }
    nodes = {p["ref"] + "." + k: v for p in items for k, v in p["pins"].items()}
    require(
        net
        and net not in {rail, "GND"}
        and control.get("kind") == "download"
        and control.get("switch") == key
        and not control.get("series")
        and chip["mpn"] == facts["model"]
        and chip["pins"][n] is None
        and not {sample, main}.intersection(signals)
        and parts[pull].get("nominal") == "10kΩ"
        and all(parts[r]["code"] == code for r, code in facts["codes"].items())
        and all(
            chip["labels"][pin.split(".")[1]] == label
            for pin, label in facts["labels"].items()
        )
        and {p for p, v in nodes.items() if v == net} == expected
        and all(
            nodes[pin]
            == (net if v == facts["before"] else rail if v == facts["rail"] else "GND")
            for pin, v in facts["terminals"].items()
        ),
        "分离采样脚后，下载键、原上拉、辅助脚或负载与复核依据不符",
    )
    return {
        "sample": sample,
        "primary": main,
        "net": net,
        "rail": rail,
        "ends": sorted(expected),
        "switch": key,
        "pull": pull,
    }


def guidance(facts, link):
    return (
        f"{facts['pull']} 将 {link['primary']} 上拉至 {link['rail']}，按下 {link['switch']} 时接地。"
        f"{link['sample']}（{facts['labels'][link['sample']]}）独立使用内部弱下拉，不由下载键驱动。"
        "须实测正常启动和下载时的两脚采样电平、保持时间和复位时序。"
    )


def corrected(facts, text, note):
    """Keep warnings about timing or other risks even if a statement is obsolete."""
    if not facts:
        return []
    names = {facts["sample"], facts["labels"][facts["sample"]]}
    parts = re.split(r"[；;。]", note)
    stale = [
        p
        for p in parts
        if any(
            re.search(
                rf"(?<![A-Z0-9_])(?:GP)?{re.escape(name)}(?![A-Z0-9_])",
                p,
                re.IGNORECASE,
            )
            for name in names
        )
        and facts["switch"] in p
        and re.search("拉低|同网|相连|并接|共用", p)
        and not re.search(
            r"实测|需|风险|注意|避免|警告|禁止|安全|熔丝|功耗|温升|电流|时序|损坏|另|反接|失效|复位|冲击|漏电|浪涌|测试|确认",
            p,
        )
    ]
    if not stale:
        return []
    return [text, *(p for p in parts if p.strip() and p not in stale)]
