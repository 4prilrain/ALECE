"""Place verified components by their electrical and physical interfaces.

All units are mm. Local sites are implementation choices, not manufacturer limits.
References and net names come exclusively from the validated design.
"""

import re
from math import ceil, dist

from . import electrical, layout_rules, pcb_request, regulators, som_catalog, usb_port
from .circuit import require


def identity(part):
    return tuple(part[k] for k in ("mpn", "code", "package", "footprint"))


def return_border(size):
    width, height = size
    require(width > 2 and height > 2, "板框空间不足")
    x, y = width - 0.6, height - 0.6
    return [[0.6, 0.6], [0.6, y], [x, y], [x, 0.6], [0.6, 0.6]]


def return_review(size, obs):
    """Verify the solid in the independent reader. A border alone proves nothing."""
    copper = obs["copper"]
    require(
        set(obs["enabled"]) == {1, 2}
        and len(copper["borders"]) == len(copper["fills"]) == 1,
        "重开后需有唯一底层地铜",
    )
    border, fill = copper["borders"][0], copper["fills"][0]
    polygon = border["complexPolygon"]["polygon"]
    require(
        border["layer"] == fill["layer"] == 2
        and border["net"] == "GND"
        and border["pourFillMethod"] == "solid"
        and border["preserveSilos"] is False
        and border["primitiveId"] == fill["pourPrimitiveId"]
        and polygon[2] == "L"
        and [round(v * 0.0254, 3) for v in polygon[:2] + polygon[3:]]
        == [v for point in return_border(size) for v in point],
        "地铜铺设边界、层或网络不一致",
    )
    regions = [
        f["path"]["complexPolygon"] for f in fill["pourFills"] if f["fill"] is True
    ]
    require(
        regions and all(region and len(region[0]) >= 7 for region in regions),
        "重开后地铜实体缺失",
    )
    return {
        "layer": 2,
        "net": "GND",
        "regions": len(regions),
        "cutouts": sum(len(r) - 1 for r in regions),
        "continuous_return_verified": False,
    }


def pair_keepout(placed, nets, center_y):
    """Reserve the bottom reference under both real data paths, including lands.

    For a pair with two series bridges the top layer remains available
    between the resistor pads for a feed-through protector's supply.
    The margin is a routing target, not a controlled-impedance guarantee.
    """
    bounds = [
        layout_rules._bounds(pad)
        for row in placed
        for pad in row["geometry"]
        if pad["net"] in nets
    ]
    require(bounds, "差分线缺少焊盘依据")
    margin = 0.55
    start = min(x - a for x, _, a, _ in bounds) - margin
    end = max(x + a for x, _, a, _ in bounds) + margin
    depth = max(abs(y - center_y * 0.0254) + b for _, y, _, b in bounds) + margin
    return [2, (start + end) / 0.0508, center_y, (end - start) / 0.0508, depth / 0.0254]


def reference_guards(guard, protectors, nets):
    """Reserve a one-ended routing channel for the protector's ground via."""
    layer, center, y, half, height = guard
    spans = [(center - half, center + half)]
    stops = []
    for row in protectors:
        pads = row["geometry"]
        if not {p["net"] for p in pads} >= nets:
            continue
        grounds = [p for p in pads if p["net"] == "GND"]
        other = [p for p in pads if p["net"] not in nets | {"GND"}]
        require(len(grounds) == len(other) == 1, "保护器件供电和接地位置不明确")
        a, b = grounds[0], other[0]
        require(max(abs(p["y"] - y) for p in (a, b)) < height, "保护器件未对齐")
        # The buried ground pad must be able to escape before the pour exists.
        # A continuous no-track region would also trap its only ground via.
        middle = (a["x"] + b["x"]) / 2
        space = 0.65 / 0.0254
        left, right = middle - space, middle + space
        # Close the far end of the escape so another net cannot cross the
        # entire reference plane through the same opening. The via is a
        # through-hole. Only the reserved routing corridor has a closed end.
        stop = (height - space) / 2
        require(
            stop > 0 and center - half < left < right < center + half,
            "保护器件超出预留区",
        )
        stops.append([layer, middle, y - height + stop, space, stop])
        result = []
        for start, end in spans:
            if end <= left or start >= right:
                result.append((start, end))
            else:
                if start < left:
                    result.append((start, left))
                if right < end:
                    result.append((right, end))
        spans = result
    return [[layer, (x + u) / 2, y, (u - x) / 2, height] for x, u in spans] + stops


