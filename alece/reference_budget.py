"""Keep the physical reference networks, the bill and available local sites in sync."""

import re
from collections import Counter

from . import bill_review, electrical, nominal, passive_repair, trusted_parts
from .circuit import fields, require
from .synthesis import STRING, array, obj

DECISION = array(
    obj(
        ref=STRING,
        pin=STRING,
        existing=STRING,
        action={"type": "string", "enum": ["withdraw", "retain", "unresolved"]},
        reason=STRING,
    )
)

WIRING = (
    "reference_budget 来自实查引脚和物料。1µF=1000nF，100nF=0.1µF。按物理脚分别清点每个标称值，"
    "即便物料行有多个位号，也须逐颗分配到对应支路，不能把同组位号全接到第一个参考网。"
    "required_uF 为资料要求，local_sites_uF 为当前可就近放置的容量，额外位置不要求填满。"
    "独立参考网只接本脚和对地电容，不可与供电去耦、隔直等共用。逐脚检查 supply_pins。"
    "提交 additions 前重算已有接线中每个容量的颗数，只有现有清单确实不足才申请。"
)
RECHECK = """
reference_proposals 是原逐脚表附带、尚未采纳的补件申请。结合 reference_branches 中的真实接线逐项独立复核，100nF=0.1µF。
另返回 reference_decisions 数组，每项 {"ref":"申请位号","pin":"对应芯片物理脚","existing":"同容量已接电容位号","action":"withdraw或retain或unresolved","reason":"容量、实接端点和判断依据"}。
若原连接已满足要求且申请重复，选 withdraw 并写清对应实接器件。撤回申请不改原清单、接线或用户要求，不列为改线 fix，不写入 changes 或 add_caps。确需增加选 retain，证据不足选 unresolved，并明确 block。
"""
REDISTRIBUTE = """
reference_branches 给出同一器件各独立参考脚及真实负载。required_uF 是逐脚资料要求，local_sites_uF 是可核对的近端布局位置，不是原厂上限。100nF=0.1µF。
先复核 reference_terminals 中存在重复分配的电容。按实际容量缺口在同器件各独立参考网之间重新分配，保留每颗现有器件和接地端。只有实际改动的电容非接地端填写 changes，active=-1，逐脚列 fix。不得移走原支路所需容量或使用供电去耦。
移接后重算各脚，add_caps 只列仍缺的电容，没有剩余缺口时填 []。不能满足就列 block。
"""


def sites(rule, label):
    slots = list(rule["bypass_sites"][label])
    if extra := electrical.optional_reference_site(rule, label):
        slots.append(extra)
    return [round(nominal.value_in_si(slot[0], "F") * 1e6, 6) for slot in slots]


def wiring(instances, rows):
    """Expand repeated designators and normalize only inspected component values."""
    catalog = electrical.repair_catalog(rows)
    targets = {}
    capacitors = {}
    for ref, code in instances.items():
        row = catalog.get(code)
        if not row:
            return {}
        labels = dict(row["pins"])
        part = {
            **row["part"],
            "ref": ref,
            "labels": labels,
            "pins": dict.fromkeys(labels),
            "nominal": row.get("nominal"),
        }
        if not electrical.observed_part(part, row):
            continue
        model = part["mpn"]
        if (rule := electrical.CODECS.get(model)) and trusted_parts.matches(model, row):
            for n, label in labels.items():
                if required := rule["references"].get(label):
                    targets[ref + "." + n] = {
                        "label": label,
                        "required_uF": required,
                        "local_sites_uF": sites(rule, label),
                    }
        if value := nominal.value_in_si(part.get("nominal"), "F"):
            capacitors[ref] = round(value * 1e6, 6)
    return {"pins": targets, "bill_uF": capacitors} if targets else {}


