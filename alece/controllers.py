"""Workbench MCU preferences. Never treat a family name as a verified part."""

import re
from contextlib import contextmanager
from contextvars import ContextVar

# Full orderable parts, not a whitelist of controllers or a board selection.
BUILTINS = {
    "ESP32-C3-MINI-1-H4X": (
        "联网模组 · 4 MB Flash",
        "Wireless module · 4 MB Flash",
        "C41349510",
        43083447,
    ),
    "ESP32-S3-WROOM-1-N16R8": (
        "显示与音频模组 · 16 MB Flash + 8 MB PSRAM",
        "Display and audio module · 16 MB Flash + 8 MB PSRAM",
        "C2913202",
        3198300,
    ),
    "STM32F103C8T6": (
        "通用控制 · 64 KB Flash",
        "General control · 64 KB Flash",
        "C8734",
        9243,
    ),
    "RP2040": (
        "裸芯片 · 需外接程序 Flash，不是开发板",
        "Bare IC · external program flash, not a board",
        "C2040",
        2392,
    ),
    "NRF52840-QIAA-F-R7": (
        "低功耗蓝牙 · 1 MB Flash",
        "Bluetooth LE · 1 MB Flash",
        "C3606858",
        None,
    ),
}
FAMILIES = {
    "ESP32-C3": "ESP32-C3-MINI-1-H4X",
    "ESP32-S3": "ESP32-S3-WROOM-1-N16R8",
    "NRF52840": "NRF52840-QIAA-F-R7",
}
FAMILY_BY_PART = {v: k for k, v in FAMILIES.items()}
ALIASES = {**FAMILIES, "PMBT3906": "PMBT3906,215"}
LIMIT = 32
_active = ContextVar("controller_preferences", default=None)


# The retired assembly is not its bare MCU. Bound text matches on both sides
# so longer MPNs and unrelated modules are not mistaken for this board.
_RETIRED = re.compile(
    r"(?<![A-Z0-9])(?:SC0917|C21351132|(?:RASPBERRY[ _-]?PI[ _-]?)?PICO[ _-]?H)(?![A-Z0-9])",
    re.IGNORECASE | re.ASCII,
)


def retired(name):
    return isinstance(name, str) and _RETIRED.fullmatch(name.strip()) is not None


def mentions_retired(text):
    return isinstance(text, str) and _RETIRED.search(text) is not None


def defaults():
    return [{"model": model, "enabled": True} for model in BUILTINS]


def normalize(rows, *, component=False):
    if not isinstance(rows, list) or len(rows) > LIMIT:
        raise ValueError(f"器件优选每类最多保留 {LIMIT} 项。")
    migrated = {}
    seen = set()
    result = []
    for row in rows:
        if (
            not isinstance(row, dict)
            or set(row) not in ({"model", "enabled"}, {"model", "enabled", "code"})
            or type(row["enabled"]) is not bool
            or not isinstance(row["model"], str)
        ):
            raise ValueError("器件优选条目无效。")
        name = row["model"].strip()
        if retired(name) or retired(row.get("code")):
            continue  # Migrate existing custom preferences without breaking the profile.
        if (
            not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9._/+-]{1,46}[A-Za-z0-9](?:,[0-9]{3})?", name
            )
            or len(name) > 48
            or ("/" in name and (not component or "//" in name))
            or not re.search(r"[A-Za-z]" if component else r"^[A-Za-z]", name)
            or not re.search(r"[0-9]", name)
            or ".." in name
            or re.fullmatch(r"C\d+", name, re.IGNORECASE)
            or name.upper().startswith("SK-")
        ):
            raise ValueError("请输入有效系列或型号，不要填写立创编号或说明。")
        key = name.upper()
        if key in seen:
            raise ValueError("器件型号重复。")
        seen.add(key)
        model = ALIASES.get(key, key)
        if "code" in row and (
            not isinstance(row["code"], str)
            or not re.fullmatch(r"C[1-9][0-9]{1,11}", row["code"])
        ):
            raise ValueError("请输入有效的立创编号。")
        if model in migrated:
            # Profiles may have included both a legacy family and its exact variant.
            old = migrated[model]
            old["enabled"] &= row["enabled"]
            if "code" in row and old.setdefault("code", row["code"]) != row["code"]:
                raise ValueError("同一型号不能绑定不同立创编号。")
            continue
        migrated[model] = {**row, "model": model}
        result.append(migrated[model])
    return result


@contextmanager
def use(rows):
    token = _active.set(rows)
    try:
        yield
    finally:
        _active.reset(token)


def current():
    rows = _active.get()
    return defaults() if rows is None else rows


def preferences():
    return {
        r["model"]: BUILTINS.get(r["model"], ("自定义",))[0]
        for r in current()
        if r["enabled"] and not disabled(r["model"])
    }


def disabled(mpn):
    # Only match explicit names and delimited variants. Do not infer a match
    # from an arbitrary prefix (e.g. RP2040 vs RP20400) or a third-party alias.
    name = mpn.upper()
    if retired(name):
        return name
    family = FAMILY_BY_PART.get(name, name)
    for row in current():
        key = row["model"].upper()
        key = FAMILY_BY_PART.get(key, key)
        if not row["enabled"] and (
            name == key
            or family == key
            or name == row.get("code")
            or name.startswith(key + "-")
            or (key == "STM32F103C8T6" and name == key + "TR")
            or (
                key in ("ESP32-C3", "ESP32-S3")
                and re.fullmatch(re.escape(key) + r"[A-Z]\w*", name)
            )
        ):
            return row["model"]
    return None