def far_side_nets(parts, layout, *, excluded=(), alternate=False):
    """Prioritize long direct digital links crossing the controller body.

    Use the actual land span, not the package origin or a signal name.
    A fine-pitch load on the opposite side must escape before local signals
    take the remaining channels. Never assign a class to supplies or USB.
    """
    modules = [p for p in parts if p["mpn"] in som_catalog.CATALOG]
    if len(modules) != 1:
        return []
    module = modules[0]
    rule = som_catalog.CATALOG[module["mpn"]]
    if module["code"] != rule.code or module["labels"] != rule.pins:
        return []
    return crossing_signals(
        layout, module["ref"], rule.digital, excluded=excluded, alternate=alternate
    )


def crossing_signals(layout, ref, digital, *, excluded=(), alternate=False):
    """Keep a long bundle to the same fine-pitch load in a single routing order.

    The primary route requires a far-edge escape. After a confirmed clean
    cancellation, adjacent escapes can also qualify as a group if at least
    two direct signals cross a full body span toward one fine-pitch load.
    """
    rows = {p["ref"]: p for p in layout["placed"]}
    if ref not in rows or not rows[ref]["geometry"]:
        return []
    pads = rows[ref]["geometry"]
    bounds = [(min(p[k] for p in pads), max(p[k] for p in pads)) for k in ("x", "y")]
    by_net = {}
    for r, row in rows.items():
        for pad in row["geometry"]:
            if net := pad.get("net"):
                by_net.setdefault(net, []).append((r, pad))
    crossings = set()
    spans = {}
    adjacent = {}
    for p in pads:
        net = p.get("net")
        if (
            p["number"] not in digital
            or p["layer"] != 1
            or not net
            or net == "GND"
            or net in excluded
            or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,9}", net)
            or len(by_net[net]) != 2
        ):
            continue
        peers = [(r, q) for r, q in by_net[net] if r != ref and q["layer"] == 1]
        if len(peers) != 1:
            continue
        target, q = peers[0]
        if (
            q["shape"][0] not in ("RECT", "OVAL")
            or min(layout_rules._bounds(q)[2:]) * 2 > 0.35
        ):
            continue
        length = dist((p["x"], p["y"]), (q["x"], q["y"]))
        for i, axis in enumerate(("x", "y")):
            low, high = bounds[i]
            extent = high - low
            if extent <= 0 or low <= q[axis] <= high:
                continue
            positive = q[axis] > high
            group = (target, axis, positive)
            inset = p[axis] - low if positive else high - p[axis]
            if inset <= 0.10 * extent:
                crossings.add(group)
                spans[net] = length
            elif inset <= extent / 2 and abs(q[axis] - p[axis]) >= extent:
                bottom, top = bounds[1 - i]
                along = p[("y", "x")[i]]
                if top > bottom and min(along - bottom, top - along) <= 0.10 * (
                    top - bottom
                ):
                    adjacent.setdefault(group, {})[net] = length
    for group in crossings:
        spans.update(adjacent.get(group, {}))
    if alternate:
        for bundle in adjacent.values():
            if len(bundle) >= 2:
                spans.update(bundle)
    return sorted(spans, key=lambda n: (-spans[n], n))[:12]


