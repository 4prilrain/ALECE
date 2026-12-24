"""ALECE's local source cards. Library codes are lookup keys, not live results."""

from . import (
    board_modules,
    board_rules,
    component_preferences,
    controllers,
    layout_rules,
    measurement,
    som_catalog,
)
from .part_evidence import REFERENCES

WROOM, WROOM_CODE, WROOM_PACKAGE = layout_rules.WROOM
CODES = {
    WROOM: WROOM_CODE,  # legacy review, not a SoM candidate
    **{m: s.code for m, s in board_modules.CORES.items()},
    **{m: s.code for m, s in som_catalog.CATALOG.items()},
    measurement.MCU[0]: measurement.MCU[1],
    **{sensor.mpn: sensor.code for sensor in measurement.SENSORS},
    "AD7606C-16BSTZ": "C5371769",
    "ADS131M08IPBS": "C2685451",
    **{mpn: code for code, mpn in board_rules.DRAWINGS},
}


def catalog_cards():
    pages = {mpn: d[3] for mpn, d in controllers.BUILTINS.items()}
    pages.update(
        {
            m: p.page
            for group in component_preferences.GROUPS.values()
            for m, p in group.parts.items()
        }
    )
    for mpn, code in component_preferences.CODES.items():
        maker, package = component_preferences.SUPPLIER[code]
        page = pages[mpn]
        yield {
            "mpn": mpn,
            "code": code,
            "package": package,
            "kind": "catalog",
            "title": f"立创商城 · {maker} · {mpn} · {code}",
            "url": f"https://item.szlcsc.com/{page}.html"
            if page
            else f"https://www.lcsc.com/product-detail/{code}.html",
            "notes": f"{maker} · {package}。优选订货身份，不证明实时库存或电气兼容性。",
        }


def documents():
    """Read the same engineering references used by the deterministic checks."""
    cards = []

    def add(kind, title, url, notes, mpn=None, package=None):
        cards.append(
            {
                "kind": kind,
                "title": title,
                "url": url,
                "notes": notes,
                "mpn": mpn,
                "code": CODES.get(mpn) or component_preferences.CODES.get(mpn),
                "package": package,
            }
        )

    add(
        "datasheet",
        f"{WROOM} · Espressif v2.1 Fig. 13",
        "https://documentation.espressif.com/esp32-wroom-32e_esp32-wroom-32ue_datasheet_en.pdf#page=43",
        f"天线区长 {layout_rules.ANTENNA_LENGTH} mm，端部到 1、38 脚中心 {layout_rules.END_TO_PAD} mm。仅适用此模组，不套用外置天线型号。",
        WROOM,
        WROOM_PACKAGE,
    )
    add(
        "guide",
        f"{WROOM} · Espressif PCB Layout Design",
        "https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32/pcb-layout-design.html#placement-of-esp32-modules-on-base-board",
        "优先让模组 PCB 天线伸出底板，馈点靠近板边。ALECE 尚不验收板内净空替代方案。",
        WROOM,
        WROOM_PACKAGE,
    )
    for model, core in board_modules.CORES.items():
        add("guide", model, core.url, core.notes(), model, "-")
    add(
        "drawing",
        "SparkFun WM8960 BOB-21250 v1.0 J4/J5",
        "https://cdn.sparkfun.com/assets/d/5/f/c/f/Stereo_Audio_Codec_Breakout_WM8960_v10_Schematic.pdf",
        "核对数字与模拟供电、耳机 OUT3 参考及板载振荡器。",
        "BOB-21250",
    )
    for sku, accessory in board_modules.ACCESSORIES.items():
        add(
            "guide",
            sku + " · " + accessory.name,
            accessory.url,
            accessory.description(),
            sku,
        )
    for model, spec in som_catalog.CATALOG.items():
        add(
            "datasheet",
            f"Espressif · {model} v{spec.revision}",
            spec.url,
            spec.notes(),
            model,
            spec.package,
        )
    for mpn, title, url, note in (
        (
            "RP2040",
            "Raspberry Pi · RP2040",
            "https://datasheets.raspberrypi.com/rp2040/rp2040-datasheet.pdf",
            "裸芯片不是开发板。检查外部 Flash、供电、时钟与 USB 外围。",
        ),
        (
            "NRF52840-QIAA-F-R7",
            "Nordic · nRF52840 Ordering information",
            "https://docs.nordicsemi.com/r/bundle/ps_nrf52840/page/ordering_info.html",
            "QIAA 的 AA-F 版本，7 英寸卷带，按 aQFN73 引脚图复核，不能套用 QFAA。",
        ),
    ):
        add(
            "datasheet",
            title,
            url,
            note,
            mpn,
            component_preferences.SUPPLIER[component_preferences.CODES[mpn]][1],
        )
    for mpn, ref in REFERENCES.items():
        notes = ref.facts
        if ref.adc:
            channels, bits, rate = ref.adc
            notes = (
                f"{channels} 路同步，标称 {bits} 位，每路最高 {rate:,} 次/秒。" + notes
            )
        add("datasheet", f"{mpn} · {ref.location}", ref.pdf, notes, mpn, ref.package)
    for (_, mpn), drawing in board_rules.DRAWINGS.items():
        add(
            "drawing",
            f"{mpn} · LCSC",
            drawing["source"],
            f"封装图纸：{drawing['count']} 个焊盘。检查孔径、引脚与节距。",
            mpn,
        )
    add(
        "datasheet",
        "ADI · MAX98357A",
        "https://www.analog.com/en/products/max98357a.html",
        "桥接扬声器功放，不可用作共地耳机 DAC，不能把负输出接地。",
        "MAX98357AETE+T",
        "TQFN-16-EP(3x3)",
    )
    add(
        "datasheet",
        "TI · PCM5102A",
        "https://www.ti.com/product/PCM5102A",
        "线级输出，负载至少 1 kΩ。普通低阻耳机需要另加耳放。",
    )
    api = "https://prodocs.lceda.cn/cn/api/reference/pro-api."
    add(
        "eda",
        "嘉立创 EDA · lib_Device.searchByProperties",
        api + "lib_device.searchbyproperties.html",
        "器件库按立创编号命中时可能不复核其他属性。另核型号、封装、符号引脚与焊盘。",
    )
    add(
        "eda",
        "嘉立创 EDA · PCB_Document.save",
        api + "pcb_document.save.html",
        "保存返回 true 不保证文件已更新；核查实际落盘结果。",
    )
    page, date = board_rules.JLC["source"].split(" · ")
    add(
        "process",
        f"嘉立创 PCB · {date}",
        page,
        "本地工艺检查仅覆盖特定双层 FR4 配置，下单前需按实际工艺重新核对。",
    )
    return cards


def known(mpn, code):
    """Reserve both sides of a known identity against competing suggestions."""
    return mpn in REFERENCES or mpn in CODES or code in CODES.values()


def wiring_notes(library, rows):
    """Never apply a package-specific limit by family name or catalog number alone."""
    notes = []
    evidence = {
        r["part"]["code"]: r.get("reference") or {} for r in rows if r.get("part")
    }
    for doc in documents():
        if not doc["mpn"]:
            continue
        for code, live in library.items():
            if live["mpn"].upper() != doc["mpn"] or (
                doc["code"] and code != doc["code"]
            ):
                continue
            check = evidence.get(code, {})
            if doc["package"] and doc["package"] != live["package"]:
                continue
            if check.get("conflict") or check.get("differences"):
                continue
            notes.append({"code": code, "source": doc["title"], "notes": doc["notes"]})
    return notes
