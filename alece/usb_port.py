"""Recover a declared native USB path only when both physical endpoints are known."""

import re
from collections import Counter

from . import electrical, regulators, som_catalog, trusted_parts, unused_pins
from .circuit import require

# In this observed land pattern, rotation towards a left-facing connector
# puts ground by the receptacle when channel 1 follows the upper data land.
# The diagram proves channel equivalence, not the PCB's routing or impedance.
SYMMETRIC_PROTECTION = {
    ("USBLC6-2SC6", "C7519", "SOT-23-6L"): (
        "ST(意法半导体)",
        "3c60dc918974420eb4105dc403eb98d3",
        "ST USBLC6-2 Doc ID 11265 Rev 5 p.1 Fig.1",
    )
}


def left_pair(profile, port, datums):
    key = tuple(port[k] for k in ("mpn", "code", "package", "footprint"))
    pads = profile.usb_xy
    return bool(
        datums.get(key, ("",))[0] == "bottom"
        and pads
        and pads[0][0] == pads[1][0] < 0
        and pads[0][1] > pads[1][1]
    )


def channel_swap(parts, signals, mechanical, datums, description, hardware):
    """Return the exact four terminal changes for an isolated, interchangeable pair."""
    link = path(parts)
    if (
        not link
        or constrained(description, hardware)
        or re.search(
            r"保护|静电|通道|引脚|管脚|焊盘|触点|极性|ESD|TVS|USBLC|D\s*[+-]|"
            r"\b(?:pin|pad|channel|polarity|contact|protection|swap)s?\b|"
            r"(?<![A-Z0-9])(?:D|TVS|ESD)\d+",
            description,
            re.IGNORECASE,
        )
    ):
        return None
    chip, port, links = link
    module = som_catalog.CATALOG[chip["mpn"]]
    arrays = [p for p in parts if (p["mpn"], p["code"], p["package"]) in electrical.ESD]
    if (
        len(arrays) != 1
        or port["ref"] not in mechanical
        or not left_pair(module, port, datums)
        or not unused_pins.sidebands(parts, description)
        or any(
            electrical.serial_bridge(p)
            or (
                electrical.PORT.fullmatch(p["ref"])
                and p is not port
                and p["mpn"] not in electrical.TRS
            )
            for p in parts
        )
    ):
        return None
    array = arrays[0]
    key = array["mpn"], array["code"], array["package"]
    verified = SYMMETRIC_PROTECTION.get(key)
    pins = array["pins"]
    devices = {d["ref"]: d for d in parts}
    if (
        not verified
        or (array.get("maker"), array.get("footprint")) != verified[:2]
        or array["labels"] != {str(i): str(i) for i in range(1, 7)}
        or pins.keys() != array["labels"].keys()
        or pins["2"] != "GND"
        or electrical.bus_supplies(devices).get(pins["5"]) != port["ref"]
        or any(k.startswith(array["ref"] + ".") for k in signals)
    ):
        return None
    counts = Counter(net for p in parts for net in p["pins"].values())
    for pad, (outer, inner, series) in zip(module.usb_pads, links, strict=True):
        if (
            not series
            or series.get("footprint") != "50b4943912284dab97752312e589e9e2"
            or signals.get(f"{chip['ref']}.{pad}", {}).get("net") != inner
            or counts[outer] != 5
            or counts[inner] != 2
        ):
            return None
    minus, plus = [row[0] for row in links]
    first, second = electrical.ESD[key]
    if {pins[n] for n in first} != {plus} or {pins[n] for n in second} != {minus}:
        return None
    return {
        "ref": array["ref"],
        "source": verified[2],
        "changes": {
            array["ref"] + "." + n: [pins[n], net]
            for channel, net in ((first, minus), (second, plus))
            for n in channel
        },
        "note": (
            f"{array['ref']} 按原厂图交换两路等价保护通道，{'/'.join(first)} 脚接 {minus}，"
            f"{'/'.join(second)} 脚接 {plus}。接地脚朝接口，供电脚朝串阻。"
            "接口与主控的 D−、D+ 极性不变，仍需核对回流和防护效果。"
        ),
    }