def observe(record, raw, *, existing=False):
    """Only isolated branches on positively identified devices can exchange parts."""
    catalog = electrical.repair_catalog(record["catalog"])
    parts = electrical.pending_inventory(raw, record["instances"], catalog)
    rails = set(electrical.source_rails({p["ref"]: p for p in parts}))
    reserved = {s["pin"].split(".")[0] for s in raw["signals"]}
    reserved.update(r["ref"] for r in raw["mechanical"])
    facts = {}
    for chip in parts:
        rule = electrical.CODECS.get(chip["mpn"])
        row = catalog[chip["code"]]
        if not (
            rule
            and trusted_parts.matches(chip["mpn"], row)
            and electrical.observed_part(chip, row)
        ):
            continue
        for n, label in chip["labels"].items():
            if not (required := rule["references"].get(label)):
                continue
            pin = chip["ref"] + "." + n
            net = chip["pins"][n]
            if (
                not net
                or net in {"GND", *rails}
                or list(chip["pins"].values()).count(net) != 1
                or any(s["pin"] == pin for s in raw["signals"])
            ):
                continue
            loads = {}
            for part in parts:
                pads = part["pins"]
                if part is chip or net not in pads.values():
                    continue
                value = passive_repair.capacitor_uf(
                    part, catalog[part["code"]], existing=existing
                )
                if (
                    not value
                    or set(pads.values()) != {"GND", net}
                    or part["ref"] in reserved
                ):
                    break
                hot = next(k for k, v in pads.items() if v == net)
                loads[part["ref"] + "." + hot] = value
            else:
                facts[pin] = {
                    "label": label,
                    "net": net,
                    "required_uF": required,
                    "local_sites_uF": sites(rule, label),
                    "loads_uF": loads,
                    "source": rule["source"],
                }
    return facts


def deficit(row):
    return Counter(row["required_uF"]) - Counter(row["loads_uF"].values())


def excess(row):
    return Counter(row["loads_uF"].values()) - Counter(row["local_sites_uF"])


def proposals(record, raw, extra, *, existing=False):
    """Challenge only unused proposals for a value already present on that pin."""
    if not extra or passive_repair.FIXED.search(record["description"]):
        return {}
    facts = observe(record, raw, existing=existing)
    if not facts or any(deficit(r) or excess(r) for r in facts.values()):
        return {}
    roles = {ref: item for item in record["assignments"] for ref in item["refs"]}
    blocked = set(roles) | bill_review.retired_refs(record)
    candidates = {}
    for item in extra:
        fields(item, "block", "mpn", "reason", "refs")
        if not (
            type(item["block"]) is int
            and type(item["mpn"]) is str
            and type(item["reason"]) is str
            and 0 < len(item["reason"]) <= 240
            and type(item["refs"]) is list
            and len(item["refs"]) == 1
            and re.search(
                r"去耦|对地|旁路|bypass|decoupl", item["reason"], re.IGNORECASE
            )
            and not re.search(
                r"备用|滤波|并联|额外|电源|隔直|供电|optional|additional|power",
                item["reason"],
                re.IGNORECASE,
            )
        ):
            return {}
        ref = item["refs"][0]
        if (
            type(ref) is not str
            or not re.fullmatch(r"C[1-9]\d?", ref)
            or ref in blocked
            or ref in candidates
            or any(m["ref"] == ref for m in raw["mechanical"])
            or any(s["pin"].startswith(ref + ".") for s in raw["signals"])
            or item["mpn"].lower() in record["description"].lower()
        ):
            return {}
        matches = [
            (pin, terminal.split(".")[0], value)
            for pin, row in facts.items()
            if roles[pin.split(".")[0]]["block"] == item["block"]
            and re.search(
                rf"(?<![A-Z0-9]){re.escape(row['label'])}(?![A-Z0-9])",
                item["reason"],
                re.IGNORECASE,
            )
            for terminal, value in row["loads_uF"].items()
            if roles[terminal.split(".")[0]]["mpn"] == item["mpn"]
            and value in row["required_uF"]
        ]
        if len(matches) != 1:
            return {}
        pin, installed, value = matches[0]
        candidates[ref] = {"pin": pin, "existing": installed, "uF": value}
    if len({r["existing"] for r in candidates.values()}) != len(candidates):
        return {}
    return candidates


def decisions(data, answer):
    decisions = answer["reference_decisions"]
    matches = data["reference_matches"]
    require(
        type(decisions) is list and len(decisions) == len(matches),
        "须逐一复核原始参考电容补件申请",
    )
    seen = set()
    for row in decisions:
        fields(row, "ref", "pin", "existing", "action", "reason")
        ref = row["ref"]
        require(
            type(ref) is str
            and ref not in seen
            and ref in matches
            and row["action"] == "withdraw"
            and row["pin"] == matches[ref]["pin"]
            and row["existing"] == matches[ref]["existing"]
            and type(row["reason"]) is str
            and 0 < len(row["reason"].strip()) <= 240,
            "只有独立核实同一物理脚的实接同值电容后，原模型才能撤回重复申请",
        )
        seen.add(ref)


