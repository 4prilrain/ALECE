"""Identify value conflicts without selecting a part or editing the original bill."""

import re

from . import component_preferences, electrical, nominal, som_catalog, trusted_parts
from .circuit import require

KINDS = (
    "usb_series",
    "output_series",
    "output_coupling",
    "control_pulls",
    "duplicate_output",
)
PROMPT = """
对 usb_series、output_series、output_coupling、control_pulls 须根据 source、实际用途和用户限制自行复核订货型号。
usb_series 对应两根数据线，须成对使用相同型号。output_series 是耳机输出串阻，output_coupling 是隔直电容。
保留已有元件的全部位号、功能、左右声道和 block，不改变供电和其他用途。按 choices 中的完整型号重新选型。写明用途，不保留错误旧值。
只有 control_pulls 可新增，按 count 补足缺少的独立控制总线上拉，使用所属器件的 block，写明两线总线与上拉用途。不要重复已有上拉。
findings.refs 仅列实际纠正或新增的对应位号，action 解释原始问题、型号和标称值的依据。不能满足时明确说明冲突，禁止占位。
"""
PAIR_PROMPT = """
duplicate_output 是原清单把同一声道的串阻分配了两次。按实际输出级、插座、原厂参考和用户限制独立判断。
仅当确认没有其他用途、保留左右声道各自完整的隔直与串阻时，允许撤回确实重复的电阻。
findings.refs 列出该项全部原位号，action 说明依据并分别写出保留与撤回的位号。
items 逐声道各写回一个保留位号，保留其原型号、block、左右用途和完整功能。隔直电容及其他 keep 中的器件不回传。
不得把多余电阻并入隔直支路、短接电容或用占位接线保留。存在其他用途或无法确认时不作修订，说明冲突。
"""

BUS = r"(?<![A-Z])(?:CCLK|CDATA|I[2²]C|SCL|SDA)(?![A-Z])|两线控制|控制总线"
USER_VALUE = re.compile(
    r"串阻|上拉|隔直|耦合电容|电阻|电容|阻值|容值|封装|[0-9]\s*[kpnuµμm]?\s*(?:Ω|欧|ohm|[fF]\b|法拉)|"
    r"\b(?:resistors?|capacitors?|pull[ -]?ups?|series resistance)\b",
    re.IGNORECASE,
)


def catalog():
    """Stable nominal data for replay. User exclusions apply to new choices only."""
    result = {
        p: {
            "code": spec.code,
            "package": component_preferences.SUPPLIER[spec.code][1],
            "value": spec.nominal,
        }
        for group in ("resistors", "capacitors")
        for p, spec in component_preferences.GROUPS[group].parts.items()
    }
    for model, lock in trusted_parts.LOCKS.items():
        if lock.value:
            result[model] = {
                "code": lock.code,
                "package": lock.package,
                "value": lock.value,
            }
    return result


def available(choices):
    enabled = {model for _, model, _ in trusted_parts.passives()}
    custom = component_preferences.custom_codes()
    return {
        m: fact
        for m, fact in choices.items()
        if m in enabled
        and m not in custom
        and fact["code"] not in custom.values()
        and not component_preferences.disabled(m)
        and not component_preferences.disabled(fact["code"])
    }


def matches(kind, row):
    text = row["reason"]
    prefix = "C" if kind == "output_coupling" else "R"
    if not all(re.fullmatch(prefix + r"\d+", ref) for ref in row["refs"]):
        return False

    def has(pattern):
        return bool(re.search(pattern, text, re.IGNORECASE))

    if has(
        r"不(?:用|要|装|接|采用)|可选|备用|备选|占位|DNP|DNI|optional|not fitted|不再"
    ):
        return False
    if kind == "usb_series":
        return (
            has("USB")
            and has("串联|串阻|串接|series")
            and has(r"数据|差分|D[+\-PNM]|data")
            and not has(
                "CC[12]?|上拉|下拉|供电|VBUS|串口|UART|电源|滤波|放电|检测|保险|pull|耳机|复位|限流|LED"
            )
        )
    if kind == "control_pulls":
        return (
            has(BUS)
            and has("上拉|pull[ -]?up")
            and not has(
                r"下拉|串联|复位|下载|启动|采样|BOOT|RESET|USB|LED|按键|分压|限流|开关|参考|VREF|偏置"
            )
        )
    return (
        has("耳机|headphone")
        and len(row["refs"]) <= 2
        and has(
            "隔直|耦合(?!滤波)|coupling|DC.block"
            if kind == "output_coupling"
            else "串联|串阻|series"
        )
        and not has(
            r"去耦|电源|上拉|下拉|偏置|检测|参考|总线|控制|按键|分压|复位|USB|LED|滤波|supply|bypass|decoupl|detect"
        )
    )


