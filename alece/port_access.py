"""Reconcile a power-only label with a real, polarity-checked native USB pair.

Only the original reviewer can decide to amend the description. Keep the
original bill and wiring as evidence. This never authorizes a wire change.
"""

import re

from . import branch_review, electrical, som_catalog, usb_port
from .circuit import fields, require
from .synthesis import STRING, array, obj

SCHEMA = array(
    obj(
        ref=STRING,
        minus=STRING,
        plus=STRING,
        decision={"type": "string", "enum": ["data_connected", "power_only", "block"]},
    )
)
PROMPT = """
port_access 给出接口原始装配说明、选料用途及实查端点。请独立对照用户原话和原网表，逐一判断接口有无数据接线，检查两种插入方向及可能的串阻。
每个接口在 port_decisions 提交一行，ref 填接口位号，minus 和 plus 分别填 D-、D+ 终点的主控物理脚。decision 选 data_connected（确有数据接线，纠正原稿中仅供电的文字）、power_only（无数据接线）或 block（不符用户约束或证据不足）。
若需更正说明，单独写一条 fix，pins 同时包含接口的两对数据触点及两根线的主控物理脚，说明原稿矛盾和纠正依据。保留供电与机械条件，不为此改接、删脚、换料或新增 changes。实际通信与下载仍待实测。"""

# Only replace the exclusive statement. Do not delete a sentence describing
# orientation, housing, service access, input voltage, or a second function.
_ONLY = re.compile(
    r"(?<!不)(?:仅|只|专门)(?P<power>(?:作|作为|用作|用来|用于|提供|输入|接)?\s*"
    r"(?:5\s*[Vv]\s*)?(?:供电|受电|充电))"
    r"(?!(?:口)?\s*(?:与|和|及|、|兼|/|并|同时|还|加|[+＋]))"
    r"|(?P<negative>(?:不接|未接|不连|无|没有|不走)(?:连接|入)?\s*(?:USB\s*)?数据(?:线|对)?(?:功能|连接|接线|传输|通信)?)"
    r"(?=\s*(?:$|[，。；,;、）)！]))"
    r"|(?P<english>(?<!not )\b(?:power|charg(?:e|ing))[ -]only\b|\bno (?:USB )?data\b(?! loss))",
    re.IGNORECASE,
)


def amended(text):
    """Correct only a proven false exclusivity statement, preserving all placement text."""

    def replacement(match):
        if match["power"]:
            if re.search(r"5\s*V", match["power"], re.IGNORECASE):
                return "供电条件为" + match[0]
            return match["power"]
        return "数据对已接" if match["negative"] else "USB power and data wiring"

    new, count = _ONLY.subn(replacement, text)
    if not count:
        return text
    return new.rstrip("。，；,; ") + "。USB D−、D+ 已接，通信与下载仍待实测。"