# An exclusive set of two uses is different from an exclusive power port.
# Require both verbs to refer to the same port in one complete clause.
_SHARED = re.compile(
    r"((?:USB(?:[ -]?C)?|Type[ -]?C|C口)\s*(?:接?口)?\s*)"
    r"(?:仅|只)(?:用于|用作|用来|作为|作|提供|输入)?\s*"
    r"((?:5\s*V\s*)?(?:供电|受电)\s*[与及和、]\s*(?:原生\s*USB\s*)?(?:下载|烧录))"
    r"(?=\s*(?:[。；，,;！!]|$))",
    re.IGNORECASE,
)


def _shared_use(text):
    return _SHARED.sub(r"\1\2", text)


# This grammar applies to a single assertion by the designer. It cannot
# authorize merging ports or changing a power-only connector.
_CONSOLE_USE = re.compile(
    r"(?:^|[。；，,;\n])\s*(?:同一(?:个)?|一个)?\s*(?:原生\s*)?"
    r"(?:USB(?:\s*Type[ -]?C|[ -]?C)?|Type[ -]?C|C口)\s*(?:接?口)?\s*"
    r"(?:复用|共用|兼作|同时用于|同时承担|用于|支持|承担|兼顾|集成)?\s*"
    r"(?P<uses>[^。；，,;\n]{1,70})(?=[。；，,;\n]|$)",
    re.IGNORECASE,
)


def shared_console(description, hardware, reason, access):
    """Only one complete power/flash/console claim on one native receptacle."""
    topology = hardware.get("topology", "")
    power = hardware.get("power", "")
    if (
        constrained(description, {"power": power})
        or any(data_constraint(t) for t in (topology, power, reason, access))
        or re.search(r"串行|串口|serial|控制台|console", description, re.IGNORECASE)
    ):
        return False
    claims = []
    for claim in _CONSOLE_USE.finditer(topology):
        uses = re.split(r"\s*[、及与和+]\s*", claim["uses"].strip())
        if len(uses) == 3 and all(
            any(re.fullmatch(pattern, use, re.IGNORECASE) for use in uses)
            for pattern in (
                r"(?:5\s*V\s*)?(?:供电|受电)",
                r"(?:原生\s*USB\s*)?(?:下载|烧录)",
                r"(?:USB\s*)?(?:虚拟)?(?:串口|Serial\s*[/／]\s*JTAG|串口\s*[/／]\s*JTAG)\s*(?:通信|通讯|调试|日志|控制台|console)?",
            )
        ):
            claims.append(claim)
    if len(claims) != 1:
        return False
    match = claims[0]
    remaining = topology[: match.start("uses")] + topology[match.end("uses") :]
    if constrained(description, {**hardware, "topology": remaining}) or re.search(
        r"串行|串口|serial|控制台|console", remaining + " " + power, re.IGNORECASE
    ):
        return False
    return not re.search(
        r"引出|调试口|串口桥|串口下载|转串口|排针|转接|转换器|桥接|外接串|隔离|另设|切换|"
        r"另一个|第二|备用接口|(?:独立|单独|专用)\s*(?:USB|Type[ -]?C|接口|下载|供电|调试)|"
        r"USB\s*转|UART|HID|OTG|RS[ -]?(?:232|485)|(?:TX|RX)D?\d*(?![A-Z])|"
        r"bridge|header|separate|external|second|isolat|only for power",
        f"{description} {topology} {power} {reason} {access}",
        re.IGNORECASE,
    )


def review_context(record):
    """Disambiguate a complete negative clause, only for an existing wired port.

    This is never a basis for adding a port or assuming VBUS voltage. Both
    the explicit supply rating and the observed source path are still required.
    """
    hw = record["hardware"]
    if not (record.get("review_inputs") or [{}])[-1].get("branch_isolation"):
        return hw
    power = hw.get("power", "")
    if not re.fullmatch(
        r"\s*(?:外部|外接|USB(?:[ -]?C)?|Type[ -]?C)\s*5(?:\.0+)?\s*[V伏]"
        r"\s*(?:经|通过|转)\s*3\.3\s*[V伏]\s*(?:稳压|降压)(?:持续)?供电\s*"
        r"[，,；;]\s*(?:无|不含|没有|不带)电池(?:充电(?:功能|电路)?)?[。.]?\s*",
        power,
        re.IGNORECASE,
    ):
        return hw
    return {**hw, "power": re.split(r"[，,；;]", power)[0]}


