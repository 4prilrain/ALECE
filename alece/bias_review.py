"""Model-selected bias parts for isolated, measured input branches."""

import re
from copy import deepcopy

from . import (
    bill_review,
    branch_review,
    control_panel,
    electrical,
    regulators,
    som_catalog,
    strap_repair,
    strap_review,
    system_review,
)
from .circuit import fields, require
from .synthesis import STRING, array, obj

SCHEMA = array(
    obj(
        kind={"type": "string", "enum": ["fix"]},
        pin=STRING,
        ref=STRING,
        code=STRING,
        rail=STRING,
        reason=STRING,
        problem=STRING,
        basis=STRING,
        action=STRING,
    )
)
PARTS = array(obj(pin=STRING, ref=STRING, code=STRING, rail=STRING, reason=STRING))
PROMPT = """
另返回 add_pulls 数组。根据 bias_review 的原始采样条件、实际负载、逻辑电源和已查物料自行判断。
若需要外接上拉，每个支路用一颗独立电阻。add_pulls 只列五个物料字段 {"pin":"主控位号.物理脚号","ref":"新电阻位号","code":"实查立创料号","rail":"接入的实际逻辑电源网名","reason":"采样条件、阻值及依据"}。
所有问题说明统一写在 findings。每颗上拉给一条独立 kind=fix，pins 数组只填该主控物理脚，problem、basis 和 action 写问题、端点证据及实际接法。留待实测的风险另列 verify。findings 共不超过 12 条。
逐条以 fix 定位到主控物理脚，不在 changes 中改动这些脚。下载键按下时仍可接地。
pending 非空时，先保留每个待补件的原位号、型号与用途并逐一接入。另有未覆盖的必需浮空脚时，须在本次同时为每脚选一颗独立电阻。不得重复补件。新位号使用未占用的 R 加数字。
不可把独立采样脚短接。未解决的电平冲突列为 block，采样波形和实际下载操作列为 verify。不需要时 add_pulls 为 []。
"""


def check_parts(answer):
    """Validate a one-to-one material/finding join without adding or removing edits."""
    if "add_pulls" not in answer:
        return answer
    parts, findings = answer["add_pulls"], answer.get("findings")
    require(
        type(parts) is list and type(findings) is list,
        "add_pulls 和 findings 必须分别为数组",
    )
    seen = set()
    refs = set()
    missing = []
    for row in parts:
        fields(row, *PARTS["items"]["required"])
        pin, ref = row["pin"], row["ref"]
        require(
            type(pin) is str
            and type(ref) is str
            and pin not in seen
            and ref not in refs,
            "独立上拉的输入脚或电阻位号重复",
        )
        fixes = [
            f
            for f in findings
            if isinstance(f, dict) and f.get("kind") == "fix" and f.get("pins") == [pin]
        ]
        if len(fixes) != 1:
            missing.append(pin)
        seen.add(pin)
        refs.add(ref)
    require(
        not missing,
        f"有 {len(missing)} 个上拉补件没有唯一单脚依据（{'、'.join(missing)[:150]}）。"
        f"共 {len(parts)} 行 add_pulls，必须有 {len(parts)} 条对应的独立 fix。"
        "每条 pins 只写一个物理脚，逐项说明该脚的实际网络、电平依据和接法。"
        "多脚合写不计入。若还需改线，在同一条 fix 说明并在 changes 提交。",
    )
    return answer


