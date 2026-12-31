"""Review declarations for wired, dedicated data pins without moving copper."""

import re

from . import branch_review, electrical, regulators, som_catalog, usb_port
from .circuit import fields, require
from .synthesis import STRING, array, obj

SCHEMA = array(
    obj(pin=STRING, net=STRING, side={"type": "string", "enum": ["D-", "D+"]})
)
PROMPT = """
另返回 declare_signals 数组。interface_review 是已有物理连接的实查端点，请对照原表的 signals、接口用途和专用脚逐项检查。声明遗漏会导致非供电路径无法追踪。
若需补声明，每个漏项填写 {"pin":"主控位号.物理脚号","net":"主控端的现有网络名","side":"D-或D+"}，用 kind=fix 列出对应的专用脚。只补齐实际遗漏的信号，不动接线，不要在 changes 回显。若端点或功能不符则列为 block。补声明不能代替改线或运行实测。
"""


PAIR_PROMPT = """
另返回 declare_signals 数组。interface_review 列出遗漏专用信号的物理脚和串阻位号。独立追踪接口两种插向与串阻两端，同时判定信号声明与接线。
每个遗漏物理脚填写 {"pin":"主控位号.物理脚号","net":"修订后主控侧网络","side":"D-或D+"}，更改物理网络还须单独逐脚填写 changes。
两种记录都要有，declare_signals.net 与对应 changes.after 必须相同。用 fix 标明主控物理脚。若实际线路或功能不符则列为 block。
"""


WITHDRAW = array(obj(pin=STRING, label=STRING, net=STRING))
WITHDRAW_PROMPT = """
逐脚对比 power_declarations 的实查脚名、原接线与原 signals。只可把确无固件用途的电源或地从声明表撤回。
另返回 withdraw_signals 数组，每项 {"pin":"位号.物理脚","label":"原物理脚名","net":"原实接网络"}。这些脚也要逐一用 kind=fix 定位。
原物理连接必须全部保留，不在 changes 中回显，也不准撤回接口、启动、复位、时钟、按键等信号。有功能冲突应列 block。
"""


def power_only(record, raw):
    """Expose only unambiguous declarations on physically verified supply pins."""
    signals = raw.get("signals", [])
    if not signals or any(
        type(s) is not dict
        or type(s.get("pin")) is not str
        or type(s.get("role")) is not str
        for s in signals
    ):
        return {}
    roles = {s["pin"]: s["role"] for s in signals}
    if len(roles) != len(signals):
        return {}
    catalog, parts = branch_review.inventory(record, raw)
    roots = [p for p in parts if p["mpn"] == record["hardware"]["mpn"]]
    if len(roots) != 1 or not electrical.observed_module(
        roots[0], catalog[roots[0]["code"]]
    ):
        return {}
    root = roots[0]
    rails = electrical.source_rails({p["ref"]: p for p in parts})
    if len(rails) != 1 or rails[0] not in regulators.OUTPUT_3V3:
        return {}
    evidence = {}
    for n, label in root["labels"].items():
        if label not in ("GND", "3V3"):
            continue
        net = root["pins"][n]
        if net != ("GND" if label == "GND" else rails[0]):
            return {}
        pin = root["ref"] + "." + n
        if pin not in roles:
            continue
        # A mixed declaration could hide a real missing user signal. A label
        # alone is insufficient, as is a guessed rail based on the net name.
        pattern = (
            r"GND|GROUND|电源地|接地|地线|地"
            if label == "GND"
            else r"\+?3(?:V3|\.3V)|VDD|VCC|电源|供电|POWER|SUPPLY"
        )
        if not re.fullmatch(
            rf"(?:{pattern}|主控|模组|引脚|脚|[\s_()（）,，/、:：-])+",
            roles[pin],
            re.IGNORECASE,
        ) or not re.search(pattern, roles[pin], re.IGNORECASE):
            return {}
        evidence[pin] = {"label": label, "net": net, "role": roles[pin]}
    if len(evidence) == len(roles):
        return {}
    return evidence


def validate_withdrawals(data, answer, fixes):
    facts = data.get("power_declarations", {})
    rows = answer.get("withdraw_signals", [])
    require(len(rows) == len(facts), "须逐一复核电源与地的固件声明并保留原接线")
    removed = set()
    for row in rows:
        fields(row, "pin", "label", "net")
        pin = row["pin"]
        require(
            type(pin) is str
            and pin in facts
            and pin not in removed
            and pin in fixes
            and all(row[k] == facts[pin][k] for k in ("label", "net")),
            "撤回项必须是原表实查的电源或地脚，逐一列明原网名、实查脚名和 fix 依据",
        )
        removed.add(pin)
    return removed


def withdraw(record, raw, data, answer):
    if not answer.get("withdraw_signals"):
        return raw
    facts = power_only(record, raw)
    require(facts and data["power_declarations"] == facts, "撤回声明缺少原始供电证据")
    removed = {r["pin"] for r in answer["withdraw_signals"]}
    require(removed == facts.keys(), "撤回的物理脚与供电证据不符")
    return {**raw, "signals": [r for r in raw["signals"] if r["pin"] not in removed]}