def routing(parts, layout):
    """Use only verified physical supply and native USB nets in LCEDA's route classes."""
    by_ref = {p["ref"]: p for p in parts}
    rows = {p["ref"]: p for p in layout["placed"]}
    supplies = set()
    pairs = []
    reference = []
    for p in parts:
        profile = som_catalog.CATALOG.get(p["mpn"])
        if profile:
            supplies.add(electrical.named(p)["3V3"])
        if (reg := regulators.CATALOG.get(p["mpn"])) and reg.matches(p):
            supplies.update(reg.terminals(p))
        if not p.get("usb_peer"):
            continue
        peer = by_ref[p["usb_peer"]]
        profile = som_catalog.CATALOG[peer["mpn"]]
        row = rows[peer["ref"]]
        x, y, angle = row["at"]
        require(angle == 0 and profile.usb_xy, "主控数据对定位未知")
        for n, (u, v) in zip(profile.usb_pads, profile.usb_xy, strict=True):
            (pad,) = [q for q in row["geometry"] if q["number"] == str(n)]
            require(
                abs((pad["x"] - x) * 0.0254 - u) < 0.03
                and abs((pad["y"] - y) * 0.0254 - v) < 0.03
                and pad["net"] == peer["pins"][str(n)],
                "主控数据对锚点与布局不符",
            )
        minus, plus = [peer["pins"][str(n)] for n in profile.usb_pads]
        require(minus and plus and minus != plus, "缺少独立差分网络")
        pairs.append({"name": "USB_" + p["ref"], "p": plus, "n": minus})
        if p.get("reserve_return"):
            port_x, port_y, _ = rows[p["ref"]]["at"]
            far = x + max(pt[0] for pt in profile.usb_xy) / 0.0254
            require(port_x < far, "数据对方向与保护范围不符")
            # Bottom layer only. Preserve the top routing channel and allow solid GND.
            # A feed-through array has an inner VBUS pad and needs an escape
            # via before the protected section. Do not trap power between D+/D-.
            start = port_x
            protectors = []
            for esd in parts:
                if identity(esd)[:3] not in electrical.ESD:
                    continue
                pads = rows[esd["ref"]]["geometry"]
                if {pad["net"] for pad in pads} >= set(
                    p.get("series_pair", [minus, plus])
                ):
                    protectors.append(rows[esd["ref"]])
                    start = max(start, max(pad["x"] for pad in pads) + 1.65 / 0.0254)
            if p.get("pair_keepout"):
                nets = {minus, plus, *p["series_pair"]}
                require(len(nets) == 4, "差分线缺少独立串接通道")
                guard = pair_keepout(rows.values(), nets, port_y)
                reference.extend(
                    reference_guards(guard, protectors, set(p["series_pair"]))
                )
            elif far > start:
                reference.append(
                    [2, (start + far) / 2, port_y, (far - start) / 2, 1.3 / 0.0254]
                )
            if p.get("series_pair"):
                left, right = p["series_pair"]
                require(len({left, right, minus, plus}) == 4, "接口差分对不独立")
                pairs.append({"name": "PORT_" + p["ref"], "p": right, "n": left})
    # The router uses mil for class widths. This is a geometry target only.
    # Pattern characters in arbitrary net names must never select other rails.
    narrow = {
        pad["net"]
        for row in rows.values()
        for pad in row["geometry"]
        if pad.get("net") in supplies
        and pad["shape"][0] == "POLYGON"
        and 2 * min(layout_rules._bounds(pad)[2:]) < 0.0254 * 25
    }
    excluded = supplies | {pair[k] for pair in pairs for k in ("p", "n")}
    return {
        "holeGap": layout_rules.slot_clearance(layout, 0.4),
        "slotBackGuards": layout_rules.mixed_slot_guards(layout, 0.4),
        "padSpines": layout_rules.polygon_spines(layout, supplies),
        "pairs": pairs,
        "farSideNets": far_side_nets(parts, layout, excluded=excluded),
        "alternateNets": far_side_nets(
            parts, layout, excluded=excluded, alternate=True
        ),
        "returnGuards": reference,
        "narrowSupplies": sorted(
            n for n in narrow if n and re.fullmatch(r"[A-Za-z0-9_+.\-]+", n)
        ),
        "supplyNets": sorted(
            n for n in supplies if n and re.fullmatch(r"[A-Za-z0-9_+.\-]+", n)
        ),
    }


def ground_shunts(passives, net, values):
    return [
        p
        for p in passives
        if p.get("nominal") in values and set(p["pins"].values()) == {net, "GND"}
    ]


def service_sites(keys, module_x, module_width):
    """Cluster service keys at the controller, leaving a site for each bias part."""
    if not keys:
        return []
    # Reset sits beside the supply edge. Keep related strap controls together
    # below the module, instead of extending the row under output connectors.
    order = {"reset": 0, "download_aux": 1, "download": 2}
    ordered = sorted(keys, key=lambda p: (order[p["service"]], p["ref"]))
    start = max(10, module_x - module_width / 2 - 10)
    end = module_x + module_width / 2
    pitch = max(13, (end - start) / max(1, len(ordered) - 1))
    return [(p, start + i * pitch) for i, p in enumerate(ordered)]


