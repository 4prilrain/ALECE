"""Separate conflicting strap pulls only when every physical load is accounted for."""

import re

from . import electrical, regulators, som_catalog
from .circuit import require

GPIO = re.compile(r"(?<![A-Z0-9_])(?:GP)?(IO\d+)(?![A-Z0-9_])", re.IGNORECASE)
FIXED = re.compile(
    r"绑带|启动脚|下载键|上拉|下拉|电平|不[要改动]*接|浮空|悬空|保持未接|留空|并网|短接|复用|"
    r"熔丝|硬接|指定接线|引脚|(?<![A-Z0-9])(?:(?:GP)?IO|R|SW|U)\d+|"
    r"strap|boot|eFuse|JTAG|pull[ -]?(?:up|down)|leave open|\d\s*k?\s*(?:Ω|欧|ohm)",
    re.IGNORECASE,
)
PULL_UP = re.compile(r"上拉|pull[ -]?up", re.IGNORECASE)
PULL_DOWN = re.compile(r"下拉|pull[ -]?down", re.IGNORECASE)
DOWNLOAD = re.compile(r"下载|启动|boot|download", re.IGNORECASE)
OTHER = re.compile(
    r"复用|功能键|兼用|用户|触发|长按|按住不放|供电键|shared|also|dual|user",
    re.IGNORECASE,
)


def service_purpose(text):
    """A separate marking is not an extra user function. Keep mixed clauses."""
    return re.sub(
        r"(?<![^，。；、,;\s])(?:与|和)用户(?:操作|功能)?(?:键|按键|按钮)"
        r"(?:分开|分别|独立)(?:标识|标注|标记|布置|设置)(?=[，。；、,;\s]|$)",
        "",
        text,
    )


def verified_pull(part, row):
    return electrical.verified_resistor(part, row, "10kΩ")