def split_pulls(answer, *, distinct=False):
    """Project one explicit model decision into the bill and the findings ledger."""
    if "add_pulls" not in answer:
        return answer
    pulls, findings = answer["add_pulls"], answer.get("findings")
    require(
        type(pulls) is list and type(findings) is list,
        "add_pulls 和 findings 必须分别为数组",
    )
    parts = []
    edits = []
    for row in pulls:
        require(
            type(row) is dict
            and row.get("kind") == "fix"
            and set(row) == set(SCHEMA["items"]["required"]),
            "每条 add_pulls 必须是完整的单脚 fix，包含 pin、ref、code、rail、reason、problem、basis 和 action",
        )
        if distinct:
            # A pin can also be the subject of a genuine independent rewire.
            # Preserve both decisions in that case. Never drop raw findings.
            pin = row["pin"]
            require(
                not any(
                    isinstance(f, dict)
                    and f.get("kind") == "fix"
                    and f.get("pins") == [pin]
                    for f in findings
                )
                or any(
                    isinstance(c, dict) and c.get("pin") == pin
                    for c in answer.get("changes", [])
                ),
                f"{pin} 上拉补件只在 add_pulls 提交一次完整 fix，"
                "请自行合并依据并移除 findings 里重复的单脚 fix。保留实测 verify 和其他改线。",
            )
        parts.append({k: row[k] for k in ("pin", "ref", "code", "rail", "reason")})
        edits.append(
            {k: row[k] for k in ("kind", "problem", "basis", "action")}
            | {"pins": [row["pin"]]}
        )
    return {**answer, "add_pulls": parts, "findings": [*findings, *edits]}


def new_sites(
    record, raw, chip, items, catalog, profile, keys, signals, *, prospective
):
    """Only offer unused sample inputs whose purpose and required level are known."""
    if not prospective and not (record.get("review_inputs") or [{}])[-1].get(
        "independent_bias"
    ):
        return {}
    used = {v.upper() for p in items for v in p["pins"].values() if v}
    sites = {}
    for number in profile.floating_straps:
        n = str(number)
        pin = chip["ref"] + "." + n
        label = profile.pins[n]
        net = "STRAP_" + label
        if chip["pins"][n] is not None or pin in signals or net.upper() in used:
            continue
        facts = {"from_nc": True, "label": label, "net": net, "loads": []}
        if (number, 1) in profile.download_straps and len(keys) == 1:
            facts.update(
                purpose="download",
                download_level=1,
                condition="该独立采样脚原为 NC，内部浮空。已核实独立下载键，进入下载时此脚须保持高电平。",
                source=f"{chip['mpn']} v{profile.revision} Tables 4-1, 4-3",
            )
        elif (
            profile.usb_debug_select
            and profile.usb_debug_select[0] == number
            and profile.usb_debug_select[2]
            and (
                target := strap_review.usb_target(
                    record, raw, items, catalog, chip, profile, unconnected=True
                )
            )
        ):
            facts.update(
                purpose="usb_debug",
                path=target,
                condition="该调试来源选择脚原为 NC，内部浮空。原厂要求由外部电路确定电平。只有在熔丝允许两种来源且启用绑带选择时，高选原生 USB，低选外部调试脚。根据实际接口独立核对，不能当作下载键或普通信号。不得假设已读取熔丝。",
                source=f"{chip['mpn']} v{profile.revision} {profile.usb_debug_select[1]}",
            )
        else:
            continue
        sites[pin] = facts
    return sites


def required_site(site):
    """An obligatory sample, or an input selected for hardware-only bias."""
    return bool(
        site.get("from_nc")
        or site.get("download_level") == 1
        or site.get("purpose") == "operator"
    )