def place_board(
    parts,
    radio,
    profile,
    datums,
    roles,
    *,
    version=3,
    controls=None,
    local_shunts=None,
    lamp_pairs=None,
    request=None,
    columns=None,
):
    """Place the antenna first, then ports, ICs, dedicated passives and controls."""
    passives = [
        p
        for p in parts
        if re.fullmatch(r"(?:C|R|L|FB)\d+", p["ref"]) and len(p["pins"]) == 2
    ]
    keys = [p for p in parts if re.fullmatch(r"(?:SW|KEY|BTN)\d+", p["ref"])]
    panel = [p for p in keys if not p.get("service")]
    maintenance = [p for p in keys if p.get("service")]
    pitch_x, pitch_y = 17, 16
    cap_w, cap_h = 11, 11
    if version >= 9 and panel:
        require(
            controls and controls["refs"] == sorted(p["ref"] for p in panel),
            "面板操作键与实际接线不一致",
        )
        pitch_x, pitch_y = controls["pitch_mm"]
        cap_w, cap_h = controls["size_mm"]
        for p in panel:
            p["keycap"] = {"shape": controls["shape"], "size_mm": [cap_w, cap_h]}
        for p in maintenance:
            p["keycap"] = {"shape": "round", "size_mm": [4.4, 4.4]}
    ports = [p for p in parts if electrical.PORT.fullmatch(p["ref"])]
    active = [p for p in parts if p not in [radio, *passives, *keys, *ports]]
    codecs = [p for p in active if p["mpn"] in electrical.CODECS]
    protectors = [p for p in active if identity(p)[:3] in electrical.ESD]
    supplies = [
        p
        for p in active
        if p["mpn"] in regulators.CATALOG or identity(p)[:3] in electrical.SOURCES
    ]
    cols = max(3, ceil((len(panel) * 1.3) ** 0.5))
    if lamp_pairs:
        # Place windows outside the key rows. Add columns to keep the reviewed pitch.
        cols = max(cols, ceil(len(panel) / 2))
    rows = ceil(len(panel) / cols)
    if version >= 5 and rows:
        # Balance the last row when it would otherwise contain one isolated key.
        cols = ceil(len(panel) / rows)
    if columns is not None:
        require(version >= 17 and 1 <= columns <= len(panel), "操作键列数异常")
        cols = columns
        rows = ceil(len(panel) / cols)
        if lamp_pairs and rows > 2:
            raise pcb_request.DoesNotFit("板框无法保留按键和对应指示灯的操作空间。")
    width = max(
        72, cols * 17 + 16, 16 + len(ports) * 18, 64 + max(0, len(codecs) - 1) * 18
    )
    if controls:
        # Leave room at both ends for cap flanges and mounting posts.
        width = max(width, ceil((cols - 1) * pitch_x + cap_w + 20))
    jacks = [p for p in ports if p["mpn"] in electrical.TRS and identity(p) in datums]
    if version >= 5 and codecs and len(jacks) == 1:
        # Room for the jack, both coupling chains and the nearest converter.
        # Keep these paths out of the control and maintenance rows.
        width = max(width, 84 + 18 * (len(codecs) - 1))
    if request:
        width = pcb_request.choose(request, "width", width)
    placed = set()

    # Work downwards from the antenna edge until the last row is known.
    def site(p, x, y, offset, angle=0):
        require(p["ref"] not in placed, "器件重复定位")
        p.update(pcb_mm=[x, y, angle], offset=offset)
        placed.add(p["ref"])

    reserved = local_shunts or {}

    def capacitor(
        owner, label, values, x, y, hint, *, required=False, angle=0, specific=False
    ):
        matching = [n for n, k in owner["labels"].items() if k == label]
        regulator = regulators.CATALOG.get(owner["mpn"])
        require(
            matching
            and all(n in owner["pins"] for n in matching)
            and (
                len(matching) == 1
                or (
                    regulator
                    and regulator.matches(owner)
                    and regulator.terminals(owner)
                    and {regulator.roles[int(n) - 1] for n in matching} == {"out"}
                    and len({owner["pins"][n] for n in matching}) == 1
                )
            ),
            f"{owner['ref']} 的 {label} 缺少可核实的去耦引脚",
        )
        n = matching[0]
        net = owner["pins"][n]
        destination = owner["ref"] + "." + n
        choices = [
            p
            for p in ground_shunts(passives, net, values)
            if reserved.get(p["ref"], destination) == destination
            and (
                not specific or re.search(hint, roles.get(p["ref"], ""), re.IGNORECASE)
            )
        ]
        require(choices or not required, f"{owner['ref']}.{n} 缺少独立可定位的去耦电容")
        if not choices:
            return

        # Text can only break ties between electrically qualified parts.
        def rank(p):
            text = roles.get(p["ref"], "")
            return (
                p["ref"] not in reserved,
                not re.search(hint, text, re.IGNORECASE),
                values.index(p["nominal"]),
                p["ref"],
            )

        cap = min(choices, key=rank)
        cap["local_pin"] = owner["ref"] + "." + n
        passives.remove(cap)
        site(cap, x, y, 1.1, angle)

    _, dx, dy, feed_y, inset = profile.land
    mx, my = 28.5, -dy - inset
    site(radio, mx, my, -6)
    power_x, power_y = mx + dx, my + feed_y
    hint = r"主控|模组|MCU|SoM|" + re.escape(radio["mpn"])
    capacitor(
        radio,
        "3V3",
        [profile.bypass[0] if profile.bypass else "100nF"],
        power_x - 2.7,
        power_y,
        hint,
        required=True,
        angle=180,
    )
    # A bulk capacitor is optional only when the bill has none beyond required local sites.
    for i, chip in enumerate(codecs):
        cx, cy = 49 + 18 * i, -10.5
        site(chip, cx, cy, -3.1)
        for label, slots in electrical.CODECS[chip["mpn"]]["bypass_sites"].items():
            for value, ox, oy in slots:
                capacitor(
                    chip,
                    label,
                    [value],
                    cx + ox,
                    cy + oy,
                    r"(?<![A-Z])" + re.escape(label) + r"(?![A-Z])",
                    required=True,
                    angle=180 if ox < 0 else 0,
                )

        if version >= 14:
            # A model can legitimately fit a small parallel cap beyond the
            # reference minimum. Keep it on the local site instead of routing
            # the analogue reference across the board to the passive row.
            rule = electrical.CODECS[chip["mpn"]]
            for label in rule["references"]:
                extra = electrical.optional_reference_site(rule, label)
                if not extra:
                    continue
                value, ox, oy = extra
                capacitor(
                    chip,
                    label,
                    [value],
                    cx + ox,
                    cy + oy,
                    r"(?<![A-Z])" + re.escape(label) + r"(?![A-Z])",
                    angle=180 if ox < 0 else 0,
                )

        names = electrical.named(chip)
        for j, label in enumerate(("CCLK", "CDATA")):
            net = names.get(label)
            pulls = [
                p
                for p in passives
                if net
                and p.get("nominal", "").endswith("Ω")
                and set(p["pins"].values()) == {net, names.get("PVDD")}
            ]
            if len(pulls) == 1:
                passives.remove(pulls[0])
                site(pulls[0], cx - 6.5, cy - 4 + 2.5 * j, 1.1)

    # Only an independently measured orientation can be turned towards a side wall.
    usb = [
        p
        for p in ports
        if datums.get(identity(p), ("",))[0] == "bottom"
        and "CC1" in p["labels"].values()
    ]
    if len(usb) == 1 and profile.usb_xy and len(profile.usb_pads) == 2:
        port = usb[0]
        labels = electrical.named(port)
        minus, plus = [radio["pins"][str(n)] for n in profile.usb_pads]
        pads = profile.usb_xy
        links = electrical.data_links(parts, radio, port) if version >= 4 else None
        if links:
            minus, plus = [v[0] for v in links]
        if (
            minus
            and plus
            and minus != plus
            and {labels.get("DN1"), labels.get("DN2")} == {minus}
            and {labels.get("DP1"), labels.get("DP2")} == {plus}
            and usb_port.left_pair(profile, port, datums)
        ):
            x = datums[identity(port)][1]
            y = my + sum(pt[1] for pt in pads) / 2
            site(port, x, y, -5.5, 270)
            port["access_edge"] = "left"
            port["usb_peer"] = radio["ref"]
            if version >= 4:
                port["reserve_return"] = True
                if links and links[0][2]:
                    port["series_pair"] = [minus, plus]
                    if version >= 6:
                        port["pair_keepout"] = True
                    for j, (external, _, resistor) in enumerate(links):
                        passives.remove(resistor)
                        site(
                            resistor,
                            mx + pads[j][0] - 3.6,
                            y + (0.9 if j == 0 else -0.9),
                            1.4 if j == 0 else -1.4,
                            0 if resistor["pins"]["1"] == external else 180,
                        )
            if len(protectors) == 1:
                esd = protectors[0]
                pairs = electrical.ESD[identity(esd)[:3]]
                channels = [{esd["pins"][n] for n in pair} for pair in pairs]
                if channels in ([{minus}, {plus}], [{plus}, {minus}]):
                    site(esd, x + 6, y, -2.4, 270 if channels[0] == {minus} else 90)
            for label, offset_mm in (("CC1", 7), ("CC2", -7)):
                bias = ground_shunts(passives, labels.get(label), ["5.1kΩ"])
                if len(bias) == 1:
                    passives.remove(bias[0])
                    site(bias[0], x + 2.4, y + offset_mm, 1.2)
    if len(jacks) == 1 and width >= 78 + max(0, len(codecs) - 1) * 18:
        jack = jacks[0]
        site(jack, width - datums[identity(jack)][1], -16, -7, 270)
        jack["access_edge"] = "right"
        # Pull isolated series paths towards their connector, keeping both channels.
        contact = electrical.TRS[jack["mpn"]]
        for kind, dy in (("tip", 4), ("ring", -4)):
            net = jack["pins"][contact[kind]]
            for distance, values in ((16, ["10Ω"]), (21, ["47uF"])):
                series = [
                    p
                    for p in passives
                    if p.get("nominal") in values
                    and net in p["pins"].values()
                    and "GND" not in p["pins"].values()
                ]
                if len(series) != 1:
                    break
                comp = series[0]
                passives.remove(comp)
                site(
                    comp,
                    width - distance,
                    -16 + dy,
                    1.6,
                    0 if comp["pins"]["2"] == net else 180,
                )
                net = next(v for v in comp["pins"].values() if v != net)
    for i, part in enumerate(supplies):
        x = 21 + 16 * (i % 3)
        y = -28.5 - 11 * (i // 3)
        site(part, x, y, -4.3)
        rule = regulators.CATALOG.get(part["mpn"])
        if rule:
            require(rule.matches(part) and rule.terminals(part), "稳压器与定位依据不符")
            labels = [
                part["labels"][str(rule.roles.index(kind) + 1)]
                for kind in ("in", "out")
            ]
            sites = rule.bypass_sites
        else:
            labels = ["VIN", "VOUT"]
            sites = ((-1, -2.9), (-1, 2.9))
        for label, (ox, oy), purpose in zip(
            labels, sites, ("输入|VIN", "输出|VOUT"), strict=True
        ):
            capacitor(
                part,
                label,
                ["10uF", "1uF"],
                x + ox,
                y + oy,
                purpose,
                required=bool(rule),
            )
        if rule and version >= 14 and rule.terminals(part):
            # Use the parallel input site only for the regulator's own
            # high-frequency bypass. Keep connector protection parts in place.
            capacitor(
                part,
                labels[0],
                ["100nF"],
                x + sites[0][0],
                y + sites[0][1] + 2.3,
                r"输入|VIN|稳压|regulator|input",
                specific=True,
            )
        if rule and rule.roles[-1] == "out":
            capacitor(
                part,
                labels[1],
                ["100nF"],
                x + sites[1][0],
                y + sites[1][1] - 2.3,
                "稳压|输出|VOUT",
            )
    capacitor(radio, "3V3", ["10uF"], power_x - 5.9, power_y, hint, angle=180)
    enable = electrical.named(radio).get("EN")
    if enable:
        capacitor(
            radio, "EN", ["1uF"], power_x - 2.7, power_y - 2.4, "EN|复位", angle=180
        )
        pulls = [
            p
            for p in passives
            if p.get("nominal") == "10kΩ"
            and set(p["pins"].values()) == {enable, electrical.named(radio)["3V3"]}
        ]
        if len(pulls) == 1:
            passives.remove(pulls[0])
            site(pulls[0], power_x - 5.9, power_y - 2.4, 1.1)

    if version >= 14:
        # All mandatory sites have been served. A second module decoupler
        # must never displace a part reserved for a different power pin.
        capacitor(
            radio,
            "3V3",
            ["100nF"],
            power_x - 2.7,
            power_y - 4.8,
            hint,
            specific=True,
            angle=180,
        )
    located = {p["ref"]: p.get("local_pin") for p in parts if p["ref"] in reserved}
    require(located == reserved, "已复核去耦未全部分配到各自的真实物理脚")

    # Remaining devices occupy independent bands, leaving clearance at mounting holes.
    lights = {}
    if lamp_pairs:
        lights = {p["ref"]: p for p in active if p["mpn"] in electrical.INDICATORS}
        require(
            set(lamp_pairs) == {p["ref"] for p in panel}
            and set(lamp_pairs.values()) == lights.keys()
            and len(lamp_pairs) == len(lights),
            "不能在保留键距的条件下给每个操作键安排对应灯窗",
        )
    others = [p for p in active if p["ref"] not in placed and p["ref"] not in lights]
    depth = 23 + 11 * ceil(len(supplies) / 3)
    count = max(1, (width - 16) // 16)
    for i, p in enumerate(others):
        site(p, 16 + 16 * (i % count), -depth - 7 - 14 * (i // count), -4.5)
    depth += 14 * ceil(len(others) / count)
    if maintenance:
        positions = (
            service_sites(maintenance, mx, profile.size_mm[0])
            if version >= 10 and len(maintenance) > 2
            else [
                (p, 10 + 26 * i)
                for i, p in enumerate(
                    sorted(maintenance, key=lambda k: k["service"] != "reset")
                )
            ]
        )
        for p, x in positions:
            require(x + 8 <= width, "维护键和偏置元件超出板框。")
            site(p, x, -depth - 4, -4)
            signal = set(p["pins"].values()) - {"GND"}
            pulls = [
                r
                for r in passives
                if r.get("nominal") == "10kΩ"
                and set(r["pins"].values()) == signal | {electrical.named(radio)["3V3"]}
            ]
            if len(pulls) == 1:
                passives.remove(pulls[0])
                site(pulls[0], x + 5, -depth - 4, 1.1)
        depth += 10
    count = (width - 16) // 6
    for i, p in enumerate(passives):
        site(p, 10 + 6 * (i % count), -depth - 2 - 4 * (i // count), 1.15)
    depth += 4 * ceil(len(passives) / count)
    lower = [p for p in ports if p["ref"] not in placed]
    first = 21 if lower else 12
    first += max(0, ceil((cap_h - 15) / 2))
    setback = max(9, ceil(cap_h / 2 + 3)) if controls else 9
    if lights:
        setback += 6
        if rows > 1:
            first += 6
    height = max(60, ceil(depth + first + max(0, rows - 1) * pitch_y + setback))
    if request:
        height = pcb_request.choose(request, "height", height)
        pcb_request.verify(request, [width, height])
    for i, p in enumerate(panel):
        in_row = min(cols, len(panel) - (i // cols) * cols)
        site(
            p,
            width / 2 + pitch_x * (i % cols - (in_row - 1) / 2),
            first + pitch_y * (i // cols) - height,
            -4.5,
        )
        if lights:
            lamp = lights[lamp_pairs[p["ref"]]]
            lamp["control_key"] = p["ref"]
            x, y, _ = p["pcb_mm"]
            sign = -1 if rows > 1 and i < cols else 1
            site(lamp, x, y + sign * (cap_h / 2 + 4.5), sign * 1.7)
    for i, p in enumerate(lower):
        face, distance = datums.get(identity(p), ("unconfirmed", 7))
        site(p, 17 + 18 * i, distance - height, 5, 180 if face == "top" else 0)
        if face != "unconfirmed":
            p["access_edge"] = "bottom"
    require(len(placed) == len(parts), "仍有器件未定位")
    marks = []
    for p in parts:
        x, y, r = p["pcb_mm"]
        p["pcb_mm"] = [round(x, 4), round(y + height, 4), r]
        if p.get("service"):
            marks.append(
                [
                    x - 2,
                    round(y + height + 4.5, 4),
                    {"reset": "RST", "download": "BOOT", "download_aux": "STRAP"}[
                        p["service"]
                    ],
                    32,
                ]
            )
    return width, height, marks
