"""Workbench MCU preferences. Never treat a family name as a verified part."""

import re
from contextlib import contextmanager
from contextvars import ContextVar

# Only these five entries seed new profiles. The descriptions are hints, not
# pin maps or assertions of support for every package in a family.
BUILTINS = {
    "ESP32-C3": ("日常联网、无线传感器", "Connected devices and wireless sensors"),
    "ESP32-S3": (
        "无线交互、显示、语音与 USB",
        "Displays, audio, wireless interaction and USB",
    ),
    "STM32F103C8T6": (
        "通用控制、仪表与传感器",
        "General control, instruments and sensors",
    ),
    "RP2040": (
        "USB 外设、键盘与自定义数字接口",
        "USB devices, keyboards and custom digital interfaces",
    ),
    "nRF52840": ("低功耗蓝牙与电池设备", "Bluetooth LE and battery-powered devices"),
}
LIMIT = 32
_active = ContextVar("controller_preferences", default=None)


def defaults():
    return [{"model": model, "enabled": True} for model in BUILTINS]


def normalize(rows, *, component=False):
    if not isinstance(rows, list) or len(rows) > LIMIT:
        raise ValueError(f"器件优选每类最多保留 {LIMIT} 项。")
    canonical = {name.upper(): name for name in BUILTINS}
    seen = set()
    result = []
    for row in rows:
        if (
            not isinstance(row, dict)
            or set(row) != {"model", "enabled"}
            or type(row["enabled"]) is not bool
            or not isinstance(row["model"], str)
        ):
            raise ValueError("器件优选条目无效。")
        name = row["model"].strip()
        if (
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/+-]{1,46}[A-Za-z0-9]", name)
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
        result.append(
            {
                "model": key if component else canonical.get(key, key),
                "enabled": row["enabled"],
            }
        )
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
    for row in current():
        key = row["model"].upper()
        if not row["enabled"] and (
            name == key
            or name.startswith(key + "-")
            or (key == "STM32F103C8T6" and name == key + "TR")
            or (
                key in ("ESP32-C3", "ESP32-S3")
                and re.fullmatch(re.escape(key) + r"[A-Z]\w*", name)
            )
        ):
            return row["model"]
    return None