def constrained(description, hardware):
    """Never merge explicit interfaces or repurpose a supply-only or alternate port."""
    description = _shared_use(description)
    explicit = re.search(
        r"只供|仅供|单独|独立|仅用|只用|不接|禁止|不要.{0,5}(?:USB|数据|下载)|隔离|切换|排针|另设|"
        r"供电口|充电口|充电专用|专用|数据口|调试口|指定|串阻|直连|[0-9]\s*(?:Ω|欧|ohm)|"
        r"(?<![A-Z0-9])(?:J|P|CN|CON|X|USB|U|R)\d+|"
        r"(?:power|charge|charging)[ -]*only|dedicated|separate|isolat|header|no (?:USB|data)",
        description,
        re.IGNORECASE,
    )
    scope = " ".join(
        [
            description,
            _shared_use(hardware.get("power", "")),
            _shared_use(hardware.get("topology", "")),
        ]
    )
    return bool(
        explicit
        or data_constraint(description)
        or re.search(
            r"仅(?:用于?)?供电|只(?:用于?)?供电|串口|UART|(?:USB(?:[ -]?C)?|Type[ -]?C)\s*转|转换器|集线器|主机|OTG|HUB|host|"
            r"充电|电池|电芯|双口|双接口|(?:[二两双多2-9]|two|both|dual|multiple)\s*(?:个|路|组|套|只|枚|separate|independent)?\s*(?:USB|Type[ -]?C|C口)|power[ -]*only|"
            r"USB[ -]*[34]|SuperSpeed|SBU|雷电|alt(?:ernate)?[ -]*mode|Thunderbolt|DisplayPort|"
            r"防水|视频|HDMI|音频转接|PD\b",
            scope,
            re.IGNORECASE,
        )
    )


def verified_series(part, catalog):
    """The matched USB resistors are tracked in the observed signal-part locks."""
    row = catalog[part["code"]]
    return (
        part["mpn"] in trusted_parts.LOCKS
        and trusted_parts.matches(part["mpn"], row)
        and electrical.observed_part(part, row)
        and part["footprint"] == "50b4943912284dab97752312e589e9e2"
    )


def through_protector(parts, port, links, catalog):
    """Return the one observed two-channel feed-through on the connector side."""
    arrays = [p for p in parts if (p["mpn"], p["code"], p["package"]) in electrical.ESD]
    if len(arrays) != 1:
        return None
    array = arrays[0]
    key = array["mpn"], array["code"], array["package"]
    verified = SYMMETRIC_PROTECTION.get(key)
    pins = array["pins"]
    channels = electrical.ESD[key]
    if (
        not verified
        or (array.get("maker"), array.get("footprint")) != verified[:2]
        or array["code"] not in catalog
        or not electrical.observed_part(array, catalog[array["code"]])
        or array["labels"] != {str(i): str(i) for i in range(1, 7)}
        or pins["2"] != "GND"
        or pins["5"] != port["pins"]["A4B9"]
        or any(pins[a] != pins[b] for a, b in channels)
        or {pins[a] for a, _ in channels} != {outer for outer, _, _ in links}
    ):
        return None
    return array


def data_constraint(description):
    """Separate an exclusive *power source* from an explicitly power-only port."""
    description = _shared_use(description)
    port = r"(?:USB(?:[ -]?C)?|Type[ -]?C|C口)"
    if re.search(
        rf"(?:{port}|接口)[^。；，,;\n]{{0,8}}?(?:仅|只|专门)\s*(?:作为|作|用作|用来|用于|提供|输入|接)?\s*(?:5\s*V\s*)?(?:供电|受电|充电)|"
        rf"(?:禁止|不允许|不要|不用|不接|禁用|切断|不能|不走|无|不传输?|不需要)\s*(?:连接|接|走|传输?|使用|保留)?\s*"
        rf"(?:{port}\s*)?数据(?!丢失|损坏|泄露|泄漏|错误)|"
        r"(?:power|charge|charging)[ -]*only\b|\bno (?:USB )?data\b(?! loss)",
        description,
        re.IGNORECASE,
    ):
        return True
    # Keep an ambiguous request conservative unless the user also explicitly
    # asked to use the same port for communication. Never infer a new data pair.
    source = re.search(
        rf"(?:仅|只)用\s*{port}\s*(?:供电|充电)", description, re.IGNORECASE
    )
    data = re.search(
        rf"{port}\s*(?:下载|烧录|通信|通讯|传输|串口)|"
        r"(?:支持|保留|需要|还要|能用|可以)\s*(?:USB\s*)?(?:数据通信|数据传输|传数据)",
        description,
        re.IGNORECASE,
    )
    return bool(source and not data)