def plan(result, rows, items, description):
    """No new parts, GPIO allocation, inferred pull direction or changed user nets."""
    if FIXED.search(description):
        return None
    catalog = electrical.repair_catalog(rows)
    if any(p["code"] not in catalog for p in result["devices"].values()):
        return None
    parts = electrical.inventory(result, rows)
    chips = [p for p in parts if p["mpn"] in som_catalog.CATALOG]
    if len(chips) != 1:
        return None
    chip = chips[0]
    module = som_catalog.CATALOG[chip["mpn"]]
    rail = electrical.named(chip).get("3V3")
    highs = [
        str(n)
        for n, level in module.download_straps
        if level == 0 and n in module.boot_high
    ]
    lows = {
        str(n)
        for n in module.default_low
        if n in module.straps and n not in module.reserved
    }
    if (
        len(highs) != 1
        or not lows
        or not som_catalog.matches(chip["mpn"], catalog[chip["code"]])
        or not module.observed_footprint
        or chip.get("footprint") != module.observed_footprint
        or chip["labels"] != module.pins
        or rail not in regulators.OUTPUT_3V3
        or electrical.source_rails({p["ref"]: p for p in parts}) != [rail]
    ):
        return None
    high = highs[0]
    net = chip["pins"][high]
    pins = {n for n, v in chip["pins"].items() if v == net}
    if (
        not net
        or net in {"GND", rail, *regulators.INPUT_5V}
        or not pins <= {high, *lows}
        or any(s["net"] == net for s in result["signals"].values())
    ):
        return None
    roles = {ref: item for item in items for ref in item["refs"]}
    if len(roles) != sum(len(item["refs"]) for item in items):
        return None
    labels = {module.pins[n]: n for n in [high, *lows]}
    if len(labels) != len(lows) + 1:
        return None
    pulls = {}
    key = None
    for part in parts:
        if part is chip or net not in part["pins"].values():
            continue
        ref = part["ref"]
        role = roles.get(ref)
        if not role or role["mpn"] != part["mpn"] or role["refs"] != [ref]:
            return None
        note = role["reason"]
        names = GPIO.findall(note.upper())
        if len(names) != 1 or names[0] not in labels or OTHER.search(note):
            return None
        n = labels[names[0]]
        ends = set(part["pins"].values())
        if electrical.switch_matches(part, part):
            access = result["mechanical"].get(ref, "")
            if (
                key
                or n != high
                or not electrical.observed_part(part, catalog[part["code"]])
                or not electrical.switch_valid(part)
                or ends != {net, "GND"}
                or not DOWNLOAD.search(note)
                or not DOWNLOAD.search(access)
                or OTHER.search(access)
            ):
                return None
            key = ref
            continue
        upward = n == high
        if (
            n in pulls
            or not verified_pull(part, catalog[part["code"]])
            or ends != {net, rail if upward else "GND"}
            or bool(PULL_UP.search(note)) != upward
            or bool(PULL_DOWN.search(note)) == upward
            or chip["pins"][n] not in (net, None)
            or re.search(
                r"不要|不接|取消|禁止|不得|勿接|未接|悬空|可选|备用|optional|dnp|nc\b",
                note,
                re.IGNORECASE,
            )
        ):
            return None
        end = next(k for k, v in part["pins"].items() if v == net)
        pulls[n] = ref + "." + end
    if not key or high not in pulls or len(pulls) < 2 or not pins <= pulls.keys():
        return None
    changes = {}
    used = {v.upper() for p in parts for v in p["pins"].values() if v}
    notes = []
    root = chip["ref"]
    for n, terminal in sorted(pulls.items()):
        if n == high:
            continue
        name = "BIAS_" + module.pins[n]
        if name.upper() in used or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,9}", name):
            return None
        used.add(name.upper())
        changes[root + "." + n] = [chip["pins"][n], name]
        changes[terminal] = [net, name]
        notes.append(
            f"{root}.{n}（{module.pins[n]}）经 {terminal.split('.')[0]} 单独下拉"
        )
    return {
        "changes": changes,
        "boot": root + "." + high,
        "key": key,
        "net": net,
        "source": f"{chip['mpn']} v{module.revision} · Boot Configurations",
        "url": module.url,
        "note": f"{root}.{high}（{module.pins[high]}）保留 {pulls[high].split('.')[0]} 上拉与 {key} 下载键。"
        + "，".join(notes)
        + "。已分开相反偏置。仍须核对熔丝状态并实测复位和下载。",
    }


def verify(result, rows, items, description, proof):
    """Reproduce the decision from the saved original endpoints, even after reopening."""
    original = {r: {**d, "pins": dict(d["pins"])} for r, d in result["devices"].items()}
    for pin, (old, new) in proof["changes"].items():
        r, n = pin.split(".")
        require(original[r]["pins"][n] == new, "启动偏置修订端点变化")
        original[r]["pins"][n] = old
    require(
        plan({**result, "devices": original}, rows, items, description) == proof,
        "无法复核启动偏置修订",
    )
    control = electrical.service_controls(electrical.inventory(result, rows)).get(
        proof["boot"]
    )
    require(
        control == {"kind": "download", "switch": proof["key"], "net": proof["net"]},
        "下载键、上拉或端点不符",
    )


def reconcile(notes, proof):
    if not proof:
        return notes, []
    corrected, conflicts = [], []
    for note in notes:
        pins = {proof["boot"], *proof["changes"]}
        if (
            re.search(r"绑带|启动|boot", note, re.IGNORECASE)
            and PULL_UP.search(note)
            and PULL_DOWN.search(note)
            and sum(
                bool(
                    re.search(
                        rf"(?<![A-Z0-9]){re.escape(p)}(?!\d)", note, re.IGNORECASE
                    )
                )
                for p in pins
            )
            >= 2
        ):
            conflicts.append({"original": note, "actual": [proof["note"]]})
        else:
            corrected.append(note)
    return [*corrected, proof["note"]], conflicts
