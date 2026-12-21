"""Small-signal checks on actual library values and the compiled connectivity.

No product dispatch: hints are component choices, never pin assignments. A sole
frequency in a low-pass request is treated as an approximate corner, not a
stop-band attenuation specification. Avoid claiming a full transfer function.
"""

import math
import re
from unicodedata import normalize

from .active_sheet import CAPS, RESISTORS
from .blocks import PARTS

SCALE = {
    "": 1,
    "m": 1e-3,
    "k": 1e3,
    "K": 1e3,
    "M": 1e6,
    "u": 1e-6,
    "μ": 1e-6,
    "n": 1e-9,
    "p": 1e-12,
}


def value_in_si(label, unit):
    if not isinstance(label, str):
        return None
    match = re.fullmatch(
        r"(\d{1,12}(?:\.\d{1,12})?)\s*([mkKMuμnp]?)\s*" + unit,
        normalize("NFKC", label).strip(),
    )
    if match and (value := float(match[1]) * SCALE[match[2]]) > 0:
        return value
    return None


def cutoff(text):
    s = normalize("NFKC", text)
    if not re.search(
        r"低通|low[- ]?pass|截止频率|滤掉.{0,18}以上|滤除.{0,18}以上", s, re.IGNORECASE
    ):
        return None
    if re.search(
        r"高通|带通|带阻|采样率|时钟|转速|谐振|开关频率|纹波|陷波|不要低通|不需要低通|[-~至到]\s*\d+\s*[kKM]?\s*[Hh][Zz]",
        s,
    ):
        return None
    hits = re.findall(
        r"(?<![.\d])(\d{1,9}(?:\.\d{1,6})?)\s*([kKM]?)\s*(?:[Hh][Zz]|赫兹)", s
    )
    if len(hits) == 1:
        number, scale = hits[0]
        return float(number) * SCALE[scale] or None
    return None


def pole(r, c):
    return 1 / (math.tau * r * c)


def hints(text):
    # Reuse the local component index. These must still go through live lookup.
    choices = [(mpn, value) for _, mpn, value in [*RESISTORS.values(), *CAPS.values()]]
    choices.append((PARTS["series"][1], "1kΩ"))
    result = {"reference_parts": {}}
    target = cutoff(text)
    if target:
        options = [
            (pole(r, c), rn, cn)
            for rn, rv in choices
            if (r := value_in_si(rv, "Ω"))
            for cn, cv in choices
            if (c := value_in_si(cv, "F"))
        ]
        hz, rn, cn = min(options, key=lambda row: abs(math.log(row[0] / target)))
        if abs(hz / target - 1) <= 0.1:
            result["reference_parts"] = {
                name: value for name, value in choices if name in (rn, cn)
            }
            result["calculation"] = {
                "assumption": "仅当采用一阶无源RC低通，按高阻负载估算。优先按此选型，显式用户要求优先。",
                "target_hz": target,
                "nominal_hz": round(hz, 5),
                "resistor": rn,
                "capacitor": cn,
            }
    return result


def low_pass_check(text, spec):
    """Check only isolated, loaded-at-a-header RC branches with a shared ground."""
    target = cutoff(text)
    if not target:
        return []
    parts = spec["items"]

    def nodes(p):
        return set(p["pins"].values()) - {None}

    def group(unit):
        return [
            (p, value)
            for p in parts
            if len(p["pins"]) == 2
            and len(nodes(p)) == 2
            and (value := value_in_si(p.get("nominal"), unit))
        ]

    checks = []
    for r, rv in group("Ω"):
        for c, cv in group("F"):
            common = nodes(r) & nodes(c)
            if (
                len(common) != 1
                or nodes(c) - common not in ({"GND"}, {"AGND"}, {"VSS"})
                or nodes(r) & {"GND", "AGND", "VSS"}
            ):
                continue
            ports = set()
            for item in parts:
                if item in (r, c):
                    continue
                if re.fullmatch(r"(?:J|P|CN|H|X)\d+", item["ref"]):
                    ports.update(nodes(item))
                elif nodes(item) & nodes(r):
                    break
            else:
                if not (nodes(r) | nodes(c)) <= ports:
                    continue
                hz = pole(rv, cv)
                checks.append(
                    {
                        "pair": r["ref"] + " / " + c["ref"],
                        "target_hz": target,
                        "hz": round(hz, 6),
                        "deviation": round(abs(hz / target - 1), 6),
                    }
                )
    return checks
