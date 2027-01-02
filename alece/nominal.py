"""Small-signal checks on actual library values and the compiled connectivity.

No product dispatch: hints are component choices, never pin assignments. A sole
frequency in a low-pass request is treated as an approximate corner, not a
stop-band attenuation specification. Avoid claiming a full transfer function.
"""

import math
import re
from decimal import Decimal
from unicodedata import normalize

from . import component_preferences

EXPONENTS = {
    "": 0,
    "m": -3,
    "k": 3,
    "K": 3,
    "M": 6,
    "u": -6,
    "μ": -6,
    "n": -9,
    "p": -12,
}


def exact_value(label, unit):
    """Compare catalog nominals without introducing a floating point tolerance."""
    if not isinstance(label, str):
        return None
    match = re.fullmatch(
        r"(\d+(?:\.\d+)?|\.\d+)\s*([mkKMuμnp]?)\s*" + unit,
        normalize("NFKC", label).strip(),
    )
    if match:
        value = Decimal(f"{match[1]}e{EXPONENTS[match[2]]}")
        if value > 0:
            return value
    return None


def value_in_si(label, unit):
    exact = exact_value(label, unit)
    if exact and 0 < (value := float(exact)) < math.inf:
        return value
    return None


def cutoff(text):
    s = normalize("NFKC", text)
    if not re.search(
        r"低通|low[- ]?pass|截止频率|滤(?:掉|除)[^，,。;；]*以上", s, re.IGNORECASE
    ):
        return None
    if re.search(
        r"高通|带通|带阻|采样率|时钟|转速|谐振|开关频率|纹波|陷波|不要低通|不需要低通|[-−~至到]\s*(?:\d+(?:\.\d+)?|\.\d+)\s*[kKM]?\s*(?:[Hh][Zz]|赫兹)",
        s,
    ):
        return None
    hits = re.findall(
        r"(?<![.\d])(\d+(?:\.\d+)?|\.\d+)\s*([kKM]?)\s*(?:[Hh][Zz]|赫兹)", s
    )
    if len(hits) == 1:
        number, scale = hits[0]
        value = float(f"{number}e{EXPONENTS[scale]}")
        return value if 0 < value < math.inf else None
    return None


def pole(r, c):
    denominator = math.tau * r * c
    if not 0 < denominator < math.inf:
        return None
    hz = 1 / denominator
    return hz if math.isfinite(hz) else None


def cutoff_tolerance(text):
    """Only a percentage explicitly attached to the corner applies to the pole."""
    s = normalize("NFKC", text)
    values = re.findall(
        r"(?:截止频率|低通频率|低通|[Ff]c)\s*(?:为|是|约|[:=])?\s*"
        r"(?:(?:\d+(?:\.\d+)?|\.\d+)\s*[kKM]?\s*(?:[Hh][Zz]|赫兹)\s*,?\s*)?"
        r"(?:(?:允许)?(?:相对)?(?:误差|偏差|容差)\s*(?:不超过|不大于|最多|为|在|≤|<=|[:=])?\s*(?:±|\+/-)?|±|\+/-)"
        r"\s*(\d+(?:\.\d+)?|\.\d+)\s*%",
        s,
    )
    if len(values) == 1:
        tolerance = float(values[0]) / 100
        if math.isfinite(tolerance):
            return tolerance
    return None


def outside_tolerance(item):
    return item.get("tolerance") is not None and item["deviation"] > item["tolerance"]


def hints(text):
    result = {"reference_parts": {}}
    target = cutoff(text)
    if target:
        choices = list(component_preferences.passive_values())
        options = [
            (hz, rn, cn)
            for rn, rv in choices
            if (r := value_in_si(rv, "Ω"))
            for cn, cv in choices
            if (c := value_in_si(cv, "F")) and (hz := pole(r, c))
        ]
        if not options:
            return result
        hz, rn, cn = min(
            options, key=lambda row: abs(math.log(row[0]) - math.log(target))
        )
        tolerance = cutoff_tolerance(text)
        deviation = abs(hz / target - 1)
        if math.isfinite(deviation) and (tolerance is None or deviation <= tolerance):
            result["reference_parts"] = {
                name: value for name, value in choices if name in (rn, cn)
            }
            result["calculation"] = {
                "assumption": "仅给出当前优选清单中最接近目标的一阶 RC 高阻负载估算。请核对偏差、实际容差和负载，必要时另选器件。",
                "deviation": deviation,
                "tolerance": tolerance,
                "target_hz": target,
                "nominal_hz": hz,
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
                if hz is None or not math.isfinite(hz / target):
                    raise ValueError("RC 频率或相对偏差超出可表示范围，请核对单位。")
                checks.append(
                    {
                        "pair": r["ref"] + " / " + c["ref"],
                        "target_hz": target,
                        "hz": hz,
                        "deviation": abs(hz / target - 1),
                        "tolerance": cutoff_tolerance(text),
                    }
                )
    return checks