def inspect(record, raw):
    access = {m["ref"]: m["access"] for m in raw["mechanical"]}
    roles = {r: row["reason"] for row in record["assignments"] for r in row["refs"]}
    limited = usb_port.data_constraint(record["description"])
    if not limited and not any(
        _ONLY.search(s) for s in (*access.values(), *roles.values())
    ):
        return {}
    catalog, items = branch_review.inventory(record, raw)
    chips = [p for p in items if p["mpn"] in som_catalog.CATALOG]
    if len(chips) != 1:
        return {}
    chip = chips[0]
    module = som_catalog.CATALOG[chip["mpn"]]
    if (
        module.code != chip["code"]
        or chip["mpn"] != record["hardware"]["mpn"]
        or module.observed_footprint != chip.get("footprint")
        or not electrical.observed_module(chip, catalog[chip["code"]])
    ):
        return {}
    evidence = {}
    for part in items:
        ref = part["ref"]
        if not (
            ref in access
            and electrical.PORT.fullmatch(ref)
            and {"CC1", "CC2"} <= set(part["labels"].values())
            and (limited or _ONLY.search(access[ref]) or _ONLY.search(roles[ref]))
            and electrical.observed_part(part, catalog[part["code"]])
        ):
            continue
        links = electrical.data_links(items, chip, part)
        if not links:
            continue
        pair = {}
        for side, number, (external, inner, series) in zip(
            ("D-", "D+"), module.usb_pads, links, strict=True
        ):
            pins = sorted(
                f"{ref}.{n}"
                for n, label in part["labels"].items()
                if re.fullmatch(electrical.PAIR[side], label.upper().replace("_", ""))
            )
            if len(pins) != 2:
                break
            pair[side] = {
                "contacts": pins,
                "external": external,
                "controller": f"{chip['ref']}.{number}",
                "inner": inner,
                "series": {
                    f"{series['ref']}.{n}": net for n, net in series["pins"].items()
                }
                if series
                else {},
            }
        if len(pair) == 2:
            evidence[ref] = {
                "access": access[ref],
                "role": roles[ref],
                "code": part["code"],
                "controller_code": chip["code"],
                "pair": pair,
                "constrained": limited,
            }
    return evidence


def endpoints(row):
    return {
        pin: net
        for branch in row["pair"].values()
        for pin, net in {
            **dict.fromkeys(branch["contacts"], branch["external"]),
            branch["controller"]: branch["inner"],
            **branch["series"],
        }.items()
    }


def validate(facts, answer):
    proposals = answer.get("port_decisions")
    require(
        type(proposals) is list and len(proposals) == len(facts),
        "须逐一核对接口的原始用途与实接数据线",
    )
    groups = []
    seen = set()
    for decision in proposals:
        fields(decision, *SCHEMA["items"]["required"])
        ref = decision["ref"]
        require(
            type(ref) is str and ref in facts and ref not in seen, "接口复核位号不符"
        )
        seen.add(ref)
        site = facts[ref]
        require(
            not site["constrained"],
            "用户限制了接口数据功能，不能用修改说明代替实接复核",
        )
        negative, positive = (site["pair"][key] for key in ("D-", "D+"))
        pins = {
            negative["controller"],
            positive["controller"],
            *negative["contacts"],
            *positive["contacts"],
        }
        members = set(endpoints(site))
        require(
            decision["decision"] == "data_connected"
            and decision["minus"] == negative["controller"]
            and decision["plus"] == positive["controller"]
            and not members.intersection(e["pin"] for e in answer["changes"])
            and any(
                issue["kind"] == "fix" and pins <= set(issue["pins"]) <= members
                for issue in answer["findings"]
            ),
            f"{ref} 接口说明与正反插数据触点或主控脚不一致，须用独立 fix 同时核对两种极性，保留接线",
        )
        groups.append(pins)
    return groups


def apply(raw, facts, answer):
    validate(facts, answer)
    access = []
    for row in raw["mechanical"]:
        if row["ref"] in facts:
            original = facts[row["ref"]]["access"]
            text = amended(original)
            require(
                row["access"] == original and len(text) <= 200,
                "接口原始装配说明已变化或超出长度限制",
            )
            row = {**row, "access": text}
        access.append(row)
    return {**raw, "mechanical": access}


def verify(facts, result, names):
    """Check both plug orientations again on the compiled device table."""
    for ref, site in facts.items():
        devices = result["devices"]
        require(
            result["mechanical"][ref] == amended(site["access"])
            and devices[ref]["code"] == site["code"],
            "接口修订丢失了原始插拔条件或更换了器件",
        )
        for branch in site["pair"].values():
            controller = branch["controller"].split(".")[0]
            require(
                devices[controller]["code"] == site["controller_code"],
                "接口主控身份改变",
            )
        for pin, net in endpoints(site).items():
            part, number = pin.split(".")
            require(
                names.get(net) and devices[part]["pins"][number] == names[net],
                pin + " 的数据路径与原始端点不一致",
            )