def existing_download(record, result, chip, port):
    """An already wired data interface may be protected without creating a new port."""
    text = record["description"]
    hardware = record["hardware"]
    if (
        constrained(text, {"power": hardware.get("power", "")})
        or data_constraint(text)
        or re.search(
            r"旁路|保护|直通|连线|接线|线序|引脚|外接|ESD|D\s*[+−-]|串联|TVS",
            text,
            re.IGNORECASE,
        )
    ):
        return False
    module = som_catalog.CATALOG[chip["mpn"]]
    topology = hardware.get("topology", "")
    if (
        not data_constraint(topology)
        or not re.search(r"下载|烧录|download", topology, re.IGNORECASE)
        or re.search(
            r"USB转|转换器|集线器|主机|OTG|HUB|host|双口|双接口|排针|充电|电池|隔离|独立|专用|PD\b",
            topology,
            re.IGNORECASE,
        )
        or not re.search(
            "USB", result["mechanical"].get(port["ref"], ""), re.IGNORECASE
        )
    ):
        return False
    return all(
        re.search(r"USB", role, re.IGNORECASE)
        and re.search(r"下载|烧录|download", role, re.IGNORECASE)
        for pad in module.usb_pads
        for role in [result["signals"].get(f"{chip['ref']}.{pad}", {}).get("role", "")]
    )


def native_series_context(description, hardware, *, explicit_absence=True):
    """A serial/JTAG function on native USB is distinct from a separate UART."""
    topology = hardware.get("topology", "")
    if (
        data_constraint(description)
        or data_constraint(topology)
        or constrained(description, {"power": hardware.get("power", "")})
    ):
        return False
    # Only strip a specific negative clause, never ignore a positive requirement.
    if explicit_absence:
        # Only the design's own, complete exclusion clause. Leave user text,
        # actual power sources, qualifications and other interfaces untouched.
        topology = re.sub(
            r"(?:^|(?<=[。；，,;\n]))\s*(?:不(?:增加|设置|加装|带|含|需要|使用|支持)|无|没有)"
            r"\s*(?:电池(?:\s*[或和及与、]\s*充电(?:电路|功能|模块)?)?|充电(?:电路|功能|模块))"
            r"\s*(?=$|[。；，,;\n])",
            "",
            topology,
        )
    topology = re.sub(
        r"不(?:接|带|含|需要|使用|支持)(?:音频[与和、及])?电池充电(?=$|[。；，,;])",
        "",
        topology,
    )
    topology = re.sub(
        r"(?:USB\s*)?(?:串口|Serial)\s*[/／]\s*JTAG(?=\s*(?:用于|下载|烧录|调试|[。；，,;]|$))",
        "",
        topology,
        flags=re.IGNORECASE,
    )
    return not constrained(description, {**hardware, "topology": topology})


def declared_native_port(raw, port, items, *, data_pair=False):
    """Require a single unambiguous native download role on the actual receptacle."""
    roles = [r["reason"] for r in items if port["ref"] in r["refs"]]
    access = [r.get("access", "") for r in raw["mechanical"] if r["ref"] == port["ref"]]
    return bool(
        len(roles) == len(access) == 1
        and re.search(
            r"(?:原生|native)\s*USB.{0,8}(?:下载|烧录|调试|download|flash|debug)"
            + (r"|(?:原生|native)\s*USB\s*(?:数据|data\b)" if data_pair else ""),
            roles[0],
            re.IGNORECASE,
        )
        and re.search(r"USB|Type[ -]?C", access[0], re.IGNORECASE)
        and not re.search(
            r"不接|禁止|不用|无数据|不支持|不走|仅供|只供|取代|独立|排针|备用|可选|"
            r"\b(?:no|not|disable|optional|external|separate)\b",
            " ".join(map(_shared_use, roles + access)),
            re.IGNORECASE,
        )
        and not any(data_constraint(text) for text in roles + access)
    )