def direct_inputs(record, raw, chip, items, catalog, profile, signals, rail):
    """Find only dry contacts to ground on declared, ordinary inputs.

    Recompute on the proposed wiring before accepting any of the model's
    additions. A key matrix, powered contact or shared input cannot qualify.
    """
    current = (record.get("review_inputs") or [{}])[-1]
    if current.get("draft_checks", 0) < 12 or not profile.boot_input:
        return {}
    operators = control_panel.verified_controls(record, raw, items).get("operators", [])
    sites = {}
    for n in profile.digital:
        pin = chip["ref"] + "." + n
        net = chip["pins"][n]
        role = signals.get(pin, "")
        if (
            not net
            or system_review.power_label(net)
            or net in {*regulators.INPUT_5V, *regulators.OUTPUT_3V3, rail}
            or list(chip["pins"].values()).count(net) != 1
            or not re.search(
                r"输入|按键|按下|按钮|button|\bkey\b|\binput\b", role, re.IGNORECASE
            )
            or re.search(
                r"输出|复用|矩阵|双向|高有效|高电平有效|上升沿|模拟|下载|启动|复位|调试|下拉|"
                r"shared|output|matrix|analog|active[ _-]?high|pull[ _-]?down|"
                r"ADC|PWM|I[2²][SC]|UART|SPI|USB|JTAG|\bEN\b",
                role,
                re.IGNORECASE,
            )
        ):
            continue
        loads = [p for p in items if p is not chip and net in p["pins"].values()]
        if len(loads) != 1:
            continue
        switch = loads[0]
        if (
            switch["ref"] not in operators
            or not electrical.observed_part(switch, catalog[switch["code"]])
            or not electrical.switch_valid(switch)
            or set(switch["pins"].values()) != {net, "GND"}
        ):
            continue
        rule = electrical.SWITCHES[switch["mpn"]]
        if not rule.get("contact_max_ohm"):
            continue
        levels = profile.boot_input
        sites[pin] = {
            "purpose": "operator",
            "label": profile.pins[n],
            "net": net,
            "loads": [switch["ref"]],
            "rail": rail,
            "condition": "普通独立数字输入。常开触点按下接地，释放后仅剩输入脚。未配置内部偏置。",
            "source": f"{chip['mpn']} v{profile.revision} Tables 3-1, 6-3 (25°C), {rule['source']}",
            "contact_max_ohm": rule["contact_max_ohm"],
            "leakage_na": levels.leakage_na,
            "high_min_v": round(levels.high_fraction * levels.vdd, 6),
            "low_max_v": round(levels.low_fraction * levels.vdd, 6),
            "vdd": levels.vdd,
        }
    return sites


def input_levels(site, part):
    """Screen the external network alone. Firmware pull modes remain unverified."""
    from .series_inputs import _passive

    value, tolerance = _passive(part, "resistors", "Ω")
    contact, vdd = site["contact_max_ohm"], site["vdd"]
    leakage = site["leakage_na"] * 1e-9
    current = vdd / (value * (1 - tolerance)) + leakage
    pressed = current * contact
    released = vdd - leakage * value * (1 + tolerance)
    require(
        0 < pressed < site["low_max_v"] < site["high_min_v"] < released,
        "输入端按下或释放电平无法按实查偏差和接触电阻核实",
    )
    return {
        "pressed_max_v": round(pressed, 6),
        "released_min_v": round(released, 6),
        "current_max_ma": round(current * 1e3, 6),
        "tolerance_pct": tolerance * 100,
        "internal_bias_assumed": False,
        "measured": False,
    }


