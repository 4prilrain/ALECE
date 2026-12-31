"""ALECE's local source cards. Library codes are lookup keys, not live results."""

from . import (
    board_modules,
    board_rules,
    component_preferences,
    controllers,
    jlc_placement,
    jlc_process,
    jlc_smt,
    jlc_specs,
    layout_rules,
    measurement,
    regulators,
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

# Fixed regulators already have a single code, package and physical pin map
# in the signal-part locks. Include them in document lookup without assigning
# either side of the same pair to two different catalog owners.
DOCUMENT_CODES = CODES | {
    model: rule.identity[1] for model, rule in regulators.CATALOG.items()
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
                "code": DOCUMENT_CODES.get(mpn) or component_preferences.CODES.get(mpn),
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
    for rule in regulators.CATALOG.values():
        add(
            "datasheet",
            rule.source,
            rule.url,
            f"{rule.model} 物理脚依次为 {', '.join(rule.roles)}。"
            f"{rule.limits()}"
            f"参考热阻 {rule.theta_ja} °C/W，复核实际散热铜、负载与温升。"
            f"输出端至少 1 µF 陶瓷电容，有效容量须大于 {rule.min_effective_uf:g} µF。",
            rule.model,
            rule.identity[2],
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
        f"嘉立创 PCB 制造工艺 · {jlc_specs.PCB_REVIEWED}",
        page,
        "双面 FR4，1 oz。普锣外形 ±0.2 mm，铜到板边至少 0.2 mm。板厚从 1.0 mm 起公差 ±10%。"
        f"最小线宽 {jlc_specs.PCB['min_trace_mm']:.2f} mm，最小线距 {jlc_specs.MIN_LINE_GAP_MM:.2f} mm。"
        f"成品线宽公差 ±{jlc_specs.TRACE_WIDTH_PM_RATIO:.0%}，不能用于放宽设计下限或判断电气连接。"
        "钻孔按插件孔、过孔和无铜孔分别检查。阻焊桥按铜焊盘间距评估，"
        f"绿、红、黄、蓝、紫色至少 {jlc_specs.MASK_BRIDGE_GAP_MM:.2f} mm，"
        f"黑、白色至少 {jlc_specs.BLACK_WHITE_GAP_MM:.2f} mm。另核对实际开窗与工厂调整稿。",
    )
    g = jlc_specs.DUAL_LAYER_GUIDE
    add(
        "process",
        f"嘉立创过孔盖油与塞孔 · {jlc_specs.PCB_REVIEWED}",
        jlc_specs.VIA_SOURCE,
        f"过孔盖油时孔径尽量不超过 {g['tent_preferred_mm']} mm，超过 {g['tent_max_mm']} mm 不保证覆盖。"
        "塞油墨需过孔双面盖油。用 Gerber 申请时提供圈孔图和孔径备注，确认生产稿。"
        "过孔不能代替插件孔，盖油不保证孔内填实。",
    )
    add(
        "process",
        f"嘉立创通用制造要求与双面板工艺 · {jlc_specs.PCB_REVIEWED}",
        jlc_specs.PRODUCTION_SOURCE,
        f"双面板线宽、线隙通用要求 {jlc_specs.ROUTING_GUIDE['width']}/{jlc_specs.ROUTING_GUIDE['line']} mm，"
        f"极限 {jlc_specs.PCB['min_trace_mm']:.2f}/{jlc_specs.MIN_LINE_GAP_MM:.2f} mm。"
        f"焊盘边到异网走线边至少 {jlc_specs.ROUTING_GUIDE['pad_line']} mm。"
        f"通用指引的过孔内外径 {g['via_drill_mm']}/{g['via_outer_mm']} mm，孔边距 {g['via_gap_mm']} mm。"
        f"普锣铜到板边按通用要求至少 {g['cnc_edge_mm']} mm。"
        f"双面板常规过孔盖油，孔内不塞油。开窗过孔、盘中孔和距开窗焊盘不足 {g['ink_land_gap_mm']} mm 的过孔不能按普通塞油处理。"
        "与工艺能力表不同的项目须结合订单选项和生产稿向厂方确认。",
    )
    add(
        "process",
        f"嘉立创金属化槽孔与焊环 · {jlc_specs.PCB_REVIEWED}",
        jlc_specs.SLOT_SOURCE,
        f"工艺能力表建议槽长为槽宽的 {g['slot_ratio']} 倍以上，钻孔指引推荐 {g['slot_optimum']} 倍以上。"
        f"有铜槽工艺能力下限为 {jlc_specs.DRILLS['slot_width']} mm，槽孔指引列出的最小钻刀为 {g['slot_tool_mm']} mm。"
        f"槽孔焊环建议大于 {g['slot_ring_preferred_mm']} mm，尤其注意长槽和喷锡风险。"
        "核对器件插脚、焊环和沉金方案。",
    )
    add(
        "process",
        f"嘉立创阻焊开窗与生产稿 · {jlc_specs.PCB_REVIEWED}",
        jlc_specs.MASK_SOURCE,
        "2025 年 6 月起单、双面板新单采用 LDI，开窗与焊盘等大。返单沿用原生产资料。"
        "阻焊层与钢网锡膏层用途不同。焊环不足时厂方可能优先加大焊环，须确认阻焊桥和生产稿。",
    )
    add(
        "process",
        f"嘉立创 PCB 常规丝印工艺 · {jlc_specs.SILK['checked']}",
        jlc_specs.SILK["source"],
        f"常规正字笔画至少 {jlc_specs.SILK['stroke_mm']} mm，字高至少 {jlc_specs.SILK['height_mm']:g} mm。"
        f"按加工能力表，字符与露铜焊盘间隙至少 {jlc_specs.SILK['land_gap_mm']} mm。"
        "高精字符和镂空字符需按各自工艺核对。",
    )
    add(
        "process",
        f"嘉立创 SMT 贴片工艺 · {jlc_specs.PCB_REVIEWED}",
        jlc_smt.TYPE_SOURCE,
        "经济型只能单面焊接。标准型可单面或双面焊接，须核对生产拼板工艺边和 MARK 光点。"
        "成品单板、生产拼板和工厂贴装审核分别确认。",
    )
    add(
        "process",
        f"嘉立创 SMT 双面板尺寸与板厚 · {jlc_specs.PCB_REVIEWED}",
        jlc_smt.RANGE_SOURCE,
        "经济型双面板按板厚、尺寸及器件限制核对。加工能力总表与双面板说明的经济型长边上限有差异，"
        "超出共同范围须先请嘉立创确认。标准型另核加工尺寸。推荐拼板尺寸随板厚变化。",
    )
    add(
        "process",
        f"嘉立创生产拼板和工艺边 · {jlc_specs.PCB_REVIEWED}",
        jlc_smt.PANEL_SOURCE,
        "可按条件自拼或由嘉立创拼板。V 割中心线到铜至少 0.4 mm。邮票孔、普锣和 V 割分别核对。"
        "钢网和治具按工厂工程资料确认，避免使用未确认的单板坐标。",
    )
    add(
        "process",
        f"嘉立创光点和定位孔 · {jlc_specs.PCB_REVIEWED}",
        jlc_smt.TOOL_SOURCE,
        f"常规工艺边宽 {jlc_smt.RAIL_MM} mm，光点直径 {jlc_smt.FITTING['fiducial_mm']} mm，"
        f"定位孔直径 {jlc_smt.FITTING['tool_hole_mm']} mm。孔径增大时须加宽并检查悬空位置。",
    )
    add(
        "process",
        f"嘉立创 V 割拼板与光点位置 · {jlc_specs.PCB_REVIEWED}",
        jlc_smt.VCUT_SOURCE,
        f"V 割中心线距铜至少 {jlc_smt.FITTING['v_cut_copper_mm']} mm。"
        f"嘉立创 SMT 光点中心到生产板外边至少 {jlc_smt.FITTING['fiducial_to_edge_mm']} mm。"
        "有器件伸出时需核对工艺边避空。",
    )
    add(
        "process",
        f"嘉立创按拼板参考图出货 · {jlc_specs.PCB_REVIEWED}",
        jlc_smt.DRAWING_SOURCE,
        "按客户参考图拼板时，标准型贴片可能由厂方补加工艺边、光点和定位孔。"
        "需按生产稿确认，不能据此认定单板 Gerber 已含拼板资料。",
    )
    add(
        "process",
        f"嘉立创 3D 打印 · 光敏树脂 · {date}",
        jlc_process.RESIN_SOURCE,
        "未喷涂分件。100 mm 以内尺寸偏差 ±0.2 mm，更大尺寸按 ±0.3% 估算，孔径偏差 ±0.3 mm。"
        "装配还需核对偏心、翘曲和实际紧固件。",
    )
    add(
        "process",
        "嘉立创 SMT · BOM 清单格式规范解读 · 2025-08-04",
        jlc_placement.BOM_SOURCE,
        "建议用完整型号和对应的嘉立创元件编号。同一行最多 200 个位号，"
        "位号单元格含分隔符最长 600 字符，超出则拆行，数量按行重算。",
    )
    add(
        "process",
        "嘉立创 DFM · BOM 与坐标文件格式规范 · 2026-11-09",
        jlc_placement.DFM_SOURCE,
        "BOM 与坐标表同步排除不参与贴装的位号。元件编号须与型号和封装一致。"
        "中心、参考点和 1 号焊盘分别记录。实际方向与极性另查厂方贴片图。",
    )
    add(
        "process",
        "嘉立创 SMT · 坐标文件格式规范解读 · 2025-08-04",
        jlc_placement.CPL_SOURCE,
        "坐标表每行一个位号，逐件通过位号关联 BOM，核对中心、元件所在面和方向。"
        "各轴中心跨度不超过单板相应尺寸。物料匹配、库存、代贴资格与工厂贴片图另行确认。",
    )
    return cards


def known(mpn, code):
    """Reserve both sides of a known identity against competing suggestions."""
    return mpn in REFERENCES or mpn in DOCUMENT_CODES or code in DOCUMENT_CODES.values()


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