def verify(record, entry):
    """Compiled nets may be renamed. Bind withdrawn duplicates by physical pins."""
    if not entry["response"].get("reference_decisions"):
        return
    paths = bill_review.reference_paths(record, include_all=True)
    for decision in entry["response"]["reference_decisions"]:
        ref = decision["ref"]
        match = entry["reference_matches"][ref]
        require(
            ref not in record["instances"]
            and paths[match["pin"]]["capacitors_uF"].get(match["existing"])
            == match["uF"],
            "撤回申请的位号被复用或对应原件未在目标参考脚上",
        )


def corrected_note(entry, note):
    """Preserve the source claim and every test caveat with its resolution."""
    if not re.search(
        r"缺|补齐|补件|申请|增加|追加|不足|additions", note, re.IGNORECASE
    ):
        return []
    rows = entry["reference_branches"]
    findings = []
    for ref, match in entry["reference_matches"].items():
        pin = match["pin"]
        label = rows[pin]["label"]
        if re.search(
            rf"(?<![A-Z0-9])(?:{re.escape(label)}|{re.escape(pin)}|{ref})(?![A-Z0-9])",
            note,
            re.IGNORECASE,
        ):
            findings.append(
                f"{pin} {label} 已接 {match['existing']}（{match['uF']:g} µF）。"
                f"原模型撤回重复申请 {ref}，仍需实测有效容量、偏置和纹波。"
            )
    return ["原稿记录（以下补件已复核）· " + note, *findings] if findings else []


def terminals(record, facts):
    """List eligible non-ground pads only. The model chooses each move."""
    if passive_repair.FIXED.search(record["description"]):
        return {}
    allowed = {}
    for pin, row in facts.items():
        surplus = Counter(row["loads_uF"].values()) - Counter(row["required_uF"])
        for pad, value in row["loads_uF"].items():
            if surplus[value] and any(
                other.split(".")[0] == pin.split(".")[0] and deficit(target)[value]
                for other, target in facts.items()
            ):
                allowed[pad] = pin
    return allowed


def transfers(data, answer):
    """Witness each move against the original multiset, independent of edit order."""
    facts = data["reference_branches"]
    allowed = data["reference_terminals"]
    remaining = {p: deficit(row) for p, row in facts.items()}
    surplus = {
        p: Counter(row["loads_uF"].values()) - Counter(row["required_uF"])
        for p, row in facts.items()
    }
    moved = set()
    for edit in answer["changes"]:
        pad = edit["pin"]
        if pad not in allowed:
            continue
        source = allowed[pad]
        row = facts[source]
        value = row["loads_uF"][pad]
        targets = [
            p
            for p, info in facts.items()
            if info["net"] == edit["after"] and p.split(".")[0] == source.split(".")[0]
        ]
        require(
            len(targets) == 1
            and edit["before"] == row["net"]
            and edit["active"] == -1
            and pad not in moved
            and surplus[source][value] > 0
            and remaining[targets[0]][value] > 0
            and any(
                f["kind"] == "fix" and pad in f["pins"] for f in answer["findings"]
            ),
            "移接仅限同一器件同容量缺口，保留原脚必需电容和地端，逐项列 fix 和 active=-1",
        )
        remaining[targets[0]][value] -= 1
        surplus[source][value] -= 1
        moved.add(pad)
    require(
        not any(
            left & needed
            for source, left in surplus.items()
            for target, needed in remaining.items()
            if source.split(".")[0] == target.split(".")[0]
        ),
        "其他参考脚仍有同值多余电容，须先重新分配已有器件，不能重复补件",
    )
    return moved


def check_sites(record):
    """A supported footprint needs a local, auditable site for every shunt."""
    for pin, branch in bill_review.reference_paths(record, include_all=True).items():
        ref = pin.split(".")[0]
        rule = electrical.CODECS[record["devices"][ref]["mpn"]]
        extra = Counter(branch["capacitors_uF"].values()) - Counter(
            sites(rule, branch["label"])
        )
        require(
            not extra,
            f"{pin} {branch['label']} 超出可独立核实的近端布局位置 {dict(extra)} µF×个数。"
            "这是当前布局能力限制，需重新核对电容分配，不能以删件解决。",
        )
