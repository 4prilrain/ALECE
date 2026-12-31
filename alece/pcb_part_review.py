"""Account for reviewed components even when no existing pin changed net."""

import re
from html import escape

from . import electrical, jlc_ratings, nominal, pcb_repairs, system_review
from .circuit import require
from .workflow import fingerprint

TITLES = {
    "pull": "新增上拉",
    "capacitor": "新增电容",
    "selection": "换料",
    "supplement": "接线时补件",
    "material": "物料复核",
    "removed": "撤销位号",
}


def _reading(end):
    require(
        end["matches"] is True
        and end["expected"] == end["actual"]
        and type(end["pads"]) is int
        and end["pads"] > 0,
        "物料修订与实接端点不一致",
    )
    return {
        "pin": end["pin"],
        "net": end["actual"],
        "part": end["code"],
        "pads": end["pads"],
    }


def observed(proof):
    """Use the physical review after the original response has been replayed."""
    result = []
    for group, kind in (
        ("additions", "capacitor"),
        ("materials", "material"),
        ("selections", "selection"),
        ("pulls", "pull"),
    ):
        for part in proof.get(group, []):
            ends = [_reading(e) for e in part["ends"]]
            row = {"kind": kind, "ref": part["ref"], "terminals": ends}
            if kind != "material":
                require(
                    len(ends) == 3 and ends[0]["pin"] == part["pin"],
                    "补件或换料缺少对应支路",
                )
            if kind == "selection":
                row["previous"] = part["original"]
            result.append(row)
    for ref, ends in sorted(proof.get("wired_supplement", {}).items()):
        result.append(
            {"kind": "supplement", "ref": ref, "terminals": [_reading(e) for e in ends]}
        )
    for ref in proof.get("removed", []):
        result.append({"kind": "removed", "ref": ref, "terminals": []})
    return result


def _expected(parts, pin):
    device, number, net = pcb_repairs._terminal(parts, pin)
    return {
        "pin": pin,
        "net": net,
        "part": device["code"],
        "pads": device["pad_counts"][number],
    }


def _pull_supply(devices, owner, number, rail, net):
    """Trace a bias resistor to the target's power pins and a unique fed regulator."""
    target = devices[owner]
    feeds = electrical.bus_supplies(devices)
    rails = jlc_ratings.sources(devices.values(), feeds)
    require(
        rail in rails
        and rail not in feeds
        and electrical.source_rails(devices).count(rail) == 1
        and net not in rails
        and not system_review.power_label(net)
        and not system_review.power_label(target["labels"][number]),
        "上拉电源缺少可追溯的独立供电，或目标脚属于电源网络",
    )
    # The library uses voltage labels such as 3V3. Do not infer power from a net name.
    voltage, _ = rails[rail]
    voltage_label = f"{voltage:g}".replace(".", "V")
    if "V" not in voltage_label:
        voltage_label += "V"
    for label, expected in ((voltage_label, rail), ("GND", "GND")):
        pins = {
            target["pins"][n]
            for n, mark in target["labels"].items()
            if mark.upper() == label
        }
        require(pins == {expected}, "上拉电源或地与目标器件的系统库供电脚不符")


def _branch(kind, ref, ends, part, devices):
    require(
        len(ends) == 3
        and ends[0]["pin"].split(".")[0] != ref
        and ends[0]["net"]
        and set(part["pins"]) == {"1", "2"}
        and all(part["pins"].values())
        and ends[0]["net"] in part["pins"].values()
        and len(set(part["pins"].values())) == 2,
        "物料修订的目标脚与实际支路不符",
    )
    if kind == "pull":
        require(
            part["pins"]["2"] == ends[0]["net"]
            and part["pins"]["1"] not in (None, "GND")
            and nominal.value_in_si(part["value"], "Ω"),
            "上拉电阻的阻值、电源或目标脚不符",
        )
        owner, number = ends[0]["pin"].split(".", 1)
        _pull_supply(devices, owner, number, part["pins"]["1"], ends[0]["net"])
    if kind == "capacitor":
        require(
            part["pins"] == {"1": ends[0]["net"], "2": "GND"}
            and nominal.value_in_si(part["value"], "F"),
            "新增电容与参考脚、电源脚或地端不符",
        )
    if kind == "selection":
        require(
            nominal.value_in_si(part["value"], "Ω")
            or nominal.value_in_si(part["value"], "F"),
            "复位支路换料的阻容标称值无效",
        )