def inspect(record, raw, *, existing=False, prospective=False):
    text = record["description"]
    if strap_repair.FIXED.search(text) or re.search(
        r"不加|不允许补|不增加|不新增|不改|不要改|不换|不更换|保持原|固定接法|电阻|仅用|指定|禁止|共用|"
        r"no (?:extra|more|additional|changes)|unchanged|(?:not|never|n['’]t) (?:add|change|replace)",
        text,
        re.IGNORECASE,
    ):
        return {}
    catalog, items = branch_review.inventory(record, raw)
    chips = [p for p in items if p["mpn"] in som_catalog.CATALOG]
    if len(chips) != 1 or len(items) >= 96:
        return {}
    chip = chips[0]
    ref = chip["ref"]
    profile = som_catalog.CATALOG[chip["mpn"]]
    rail = electrical.named(chip).get("3V3")
    parts = {p["ref"]: p for p in items}
    if (
        not electrical.observed_module(chip, catalog[chip["code"]])
        or rail not in regulators.OUTPUT_3V3
        or electrical.source_rails(parts) != [rail]
    ):
        return {}
    roles = {
        r: group["reason"] for group in record["assignments"] for r in group["refs"]
    }
    access = {m["ref"]: m["access"] for m in raw["mechanical"]}
    signals = {s["pin"]: s["role"] for s in raw["signals"]}
    if len(access) != len(raw["mechanical"]) or len(signals) != len(raw["signals"]):
        return {}
    controls = electrical.service_controls(items)
    keys = {}
    for pin, control in controls.items():
        key = control.get("switch")
        if (
            not key
            or control["kind"] != "download"
            or "series" in control
            or key not in access
        ):
            continue
        switch = parts[key]
        purpose = re.sub(
            r"(?:不(?:作为|用作|是|作|当作|属于)|非)\s*(?:普通)?用户(?:的)?(?:按键|按钮|键|操作键|操作按键|功能键)"
            r"|\bnot (?:used as )?a user (?:key|button)\b",
            "",
            roles[key] + " " + access[key],
            flags=re.IGNORECASE,
        )
        if (
            prospective
            or (record.get("review_inputs") or [{}])[-1].get("draft_checks", 0) >= 21
        ):
            # A negated user role is not a shared control. Retain any positive
            # roles in the same description and all electrical checks below.
            purpose = re.sub(
                r"(?:不(?:作为|用作|当作|属于)|非)\s*(?:普通)?用户(?:的)?(?:计时|启动|操作|功能|交互|控制)(?:按键|按钮|键)(?=$|[，。；、,;\s])",
                "",
                purpose,
            )
        if (
            prospective
            or (record.get("review_inputs") or [{}])[-1].get("draft_checks", 0) >= 40
        ):
            purpose = strap_repair.service_purpose(purpose)
        if (
            electrical.observed_part(switch, catalog[switch["code"]])
            and strap_repair.DOWNLOAD.search(purpose)
            and not strap_repair.OTHER.search(purpose)
        ):
            keys[pin] = key
    sites = new_sites(
        record,
        raw,
        chip,
        items,
        catalog,
        profile,
        keys,
        signals,
        prospective=prospective,
    )
    sites.update(
        direct_inputs(record, raw, chip, items, catalog, profile, signals, rail)
    )
    if len(keys) != 1 and not sites:
        return {}
    choices = {
        p["code"]: p["nominal"]
        for p in items
        if electrical.verified_resistor(
            p, catalog[p["code"]], "10kΩ", existing=existing
        )
    }
    if not choices:
        return {}
    if len(keys) != 1:
        return {"candidates": sites, "inspected": choices}
    for number, level in profile.download_straps:
        n = str(number)
        pin = ref + "." + n
        label = profile.pins[n]
        net = chip["pins"][n]
        role = signals.get(pin, "")
        # A dedicated download input may be described as a button. Exclude
        # any other function even if the text also mentions downloading.
        if (
            (record.get("review_inputs") or [{}])[-1].get("passive_checks")
            and pin in keys
            and net
            and re.fullmatch(
                rf"(?:{re.escape(net)}\s*)?(?:维护)?下载(?:模式)?按键输入",
                role.strip(),
            )
            and not re.search(
                r"用户|复用|普通键|敲击|功能键|user|shared|KEY_", net, re.IGNORECASE
            )
        ):
            role = ""
        if (
            not net
            or system_review.power_label(net)
            or net in {*regulators.INPUT_5V, *regulators.OUTPUT_3V3, rail}
            or list(chip["pins"].values()).count(net) != 1
            or re.search(
                r"用户|复用|同时|兼作|长按|灯|输出|计时|按键输入|LED|KEY_|shared|output|user|PWM|I[2²]C|SPI|UART|ADC|GPIO输入",
                role,
                re.IGNORECASE,
            )
        ):
            continue
        loads = [p["ref"] for p in items if p is not chip and net in p["pins"].values()]
        required = level == 1 and number in profile.floating_straps and not loads
        recommended = (
            level == 0
            and number in profile.boot_high
            and pin in keys
            and loads == [keys[pin]]
        )
        if not (required or recommended):
            continue
        if required and not re.fullmatch(
            rf"(?:(?:BOOT|STRAP|DOWNLOAD)_)?(?:GP)?{re.escape(label)}(?:_(?:BOOT|STRAP))?",
            net,
            re.IGNORECASE,
        ):
            continue
        sites[pin] = {
            "label": label,
            "net": net,
            "loads": loads,
            "download_level": level,
            "condition": "默认浮空，下载采样须为高"
            if required
            else "独立下载键，松开启动为高，按下下载为低，资料建议外接上拉",
            "source": f"{chip['mpn']} v{profile.revision} Tables 4-1, 4-3"
            if required
            else profile.schematic_guide.split("#")[0] + "#strapping-pins",
        }
    return {"candidates": sites, "inspected": choices} if sites else {}