def isolated_data_ends(chip, port, module, counts):
    """Identify both unconnected native pads and both real plug polarities.

    Only an original-model review of an explicitly declared native port can
    enter this path. These observations alone do not establish connectivity.
    """
    links = []
    for pad, polarity, name in zip(
        module.usb_pads, ("D-", "D+"), (r"USB_?D[MN]", r"USB_?DP"), strict=True
    ):
        inner = chip["pins"][str(pad)]
        contacts = [
            port["pins"][n]
            for n, label in port["labels"].items()
            if re.fullmatch(electrical.PAIR[polarity], label.upper().replace("_", ""))
        ]
        if (
            not inner
            or counts[inner] != 1
            or not re.fullmatch(name, inner, re.IGNORECASE)
            or len(contacts) != 2
            or not contacts[0]
            or contacts[0] != contacts[1]
        ):
            return None
        links.append((contacts[0], inner, None))
    return links if len({v for a, b, _ in links for v in (a, b)}) == 4 else None


def series_stubs(
    raw, parts, chip, port, catalog, description, items, *, undeclared=False
):
    """Move only the two dedicated USB pins onto their own proven series stubs."""
    unchanged = raw, {}
    module = som_catalog.CATALOG[chip["mpn"]]
    counts = Counter(net for p in parts for net in p["pins"].values())
    link = electrical.data_links(parts, chip, port)
    isolated = not link and undeclared
    if isolated:
        link = isolated_data_ends(chip, port, module, counts)
    if (
        not link
        or not module.usb_series_ohm
        or any(series for _, _, series in link)
        or not module.observed_footprint
        or chip.get("footprint") != module.observed_footprint
        or (not isolated and not unused_pins.sidebands(parts, description))
        or re.search(
            r"串联|短接|D\s*[+−-]|旁路|走线|网络|引脚|接线|原样|series|bypass|pins?",
            description,
            re.IGNORECASE,
        )
    ):
        return unchanged
    arrays = [p for p in parts if (p["mpn"], p["code"], p["package"]) in electrical.ESD]
    if arrays and not through_protector(parts, port, link, catalog):
        return unchanged
    signals = [s.get("pin") for s in raw["signals"] if isinstance(s, dict)]
    changes = {}
    target = dict(chip["pins"])
    for pad, (outer, original, _), symbol in zip(
        module.usb_pads, link, ("-", "+"), strict=True
    ):
        pin = f"{chip['ref']}.{pad}"
        resistors = [
            r
            for r in parts
            if re.fullmatch(r"R\d+", r["ref"]) and outer in r["pins"].values()
        ]
        if (
            (signals.count(pin) != 1 and not (undeclared and pin not in signals))
            or len(resistors) != 1
            or counts[outer] != (3 if isolated else 4) + 2 * len(arrays)
            or (isolated and signals.count(pin) != 1)
            or outer in regulators.OUTPUT_3V3
        ):
            return unchanged
        r = resistors[0]
        roles = [i for i in items if r["ref"] in i["refs"]]
        if (
            len(roles) != 1
            or roles[0]["mpn"] != r["mpn"]
            or roles[0]["refs"] != [r["ref"]]
            or not verified_series(r, catalog)
        ):
            return unchanged
        reason = roles[0]["reason"].upper().replace("−", "-")
        signal = next(
            (s for s in raw["signals"] if isinstance(s, dict) and s.get("pin") == pin),
            {},
        )
        opposite = r"D\s*(?:\+|P\b)" if symbol == "-" else r"D\s*(?:-|M\b|N\b)"
        role = signal.get("role", "").replace("−", "-")
        if re.search(opposite, role, re.IGNORECASE):
            return unchanged
        if isolated and (
            not re.search(
                r"D\s*(?:-|M\b|N\b)" if symbol == "-" else r"D\s*(?:\+|P\b)",
                role,
                re.IGNORECASE,
            )
            or re.search(
                r"不用|保留原|悬空不接|仅供|备用|复用|串口桥|不接|禁止|disabled|spare|shared",
                role,
                re.IGNORECASE,
            )
        ):
            return unchanged
        if (
            "USB" not in reason
            or not re.search(r"串阻|串联|series", reason, re.IGNORECASE)
            or re.findall(r"D\s*([+-])", reason) != [symbol]
            or re.search(
                r"不接|非串|不要|旁路|短接|并联|备用|取消|DNP|OPTIONAL|BYPASS", reason
            )
        ):
            return unchanged
        branches = set(r["pins"].values()) - {outer}
        if len(branches) != 1:
            return unchanged
        inner = branches.pop()
        wrong = (
            r"(?:^|_)D(?:P|\+)(?:_|$)" if symbol == "-" else r"(?:^|_)D(?:M|N|-)(?:_|$)"
        )
        if (
            not inner
            or inner.upper()
            in {
                "GND",
                "VCC",
                "VDD",
                "VBAT",
                "VSS",
                *regulators.INPUT_5V,
                *regulators.OUTPUT_3V3,
            }
            or counts[inner] != 1
            or not re.fullmatch(r"[A-Za-z][A-Za-z_0-9]{0,9}", inner)
            or any(re.search(wrong, name, re.IGNORECASE) for name in (outer, inner))
        ):
            return unchanged
        target[str(pad)] = inner
        changes[pin] = [original, inner]
    updated = {**chip, "pins": target}
    trial = [updated if p is chip else p for p in parts]
    complete = electrical.data_links(trial, updated, port)
    if (
        not complete
        or not all(series for _, _, series in complete)
        or not unused_pins.sidebands(trial, description)
        or (arrays and not through_protector(trial, port, complete, catalog))
    ):
        return unchanged
    fixed = [
        {
            **entry,
            "nets": [
                n + "=" + (target[n] or "NC")
                for n in (p.split("=", 1)[0] for p in entry["nets"])
            ],
        }
        if entry["ref"] == chip["ref"]
        else entry
        for entry in raw["connections"]
    ]
    return {**raw, "connections": fixed}, changes