def channel(row):
    """Require a single explicit side. Never infer it from designator order."""
    text = row["reason"]
    sides = [
        key
        for key, pattern in (("tip", r"左|\bleft\b"), ("ring", r"右|\bright\b"))
        if re.search(pattern, text, re.IGNORECASE)
    ]
    return sides[0] if len(sides) == 1 else None


def duplicated_series(description, items, fixed, db, rule):
    """Restrict withdrawals to two documented, duplicated single-load paths."""
    ports = [row for row in items if row["mpn"] in electrical.TRS]
    caps = [row for row in items if matches("output_coupling", row)]
    rows = [row for row in items if matches("output_series", row)]
    if (
        len(ports) != 1
        or len(ports[0]["refs"]) != 1
        or len(rows) != 4
        or len(caps) != 2
        or len({r["block"] for r in rows}) != 1
        or len({r["mpn"] for r in rows}) != 1
        or any(len(r["refs"]) != 1 or not channel(r) for r in rows + caps)
        or {channel(r) for r in caps} != {"tip", "ring"}
        or any(fixed(description, r) for r in rows)
        or any(
            re.search(
                r"固定接法|指定接线|保留原|按原图|并联|分压|保护|阻抗匹配|单声道|多路输出|复用|两级|双级|两组|双耳机|两个耳机|"
                r"双输出|平衡|外置耳放|独立耳放|外部耳放|parallel|dual output|external amp|balanced|shared",
                text,
                re.IGNORECASE,
            )
            for text in (description, *(r["reason"] for r in rows))
        )
    ):
        return None
    model = rows[0]["mpn"]
    if (
        model not in db
        or nominal.value_in_si(db[model]["value"], "Ω") != rule["series_ohm"]
        or any(
            abs(
                (nominal.value_in_si(db.get(c["mpn"], {}).get("value"), "F") or 0) * 1e6
                - rule["coupling_uF"]
            )
            > 1e-9
            for c in caps
        )
    ):
        return None
    paths = {
        channel(c): {
            "capacitor": c["refs"][0],
            "series": [r["refs"][0] for r in rows if channel(r) == channel(c)],
        }
        for c in caps
    }
    if any(len(p["series"]) != 2 for p in paths.values()):
        return None
    return {
        "kind": "duplicate_output",
        "refs": [r["refs"][0] for r in rows],
        "choices": {model: db[model]},
        "channels": paths,
        "jack": ports[0]["refs"][0],
        "issue": (
            f"同一输出对、一个立体声插座。原清单每声道分配了两颗 {rule['series_ohm']} Ω 串阻。"
            f"对照每路 {rule['coupling_uF']} µF 隔直和独立串阻，核实是否重复列料。"
        ),
    }