def port_scope_allows_data(record, raw, port):
    roles = [r["reason"] for r in record["assignments"] if port["ref"] in r["refs"]]
    access = [r["access"] for r in raw["mechanical"] if r["ref"] == port["ref"]]
    scope = [record["hardware"].get(k, "") for k in ("power", "topology")]
    return len(roles) == len(access) == 1 and not any(
        usb_port.data_constraint(t) for t in [*roles, *access, *scope]
    )


def measured_port(record, items, catalog, port, links, protection):
    """Recognize a wired data port even when its bill row only describes power.

    This is evidence for reviewing declarations on existing copper only. Never
    use it to add a port, change a wire or override an exclusive power brief.
    """
    if (
        not protection
        or not all(r and usb_port.verified_series(r, catalog) for _, _, r in links)
        or any(electrical.serial_bridge(p) for p in items)
        or electrical.bus_supplies({p["ref"]: p for p in items}).get(
            protection["pins"]["5"]
        )
        != port["ref"]
    ):
        return False
    # The two series parts and protector belong to this physical path. A
    # generic USB mention on an unrelated bill row proves nothing.
    devices = {protection["ref"], *(r["ref"] for _, _, r in links)}
    return any(
        devices.intersection(row["refs"])
        and re.search(r"USB.{0,10}(?:数据|D[+−-]|data)", row["reason"], re.IGNORECASE)
        and not usb_port.data_constraint(row["reason"])
        for row in record["assignments"]
    )


def inspect(record, raw):
    """The port, series paths, signal identities and all other loads must agree."""
    if usb_port.data_constraint(record["description"]):
        return {}
    catalog, items = branch_review.inventory(record, raw)
    path = usb_port.path(items)
    if not path:
        return {}
    chip, port, links = path
    profile = som_catalog.CATALOG[chip["mpn"]]
    protection = usb_port.through_protector(items, port, links, catalog)
    current = (record.get("review_inputs") or [{}])[-1]
    measured = current.get("draft_checks", 0) >= 39
    if measured and not port_scope_allows_data(record, raw, port):
        return {}
    if not (
        chip["mpn"] == record["hardware"]["mpn"]
        and electrical.observed_module(chip, catalog[chip["code"]])
        and electrical.observed_part(port, catalog[port["code"]])
        and port["ref"] in {r["ref"] for r in raw["mechanical"]}
        and (
            any(
                port["ref"] in r["refs"]
                and re.search(
                    r"下载|烧录|调试|数据|download|debug|data",
                    r["reason"],
                    re.IGNORECASE,
                )
                for r in record["assignments"]
            )
            or measured
            and measured_port(record, items, catalog, port, links, protection)
        )
    ):
        return {}
    used = {s["pin"] for s in raw["signals"]}
    evidence = {}
    for n, side, (outer, inner, series) in zip(
        profile.usb_pads, ("D-", "D+"), links, strict=True
    ):
        ref = chip["ref"] + "." + str(n)
        if (
            not inner
            or list(chip["pins"].values()).count(inner) != 1
            or list(port["pins"].values()).count(outer) != 2
            or series
            and not electrical.observed_part(series, catalog[series["code"]])
            or any(
                p is not chip
                and p is not port
                and p is not series
                and p is not protection
                and {inner, outer}.intersection(p["pins"].values())
                for p in items
            )
        ):
            return {}
        if ref not in used:
            evidence[ref] = {
                "side": side,
                "net": inner,
                "outer": outer,
                "port": port["ref"],
                "series": series["ref"] if series else None,
            }
    return evidence


def role(side):
    return "原生 USB " + side + " 专用数据线，核对下载或调试路径，禁止当作普通数字口"


def validate(data, answer, fixes):
    missing = data.get("interface_review", {})
    proposals = answer.get("declare_signals", [])
    require(len(proposals) == len(missing), "须逐一复核实际缺失的专用信号声明")
    seen = set()
    for proposal in proposals:
        fields(proposal, "pin", "net", "side")
        pin = proposal["pin"]
        require(
            type(pin) is str
            and pin in missing
            and pin in fixes
            and pin not in seen
            and all(proposal[k] == missing[pin][k] for k in ("net", "side")),
            "专用信号的真实物理脚、极性、网络或修订依据不符",
        )
        seen.add(pin)
    if data.get("paired_declarations"):
        edits = {
            row["pin"]: row.get("after")
            for row in answer["changes"]
            if type(row) is dict and type(row.get("pin")) is str
        }
        require(
            seen and all(edits.get(pin) == missing[pin]["net"] for pin in seen),
            "只补信号声明无法接通串阻，declare_signals 和 changes 必须同时包含遗漏的专用脚及修订后网名",
        )
        return set()
    return seen


def verify(record, answer):
    for item in answer.get("withdraw_signals", []):
        ref, n = item["pin"].split(".")
        device = record["devices"][ref]
        require(
            item["pin"] not in record["signals"]
            and device["pins"][n] is not None
            and device["labels"][n] == item["label"],
            "撤回供电声明后仍有固件绑定或物理连接改变",
        )
    for item in answer.get("declare_signals", []):
        ref, n = item["pin"].split(".")
        actual = record["devices"][ref]["pins"][n]
        require(
            actual
            and record["signals"][item["pin"]]
            == {"net": actual, "role": role(item["side"])},
            "实际信号与原模型补充的接口声明不一致",
        )