def connect_dangling_pair(
    raw,
    instances,
    rows,
    description,
    hardware,
    items,
    *,
    review=False,
    data_pair=False,
    explicit_absence=True,
):
    """Repair two dedicated series endpoints or four open connector contacts."""
    unchanged = raw, {}
    restricted = constrained(description, hardware)
    native = review and native_series_context(
        description, hardware, explicit_absence=explicit_absence
    )
    if (restricted and not native) or data_constraint(description):
        return unchanged
    by_code = electrical.repair_catalog(rows)
    parts = electrical.pending_inventory(raw, instances, by_code)
    chips = [p for p in parts if p["mpn"] in som_catalog.CATALOG]
    ports = [p for p in parts if unused_pins.type_c(p)]
    if len(chips) != 1 or len(ports) != 1:
        return unchanged
    chip, port = chips[0], ports[0]
    module = som_catalog.CATALOG[chip["mpn"]]
    if (
        chip["mpn"] != hardware["mpn"]
        or not som_catalog.matches(chip["mpn"], by_code[chip["code"]])
        or not module.observed_footprint
        or chip.get("footprint") != module.observed_footprint
        or len(module.usb_pads) != 2
        or not electrical.observed_part(port, by_code[port["code"]])
        or not electrical.PORT.fullmatch(port["ref"])
        or not any(
            type(m) is dict and m.get("ref") == port["ref"] for m in raw["mechanical"]
        )
        or any(
            electrical.serial_bridge(p)
            or (
                electrical.PORT.fullmatch(p["ref"])
                and p is not port
                and p["mpn"] not in electrical.TRS
            )
            for p in parts
        )
    ):
        return unchanged
    for n in ("A5", "B5"):
        cc = port["pins"][n]
        loads = [p for p in parts if p is not port and cc in p["pins"].values()]
        if (
            not cc
            or port["pins"]["A5"] == port["pins"]["B5"]
            or len(loads) != 1
            or set(loads[0]["pins"].values()) != {cc, "GND"}
            or not electrical.verified_resistor(
                loads[0], by_code[loads[0]["code"]], "5.1kΩ"
            )
        ):
            return unchanged
    declared = native and declared_native_port(raw, port, items)
    if review and data_pair and native and not restricted and not declared:
        # A declared data interface can omit both dedicated signals. Only
        # consider the already connected pair when both physical polarities,
        # both Type-C plug orientations and both indicated series stubs agree.
        links = electrical.data_links(parts, chip, port)
        declared = bool(
            links
            and len(links) == 2
            and all(
                outer and outer == inner and not resistor
                for outer, inner, resistor in links
            )
            and declared_native_port(raw, port, items, data_pair=True)
        )
    if restricted and not declared:
        return unchanged
    fixed, changes = series_stubs(
        raw, parts, chip, port, by_code, description, items, undeclared=declared
    )
    if changes:
        return fixed, changes
    if restricted:
        return unchanged
    if any((p["mpn"], p["code"], p["package"]) in electrical.ESD for p in parts) or any(
        re.search(
            r"USB.*(?:排针|下载口|串联|串阻|保护|调试口|ESD)|(?:ESD|串阻).*USB",
            i["reason"],
            re.IGNORECASE,
        )
        for i in items
        if port["ref"] not in i["refs"]
    ):
        return unchanged
    counts = Counter(v for p in parts for v in p["pins"].values())
    changes = {}
    signals = {
        s["pin"]
        for s in raw["signals"]
        if isinstance(s, dict) and isinstance(s.get("pin"), str)
    }
    for pad, label, pattern in zip(
        module.usb_pads, ("DN", "DP"), (r"USB_?D[-MN]", r"USB_?D[+P]"), strict=True
    ):
        net = chip["pins"][str(pad)]
        if (
            not net
            or not re.fullmatch(pattern, net, re.IGNORECASE)
            or counts[net] != 1
            or f"{chip['ref']}.{pad}" not in signals
        ):
            return unchanged
        for n, name in port["labels"].items():
            if name in {label + "1", label + "2"}:
                if port["pins"][n] is not None:
                    return unchanged
                port["pins"][n] = net
                changes[f"{port['ref']}.{n}"] = ["NC", net]
    if len(changes) != 4 or not unused_pins.sidebands(parts, description):
        return unchanged
    fixed = [
        {
            **entry,
            "nets": [
                n + "=" + (port["pins"][n] or "NC")
                for n in (pair.split("=", 1)[0] for pair in entry["nets"])
            ],
        }
        if entry["ref"] == port["ref"]
        else entry
        for entry in raw["connections"]
    ]
    return {**raw, "connections": fixed}, changes