def inspect(description, hw, items, fixed, *, check_pairs=True):
    """Limit eligibility to unambiguous, expressly assigned passive parts."""
    if hw.get("external_modules") or USER_VALUE.search(description):
        return
    db = catalog()

    def value(row, unit):
        return nominal.value_in_si(db.get(row["mpn"], {}).get("value"), unit)

    def choices(unit, targets, package=None):
        return {
            m: fact
            for m, fact in db.items()
            if (not package or fact["package"] == package)
            and (v := nominal.value_in_si(fact["value"], unit))
            and any(abs(v - t) <= t * 1e-12 for t in targets)
        }

    module = som_catalog.CATALOG.get(hw["mpn"])
    usb = [row for row in items if matches("usb_series", row)]
    if (
        module
        and module.usb_pads
        and module.usb_series_ohm
        and sum(len(r["refs"]) for r in usb) == 2
        and len({r["block"] for r in usb}) == 1
        and all(value(r, "Ω") and not fixed(description, r) for r in usb)
        and (
            len({r["mpn"] for r in usb}) != 1
            or value(usb[0], "Ω") not in module.usb_series_ohm
        )
        and not any(
            re.search(r"串口|UART|USB转", s, re.IGNORECASE)
            for s in [
                description,
                hw.get("topology", ""),
                *(r["reason"] for r in items),
            ]
        )
    ):
        yield {
            "kind": "usb_series",
            "refs": [ref for r in usb for ref in r["refs"]],
            "model": hw["mpn"],
            "source": module.schematic_guide,
            "choices": choices(
                "Ω", module.usb_series_ohm, db[usb[0]["mpn"]]["package"]
            ),
            "issue": "原生 USB 数据线的两颗串阻型号或阻值与器件资料不符，核对成对匹配、位号和封装。",
        }
    codecs = [r for r in items if r["mpn"] in electrical.CODECS]
    scope = hw.get("audio", "") + " " + hw.get("topology", "")
    if (
        len(codecs) != 1
        or len(codecs[0]["refs"]) != 1
        or not re.search("耳机|headphone", scope, re.IGNORECASE)
        or re.search(
            r"外置耳放|独立耳放|外部耳放|external amp|SPI\b", scope, re.IGNORECASE
        )
    ):
        return
    chip = codecs[0]
    rule = electrical.CODECS[chip["mpn"]]
    base = {"device": chip["refs"][0], "model": chip["mpn"], "source": rule["source"]}
    if check_pairs and (
        duplicate := duplicated_series(description, items, fixed, db, rule)
    ):
        yield {**base, **duplicate}
    for kind, unit, target in (
        ("output_series", "Ω", rule["series_ohm"]),
        ("output_coupling", "F", rule["coupling_uF"] * 1e-6),
    ):
        parts = [r for r in items if matches(kind, r)]
        if sum(len(r["refs"]) for r in parts) > 2:
            continue
        for row in parts:
            if (
                (v := value(row, unit))
                and abs(v - target) > target * 1e-12
                and not fixed(description, row)
            ):
                yield {
                    **base,
                    "kind": kind,
                    "refs": row["refs"],
                    "choices": choices(unit, [target]),
                    "issue": "对照资料核实耳机输出隔直及串阻的标称值。原型号为 "
                    + db[row["mpn"]]["value"]
                    + "，与该器件典型输出支路不符。保留原声道和所有位号。",
                }
    pulls = [r for r in items if matches("control_pulls", r)]
    count = sum(len(r["refs"]) for r in pulls)
    # An ambiguous mixed-purpose row or a nonstandard bus must be resolved from
    # the real wiring. Do not duplicate it based on keyword counting.
    uncertain = any(
        r not in pulls
        and re.search("上拉|pull[ -]?up", r["reason"], re.IGNORECASE)
        and re.search(BUS, r["reason"], re.IGNORECASE)
        for r in items
    )
    if count < 2 and not uncertain and all(value(r, "Ω") for r in pulls):
        yield {
            **base,
            "kind": "control_pulls",
            "refs": [],
            "block": chip["block"],
            "choices": choices("Ω", [rule["pullup_ohm"]]),
            "count": 2 - count,
            "issue": f"两线控制须有独立上拉，已找到 {count} 颗。核对接口模式、供电域和控制总线，补足实际缺口。",
        }


def verify_scope(issue, note, before, after, available_refs):
    kind = issue["kind"]
    cited = set(note["refs"])
    if kind == "duplicate_output":
        require(
            cited == set(issue["refs"])
            and all(
                re.search(
                    r"(?<![A-Z0-9])" + re.escape(ref) + r"(?![A-Z0-9])",
                    note["action"],
                    re.IGNORECASE,
                )
                for ref in cited
            )
            and re.search(
                r"撤|去掉|移除|去除|取消|精简|删|remove|omit|withdraw",
                note["action"],
                re.IGNORECASE,
            )
            and re.search(r"保留|留用|采用|keep|retain", note["action"], re.IGNORECASE),
            "需明确复核全部重复支路，逐一列明保留和撤回位号",
        )
        cited.intersection_update(after)
        for side, path in issue["channels"].items():
            kept = set(path["series"]) & cited
            require(
                len(kept) == 1
                and all(
                    after[ref]["mpn"] == before[ref]["mpn"]
                    and after[ref]["refs"] == [ref]
                    and channel(after[ref]) == side
                    for ref in kept
                ),
                "必须逐声道保留一颗原串阻，不可合并或调换用途",
            )
    elif kind == "control_pulls":
        require(
            cited <= available_refs and len(cited) == issue["count"],
            "控制上拉须使用独立新位号，数量须与缺口一致",
        )
        available_refs.difference_update(cited)
    else:
        require(
            cited == set(issue["refs"]) and cited <= after.keys(),
            "修正阻容必须保留对应的原位号",
        )
    require(
        len({after[r]["mpn"] for r in cited}) == 1
        and all(
            after[r]["mpn"] in issue["choices"]
            and after[r]["block"]
            == (issue["block"] if kind == "control_pulls" else before[r]["block"])
            and set(after[r]["refs"]) <= cited
            and matches(kind, after[r])
            for r in cited
        ),
        "阻容型号、用途、位号或所属模块与核实的缺口不符",
    )
    for r in cited:
        role = after[r]["reason"]
        label = issue["choices"][after[r]["mpn"]]["value"]
        for number, unit in re.findall(
            r"(?<![A-Za-z0-9.])([0-9]+(?:\.[0-9]+)?\s*[mMkKµμunp]?)\s*(Ω|欧姆?|ohms?|F)(?![a-zA-Z])",
            role,
            re.IGNORECASE,
        ):
            si = "F" if unit.upper() == "F" else "Ω"
            expected = nominal.value_in_si(label, si)
            value = nominal.value_in_si(number + si, si)
            require(
                expected and value and abs(expected - value) <= expected * 1e-12,
                "修订后用途说明中的阻容标称值与所选型号不符",
            )


