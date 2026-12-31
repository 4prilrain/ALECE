"""Verified fixed-voltage regulator contracts. Thermal metrics are for screening only."""

from dataclasses import dataclass

from . import component_preferences, nominal, trusted_parts

INPUT_5V = frozenset(("VBUS", "5V", "N5V", "VBUS_5V", "USB_5V", "5V_USB"))
OUTPUT_3V3 = frozenset(("N3V3", "3V3", "+3V3"))


@dataclass(frozen=True)
class Regulator:
    model: str
    footprint: str
    roles: tuple[str, ...]  # physical pin order including exposed pads
    voltage: float
    max_input: float
    rated_ma: int
    dropout_mv: int
    theta_ja: float
    min_input_uf: float
    min_effective_uf: float
    max_output_uf: float | None
    # Local input and output bypass centers, from the zero-rotation LCEDA pads.
    bypass_sites: tuple[tuple[float, float], tuple[float, float]]
    source: str
    url: str

    @property
    def identity(self):
        lock = trusted_parts.LOCKS[self.model]
        return self.model, lock.code, lock.package

    def matches(self, part):
        lock = trusted_parts.LOCKS[self.model]
        return (
            tuple(part.get(k) for k in ("mpn", "code", "package")) == self.identity
            and part.get("maker") == lock.maker
            and part.get("footprint") == self.footprint
            and part["labels"]
            == {str(i): label for i, label in enumerate(lock.pins, 1)}
        )

    def pins(self, vin, vout):
        net = {"in": vin, "en": vin, "out": vout, "gnd": "GND", "nc": None}
        return {str(n): net[role] for n, role in enumerate(self.roles, 1)}

    def terminals(self, part):
        pins = part["pins"]
        vin = pins.get(str(self.roles.index("in") + 1))
        vout = pins.get(str(self.roles.index("out") + 1))
        if vin in INPUT_5V and vout in OUTPUT_3V3 and pins == self.pins(vin, vout):
            return vin, vout
        return None

    def estimates(self, vin, required_ma):
        loss = round((vin - self.voltage) * required_ma, 6)
        rise = round(self.theta_ja * loss / 1000, 3)
        # This is a rating calculation, not a claim about the project's actual PCB.
        return {
            "nominal_in_v": vin,
            "nominal_out_v": self.voltage,
            "rated_ma": self.rated_ma,
            "dropout_limit_mv_at_rated": self.dropout_mv,
            "dissipation_at_capacity_mw": loss,
            "theta_ja_reference_c_per_w": self.theta_ja,
            "reference_rise_c": rise,
            "reference_max_ambient_c": round(125 - rise, 3),
            "regulator_source": self.source,
            "regulator_url": self.url,
        }

    def headroom(self, vin, required_ma):
        """Keep regulation margin, input range and dissipation independent."""
        drop = round((vin - self.voltage) * 1000, 6)
        return {
            "vin_mv": round(vin * 1000),
            "vout_mv": round(self.voltage * 1000),
            "vin_max_mv": round(self.max_input * 1000),
            "vin_minus_vout_mv": drop,
            "dropout_max_mv_at_rated": self.dropout_mv,
            "headroom_mv": round(drop - self.dropout_mv, 6),
            "input_margin_mv": round((self.max_input - vin) * 1000, 6),
            "rated_ma": self.rated_ma,
            "capacity_check_ma": required_ma,
            "power_mw_at_capacity": self.estimates(vin, required_ma)[
                "dissipation_at_capacity_mw"
            ],
            "reference_rise_c": self.estimates(vin, required_ma)["reference_rise_c"],
            "nominal_screen": self.suitable(vin, self.voltage, required_ma),
        }

    def limits(self):
        return (
            f"推荐输入电压上限 {self.max_input:g} V，标称输出 {self.voltage:g} V。"
            f"在 {self.rated_ma} mA 时，维持稳压所需的最小输入余量（dropout）最坏为 {self.dropout_mv} mV。"
            "按最低输入核算 VIN−VOUT 必须留足这份余量。dropout 不限制 VIN−VOUT 的最大值。"
            "按最高输入另查输入范围，按 (VIN−VOUT)×负载电流估算耗散，加计静态电流并核对结温。"
        )

    def suitable(self, vin, vout, required_ma):
        return (
            vout == self.voltage
            and self.voltage + self.dropout_mv / 1000 < vin <= self.max_input
            and 0 < required_ma < self.rated_ma
        )