def path(parts):
    chips = [p for p in parts if p["mpn"] in som_catalog.CATALOG]
    ports = [p for p in parts if unused_pins.type_c(p)]
    if len(ports) == len(chips) == 1:
        links = electrical.data_links(parts, chips[0], ports[0])
        if links:
            return chips[0], ports[0], links
    return None


def verify_shared(result, rows, description, issue):
    """Re-prove both roles on the single retained physical entry after BOM review."""
    items = electrical.inventory(result, rows)
    link = path(items)
    catalog = electrical.repair_catalog(rows)
    require(
        link
        and catalog
        and not constrained(description, {})
        and not data_constraint(description),
        "合并入口后未证实保留原生下载，或与用户要求冲突",
    )
    chip, port, links = link
    profile = som_catalog.CATALOG[chip["mpn"]]
    require(
        port["ref"] == issue["port"]
        and issue["kind"] == "shared_usb"
        and len(issue["refs"]) == 1
        and port["ref"] in result["mechanical"]
        and not set(issue["refs"]).intersection(result["mechanical"])
        and electrical.observed_part(port, catalog[port["code"]])
        and electrical.observed_module(chip, catalog[chip["code"]])
        and list(profile.usb_pads) == issue["native_pads"]
        and unused_pins.sidebands(items, description)
        and electrical.bus_supplies(result["devices"]).get(port["pins"]["A4B9"])
        == port["ref"]
        and not any(
            p["ref"] in issue["refs"]
            or electrical.serial_bridge(p)
            or (electrical.PORT.fullmatch(p["ref"]) and p is not port)
            for p in items
        ),
        "合并入口后实查受电口、下载脚、正反插配置或独立接口数量不符",
    )
    protector = through_protector(items, port, links, catalog)
    refs = [port["ref"], chip["ref"]]
    for pad, (outer, inner, series) in zip(profile.usb_pads, links, strict=True):
        pin = f"{chip['ref']}.{pad}"
        require(
            result["signals"].get(pin, {}).get("net") == inner
            and list(chip["pins"].values()).count(inner) == 1
            and list(port["pins"].values()).count(outer) == 2
            and not {outer, inner}.intersection(regulators.OUTPUT_3V3)
            and (not profile.usb_series_ohm or series)
            and (not series or verified_series(series, catalog))
            and all(
                p is chip
                or p is port
                or p is series
                or p is protector
                or not {inner, outer}.intersection(p["pins"].values())
                for p in items
            ),
            pin + " 未保留完整的原生 USB 数据路径、串联支路或信号声明",
        )
        if series:
            refs.append(series["ref"])
    if protector:
        refs.append(protector["ref"])
    rails = {port["pins"][n] for n in ("A5", "B5")}
    pulls = [
        p for p in items if p is not port and rails.intersection(p["pins"].values())
    ]
    require(
        len(pulls) == 2
        and all(
            electrical.verified_resistor(p, catalog[p["code"]], "5.1kΩ", existing=True)
            for p in pulls
        ),
        "接口两个配置脚的独立下拉与实查标称值、型号或封装不符",
    )
    refs.extend(p["ref"] for p in pulls)
    return refs