def verify_paths(record, issues, response):
    """Accept a new selection only after checking its independent physical function."""
    if not any(p["kind"] in KINDS for p in issues):
        return
    items = electrical.inventory(record, record["catalog"])
    parts = {p["ref"]: p for p in items}
    rows = electrical.repair_catalog(record["catalog"])
    for note in response["findings"]:
        issue = issues[note["issue"] - 1]
        kind = issue["kind"]
        if kind not in KINDS:
            continue
        refs = set(note["refs"])
        if kind == "duplicate_output":
            refs.intersection_update(parts)
            paths = electrical.passive_headphone_paths(items)
            rule = electrical.CODECS[issue["model"]]
            require(
                len(paths) == len(refs) == 2
                and [p["pin"] for p in paths] in rule["pairs"]
                and {p["terminal"] for p in paths} == set(issue["channels"])
                and {p["resistor"] for p in paths} == refs
                and all(
                    p["ref"] == issue["device"]
                    and p["jack"] == issue["jack"]
                    and p["resistor"] in issue["channels"][p["terminal"]]["series"]
                    and p["capacitor"] == issue["channels"][p["terminal"]]["capacitor"]
                    and p["nominal_uf"] == rule["coupling_uF"]
                    and p["ohms"] == rule["series_ohm"]
                    for p in paths
                ),
                "精简重复串阻后未核实两个独立的隔直输出或被撤销位号仍在使用",
            )
        for ref in refs:
            p = parts[ref]
            fact = issue["choices"].get(p["mpn"])
            require(
                fact
                and p["code"] == fact["code"]
                and p["package"] == fact["package"]
                and p["labels"] == {"1": "1", "2": "2"}
                and electrical.observed_part(p, rows[p["code"]])
                and any(
                    (v := nominal.value_in_si(fact["value"], u))
                    and v == nominal.value_in_si(p.get("nominal"), u)
                    for u in ("F", "Ω")
                ),
                ref + " 对应的实查阻容参数不符",
            )
        if kind == "usb_series":
            chips = [p for p in items if p["mpn"] == issue["model"]]
            ports = [
                p
                for p in items
                if electrical.PORT.fullmatch(p["ref"]) and "CC1" in p["labels"].values()
            ]
            require(len(chips) == len(ports) == 1, "USB 串阻缺少唯一受电下载口")
            pair = electrical.data_links(items, chips[0], ports[0])
            require(
                pair and {p["ref"] for _, _, p in pair if p} == refs,
                "原模型更换的串阻未分接到两根 USB 数据线",
            )
            continue
        chip = parts[issue["device"]]
        require(
            chip["mpn"] == issue["model"]
            and electrical.observed_part(chip, rows[chip["code"]]),
            "输出器件型号、位号或实查引脚与选料依据不符",
        )
        if kind == "control_pulls":
            nets = electrical.named(chip)
            lines = {nets["CCLK"], nets["CDATA"]}
            rail = nets["PVDD"]
            require(
                rail
                and rail != "GND"
                and nets["CE"] in ("GND", rail)
                and len(lines) == 2
                and not lines.intersection({rail, "GND", None}),
                "两线控制的地址、电源或时钟数据网络不正确",
            )
            pulls = set()
            for net in lines:
                fitted = [
                    r
                    for r in items
                    if re.fullmatch(r"R\d+", r["ref"])
                    and set(r["pins"].values()) == {net, rail}
                    and nominal.value_in_si(r.get("nominal"), "Ω")
                ]
                require(len(fitted) == 1, "控制线上缺少独立上拉或存在重复上拉")
                pulls.add(fitted[0]["ref"])
            require(refs <= pulls, "新增上拉未接至实查控制线")
        else:
            field = (
                "resistor"
                if kind in ("output_series", "duplicate_output")
                else "capacitor"
            )
            outputs = electrical.passive_headphone_paths(items)
            require(
                refs <= {p[field] for p in outputs if p["ref"] == chip["ref"]},
                "修订的输出阻容未串接到实际耳机触点",
            )