# All pin maps below were verified by code and physical pin number in LCEDA Pro.
# The DCY output tab and DRV ground pad are electrically different.
CATALOG = {
    entry.model: entry
    for entry in (
        Regulator(
            "TLV1117LV33DCYR",
            "53d8951d1ed44446b5cd0839456762f2",
            ("gnd", "out", "in", "out"),
            3.3,
            5.5,
            1000,
            700,
            62.9,
            0.1,
            0.5,
            None,
            ((5.8, 2.3), (5.8, 0.0)),
            "TI TLV1117LV SBVS160C pp.3–5,13–15, DCY",
            "https://www.ti.com/lit/ds/symlink/tlv1117lv.pdf",
        ),
        Regulator(
            "TLV75733PDRVR",
            "fdb9276394a64f77b1803a424ff74dcd",
            ("out", "nc", "gnd", "en", "nc", "in", "gnd"),
            3.3,
            5.5,
            1000,
            475,
            100.2,
            1,
            0.47,
            200,
            ((2.9, 0.65), (-2.9, 0.65)),
            "TI TLV757P SBVS322C pp.3–6, DRV (JEDEC)",
            "https://www.ti.com/lit/ds/symlink/tlv757p.pdf",
        ),
    )
}


def choices(vin, vout, required_ma):
    allowed = trusted_parts.identities()
    return sorted(
        (
            rule
            for name, rule in CATALOG.items()
            if name in allowed
            and not component_preferences.disabled(name)
            and not component_preferences.disabled(allowed[name])
            and rule.suitable(vin, vout, required_ma)
        ),
        key=lambda r: (r.estimates(vin, required_ma)["reference_rise_c"], r.dropout_mv),
    )


def shunts(parts, net):
    caps = []
    for d in parts:
        if len(d["pins"]) != 2 or set(d["pins"].values()) != {net, "GND"}:
            continue
        value = nominal.value_in_si(d.get("nominal"), "F")
        if value:
            caps.append({"ref": d["ref"], "nominal_uf": round(value * 1e6, 6)})
    return caps


def screen(rule, part, items, required_ma):
    vin, vout = rule.terminals(part)
    cin = shunts(items, vin)
    cout = shunts(items, vout)
    report = rule.estimates(5.0, required_ma)
    blockers = []
    if not rule.suitable(5.0, 3.3, required_ma):
        blockers.append("标称电压、压差或输出电流无余量")
    for label, caps, minimum in (("输入", cin, rule.min_input_uf), ("输出", cout, 1)):
        if not any(c["nominal_uf"] >= minimum for c in caps):
            blockers.append(f"{label}未核实至少一颗 {minimum:g} µF 或更大的对地电容")
    if rule.max_output_uf and sum(c["nominal_uf"] for c in cout) > rule.max_output_uf:
        blockers.append("输出端标称总容量超过手册推荐范围")
    return {
        **report,
        "regulator": part["ref"],
        "model": rule.model,
        "input_capacitors": cin,
        "output_capacitors": cout,
        "blockers": blockers,
        "status": "blocked" if blockers else "review",
        "note": (
            f"输出端有效容量须大于 {rule.min_effective_uf:g} µF。清单统计同网标称值，未验证偏压、老化、距离或瞬态。"
            "手册热阻取决于参考板。实际结温、散热铜面积与输入裕量仍待核实。"
        ),
    }