def verify(changes, notes, parts, devices):
    """Bind every reported physical pad and verify printed additions independently."""
    require(type(changes) is list, "物料复核清单无效")
    seen, removed, expected = set(), [], []
    for row in changes:
        kind, ref, ends = row["kind"], row["ref"], row["terminals"]
        fields = {"kind", "ref", "terminals"}
        if kind == "selection":
            fields.add("previous")
        require(
            set(row) == fields
            and kind in TITLES
            and type(ref) is str
            and re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]?", ref)
            and (kind, ref) not in seen
            and type(ends) is list,
            "物料修订位号、类型或字段无效",
        )
        seen.add((kind, ref))
        if kind == "removed":
            require(ref not in parts and not ends, "撤销位号仍在原生工程中")
            removed.append(ref)
            continue
        part = parts[ref]
        code, value, mpn = part["code"], part["value"], part["mpn"]
        branch = kind in ("pull", "capacitor", "selection")
        require(
            part["pins"]
            and all(part["pad_counts"][n] > 0 for n in part["pins"])
            and len(ends) == len(part["pins"]) + int(branch)
            and {e["pin"] for e in ends[int(branch) :]}
            == {f"{ref}.{n}" for n in part["pins"]}
            and fingerprint(ends)
            == fingerprint([_expected(parts, e["pin"]) for e in ends]),
            "物料修订的料号、物理脚、网络或焊盘数与原生板不符",
        )
        if branch:
            _branch(kind, ref, ends, part, devices)
            pin = ends[0]["pin"]
        if kind == "pull":
            expected.append(
                f"原模型为 {pin} 补入 {ref}（{code}，{value}）。"
                f"已回读主控脚及电阻两端，确认上拉至 {part['pins']['1']}。启动采样和下载操作需实测。"
            )
        elif kind == "capacitor":
            rails = jlc_ratings.sources(
                devices.values(), electrical.bus_supplies(devices)
            )
            target = "供电脚" if ends[0]["net"] in rails else "参考引脚"
            expected.append(
                f"{pin} 新增 {ref}（{code}）。已沿制造层追踪至{target}和地，电压、有效容量和实物表现需实测。"
            )
        elif kind == "supplement":
            connected = set(part["pins"].values()) - {None, ""}
            peers = {
                net
                for other, p in parts.items()
                if other != ref
                for net in p["pins"].values()
            }
            require(connected and connected <= peers, "接线时补件存在未连接的独立支路")
        elif kind == "material":
            expected.append(
                f"物料复核后，{ref} 使用 {mpn}（{code}）。已回读 {len(ends)} 个脚号及对应实体焊盘。"
            )
        elif kind == "selection":
            require(
                re.fullmatch(r"C[1-9][0-9]+", row["previous"])
                and row["previous"] != code,
                "换料前的立创料号无效",
            )
            expected.append(
                f"{ref} 由 {row['previous']} 改选 {code} （{mpn}，{value}）。"
                f"原理图和 PCB 的型号、标称值、{pin} 及器件两端焊盘均已回读。复位时序须实测。"
            )
    if removed:
        expected.append("已核实撤销的冲突物料未再使用原位号。" + "、".join(removed))
    printed = []
    for line in notes[notes.index(pcb_repairs.TITLE) + 1 :]:
        if line.startswith(
            ("原模型为 ", "物料复核后，", "已核实撤销的冲突物料")
        ) or re.match(r"^\S+\.\S+ 新增 ", line):
            printed.append(line)
        elif re.match(r"^\S+ 由 \S+ 改选 ", line):
            # Older exports described both RC elements as resistors.
            body, _, source = line.partition("参考资料 ")
            require(source.strip(), "换料说明缺少复核依据")
            printed.append(body.replace(" 及电阻两端", " 及器件两端"))
    require(
        sorted(printed) == sorted(expected),
        "制造说明中的补件、撤销或换料与实接记录不符",
    )


def reopened(changes, obs):
    """Re-read every physical terminal on the receiving host, including shared pads."""
    result = []
    placed = {p["ref"] for p in obs["placed"]}
    for row in changes:
        ref = row["ref"]
        require(
            (ref in placed) == (row["kind"] != "removed"),
            "复验时物料修订的位号状态不符",
        )
        result.append(
            {
                "ref": ref,
                "kind": row["kind"],
                "terminals": pcb_repairs.reopened(row["terminals"], obs),
            }
        )
    return result


def summary(changes, parts):
    result = []
    for row in changes:
        ref, kind = row["ref"], row["kind"]
        info = {"ref": ref, "kind": kind}
        if kind != "removed":
            part = parts[ref]
            info.update(part=part["code"], value=part["value"], model=part["mpn"])
        result.append({**row, **info})
    return result


def render(changes, parts, refs, nets, chip):
    if not changes:
        return ""
    rows = []
    for row in summary(changes, parts):
        kind, ref = row["kind"], row["ref"]
        if kind == "removed":
            body = (
                f"<p>{escape(ref)} 已从物料清单撤销，原理图和板上均未使用此位号。</p>"
            )
        else:
            before = escape(row["previous"]) + " → " if "previous" in row else ""
            value = row["value"] or row["model"]
            body = (
                f"<p>{chip(refs[ref], ref)}　{before}{escape(row['part'])}　{escape(value)}</p>"
                '<div class="links">'
            )
            for end in row["terminals"]:
                label = end["pin"]
                pin = chip(refs[label.split(".")[0]], label)
                net = end["net"]
                link = chip(nets[net], net) if net is not None else "无外接网络"
                body += f"<span>{pin} → {link}</span>"
            body += "</div>"
        rows.append(f'<h3 class="details">{TITLES[kind]}</h3>{body}')
    return (
        '<section id="part-review"><h2>原模型复核中的物料变动</h2>'
        "<p>点击位号或网络检查焊盘和走线。补件和换料可能没有改动原有引脚的网名。</p>"
        + "".join(rows)
        + "</section>"
    )