def pending(record, raw, additions, *, existing=False, prospective=False):
    """Only reuse a complete inspected draft if every unbound part is accounted for."""
    info = inspect(record, raw, existing=existing, prospective=prospective)
    if not info or not additions or len(additions) > len(info["candidates"]):
        return False
    available = {
        row["part"]["mpn"]
        for row in record["catalog"]
        if row["part"]["code"] in info["inspected"]
    }
    used = set()
    assigned = set(record["instances"])
    for row in additions:
        labels = [s.upper() for s in strap_repair.GPIO.findall(row["reason"])]
        refs = row["refs"]
        if (
            row["mpn"] not in available
            or len(refs) != 1
            or not re.fullmatch(r"R[1-9]\d?", refs[0])
            or refs[0] in assigned
            or len(labels) != 1
            or labels[0] in used
            or labels[0] not in {s["label"] for s in info["candidates"].values()}
            or not strap_repair.PULL_UP.search(row["reason"])
            or strap_repair.PULL_DOWN.search(row["reason"])
        ):
            return False
        used.update(labels)
        assigned.update(refs)
    # Don't spend a remaining review call on a table that still needs a
    # different single-ended circuit after *all* proposed pulls are attached.
    owners = {}
    for row in raw["connections"]:
        for pair in row["nets"]:
            net = pair.split("=", 1)[1]
            if net != "NC":
                owners.setdefault(net, set()).add(row["ref"])
    repaired = {
        s["net"]
        for s in info["candidates"].values()
        if s["label"] in used or required_site(s)
    }
    return all(len(refs) >= 2 or net in repaired for net, refs in owners.items())


def consistent_input(pin, site, changes, offered):
    """A joint edit must reproduce the entire predicted contact and input site."""
    edits = [c for c in changes if c["pin"] == pin]
    if not edits:
        return not (offered or {}).get(pin, {}).get("requires_connection")
    return (
        site.get("purpose") == "operator"
        and (offered or {}).get(pin) == dict(site, requires_connection=True)
        and len(edits) == 1
        and edits[0]["before"] == "NC"
        and edits[0]["after"] == site["net"]
        and edits[0]["active"] == 0
    )