def reconcile(parts, issues, *, reviewed=None):
    """Resolve stale port notes only with an actual symmetric two-polarity route."""
    link = path(parts)
    if not link:
        return issues, []
    chip, port, links = link
    name = port["ref"]
    touches = []
    for (outer, inner, resistor), side, pad in zip(
        links, ("D-", "D+"), som_catalog.CATALOG[chip["mpn"]].usb_pads, strict=True
    ):
        through = (
            f" 经 {resistor['ref']} {resistor['nominal']} 至 {inner}"
            if resistor
            else ""
        )
        touches.append(f"{side} {outer}{through} 接 {chip['ref']}.{pad}")
    actual = (
        f"{name} 含 USB 数据接口，"
        + "，".join(touches)
        + "。下载、供电能力和插拔保护仍需实测。"
    )
    pads = {
        f"{chip['ref']}.{pad}": inner
        for pad, (_, inner, _) in zip(
            som_catalog.CATALOG[chip["mpn"]].usb_pads, links, strict=True
        )
    }
    moved = reviewed and pads.items() <= reviewed.items()
    conflicts, corrected = [], []
    for issue in issues:
        open_stub = all(
            series
            and re.search(
                rf"(?<![A-Z0-9_]){re.escape(inner)}(?![A-Z0-9_])", issue, re.IGNORECASE
            )
            for _, inner, series in links
        ) and (
            re.search(r"未接主控|未连主控|悬空|开路|断路|主控端未接串阻后网络", issue)
            or (
                moved
                and all(
                    re.search(rf"(?<![A-Z0-9]){re.escape(pin)}(?!\d)", issue)
                    for pin in pads
                )
                and re.search(r"网络名不一致|网名不匹配|网络名不匹配", issue)
                and not re.search(
                    r"实测|阻抗|走线|布局|熔丝|温升|压降|时序|极限|公差", issue
                )
            )
        )
        if (
            open_stub
            or data_constraint(issue)
            or re.search(
                r"(?:没有|缺少|未提供|未包含|缺乏|未列).{0,6}USB\s*(?:连接器|接口|插座)",
                issue,
                re.IGNORECASE,
            )
            or (
                re.search(
                    rf"(?<![A-Z0-9_]){re.escape(name)}(?![A-Z0-9_])",
                    issue,
                    re.IGNORECASE,
                )
                and re.search(
                    r"(?:USB\s*)?数据(?:脚|线|对|引脚).{0,5}(?:未连|未接|悬空|标NC)|仅(?:用于?)?\s*(?:5\s*V\s*)?供电",
                    issue,
                    re.IGNORECASE,
                )
            )
        ):
            corrected.append(actual)
            conflicts.append({"original": issue, "actual": [actual]})
        else:
            corrected.append(issue)
    return corrected, conflicts