def apply(record, raw, answer, proposed=(), *, existing=False, offered=None):
    edits = answer.get("add_pulls", [])
    info = inspect(record, raw, existing=existing)
    if not edits and not proposed:
        require(
            not any(
                required_site(site) for site in info.get("candidates", {}).values()
            ),
            "仍有浮空的必需采样脚或独立操作输入。按已核实的物料与实际接口复核，不能仅记作实测待办。",
        )
        return raw, []
    require(
        info
        and 0 < len(edits) <= len(info["candidates"])
        and len(record["instances"]) + len(edits) <= 96,
        "偏置支路必须核对实际负载和可复用物料，不能遗漏已提出的补件",
    )
    require(
        not proposed
        or (
            len(proposed) <= len(edits)
            and pending(record, raw, proposed, existing=existing)
        ),
        "待补物料与最初的上拉用途或位号不符",
    )
    expected = {row["refs"][0]: row for row in proposed}
    catalog, items = branch_review.inventory(record, raw)
    parts = {p["ref"]: p for p in items}
    new = deepcopy(raw)
    additions = []
    seen = set()
    for edit in edits:
        fields(edit, "pin", "ref", "code", "rail", "reason")
        pin, ref, code, rail = [edit[k] for k in ("pin", "ref", "code", "rail")]
        require(
            all(type(v) is str and v.strip() and len(v) <= 240 for v in edit.values())
            and pin in info["candidates"]
            and pin not in seen
            and code in info["inspected"]
            and re.fullmatch(r"R[1-9]\d?", ref)
            and ref not in record["instances"]
            and ref not in bill_review.retired_refs(record)
            and all(prior["ref"] != ref for prior in additions),
            "上拉补件必须选择未使用的电阻位号和已查库的合适料号",
        )
        seen.add(pin)
        site = info["candidates"][pin]
        owner = pin.split(".")[0]
        require(
            rail == electrical.named(parts[owner])["3V3"]
            and consistent_input(pin, site, answer["changes"], offered)
            and any(
                row["kind"] == "fix" and pin in row["pins"]
                for row in answer["findings"]
            ),
            "上拉需核对独立逻辑电源及原触点，用 fix 标记物理脚。仅可同时恢复已明确声明但未接的操作输入",
        )
        part = catalog[code]
        if ref in expected:
            require(
                expected[ref]["mpn"] == part["mpn"]
                and [
                    s.upper()
                    for s in strap_repair.GPIO.findall(expected[ref]["reason"])
                ]
                == [site["label"]],
                "上拉位号与原补件指定的用途不符",
            )
            assignment = deepcopy(expected[ref])
        else:
            require(
                not proposed or required_site(site),
                "已有待补件时只能另补独立核实的必需采样支路",
            )
            block = next(
                g["block"] for g in record["assignments"] if owner in g["refs"]
            )
            assignment = {
                "block": block,
                "mpn": part["mpn"],
                "refs": [ref],
                "reason": site["label"] + " 独立启动上拉 " + part["nominal"],
            }
        origin = {}
        if site.get("purpose") == "operator":
            pull = next(p for p in items if p["code"] == code)
            origin = {"origin": site, "levels": input_levels(site, pull)}
            if ref not in expected:
                assignment["reason"] = (
                    f"{site['label']} 操作输入 {site['loads'][0]} 独立上拉 "
                    + part["nominal"]
                )
        if site.get("from_nc"):
            n = pin.split(".")[1]
            target = next(c for c in new["connections"] if c["ref"] == owner)
            original = n + "=NC"
            require(
                target["nets"].count(original) == 1
                and not any(
                    value.split("=", 1)[1].upper() == site["net"].upper()
                    for c in new["connections"]
                    for value in c["nets"]
                ),
                "新增采样支路必须使用原空脚及独立网络",
            )
            target["nets"][target["nets"].index(original)] = n + "=" + site["net"]
            if site["purpose"] == "usb_debug" and ref not in expected:
                assignment["reason"] = (
                    site["label"]
                    + " 调试来源选择脚独立上拉 "
                    + part["nominal"]
                    + "，实际调试方式取决于熔丝与采样，未读取或修改熔丝"
                )
        new["connections"].append(
            {"ref": ref, "nets": ["1=" + rail, "2=" + site["net"]]}
        )
        additions.append(
            {
                "ref": ref,
                "code": code,
                "assignment": assignment,
                "nominal": part["nominal"],
                "rail": rail,
                "pin": pin,
                "net": site["net"],
                "source": site["source"],
                **({"origin": site} if site.get("from_nc") else origin),
            }
        )
    require(
        set(expected) <= {item["ref"] for item in additions}
        and all(
            not required_site(site) or pin in seen
            for pin, site in info["candidates"].items()
        ),
        "未修订全部必需的浮空采样端点或独立操作输入，不能按已通过处理",
    )
    for entry in additions:
        record["instances"][entry["ref"]] = entry["code"]
        record["assignments"].append(entry.pop("assignment"))
    return new, additions
