"""Domestic JLC FR-4 process data for both imported and generated boards.

Two layers, 1 oz, standard routed edge. Drawing recommendations, file-grid
precision and guaranteed finished dimensions are distinct quantities.
"""

SOURCE = "https://www.jlc.com/portal/vtechnology.html"
CHECKED = "2026-12-24"
# Rechecked the domestic two-layer process. Keep CHECKED on existing
# component-study receipts and preserve their original process date.
PCB_REVIEWED = "2026-12-31"
MIN_LINE_GAP_MM = 0.10
TRACE_WIDTH_PM_RATIO = 0.20
MASK_BRIDGE_GAP_MM = 0.10
BLACK_WHITE_GAP_MM = 0.13
# 国内《PCB 字符设计规范》二、表格与工艺能力表“字符到露铜焊盘间隙”。
# Use the normal positive lettering process, not the optional fine process.
SILK = {
    "source": "https://www.jlc.com/portal/server_guide_10417.html",
    "clearance_source": SOURCE,
    "checked": "2026-12-31",
    "stroke_mm": 0.15,
    "height_mm": 1.0,
    "land_gap_mm": 0.15,
}
# 国内工艺能力表，整体制程及板厚公差，2026-12-29 复查。
# Exclude oversize orders restricted to particular plants and processes.
MIN_BOARD_MM = 3
MAX_BOARD_MM = (670, 600)
SYSTEM_THICKNESS_MM = (1.0, 1.2, 1.6)
SELECTION_POLICY = (
    "同一完整订货型号的规格有差异时，采购身份以立创商城料号为准，"
    "标称值、额定规格、封装和焊盘优先用该料号在立创商城及嘉立创 EDA 专业版系统库的实查结果，制造与装配按嘉立创国内工艺。"
    "保留原厂建议差异。涉及物理脚号、极性或电气极限的冲突须核实，不得猜测或放宽安全限制。"
    "涉及实物生产时，区分嘉立创国内当前工艺能力、设计建议和需要厂方确认的项目。"
    "不同官方资料的适用条件不明时给出差异与核对方法，不自行承诺工厂能做。"
    "过孔不能替代插件孔。不得为了规避加工风险删除功能或擅改系统库封装。"
)
PCB = {
    "source": SOURCE,
    "process": "双面 FR-4，普锣外形",
    "outline_pm_mm": 0.2,
    "min_edge_mm": 0.2,
    "npth_diameter_pm_mm": 0.1,
    "npth_copper_mm": 0.2,
    "min_trace_mm": 0.10,
    "min_via_drill_mm": 0.15,
    "min_via_outer_mm": 0.25,
    "min_via_difference_mm": 0.10,
    "thickness_pm_ratio": 0.1,
}
DRILLS = {
    "hole_gap": 0.20,
    "component_gap": 0.45,
    "slot_width": 0.50,
    "slot_length": 1.0,
    "component_ring": 0.18,
    "preferred_component_ring": 0.25,
}
PTH_DELTA_MM = (-0.08, 0.13)
ROUND_DRILL_MM = 0.15
PREFERRED_PLUG_HOLE_MM = 0.5
PREFERRED_VIA_DRILL_MM = 0.2
PREFERRED_VIA_DIFFERENCE_MM = 0.15
NPTH_SLOT_WIDTH_MM = 1.0

# Domestic production guide, via processing, slot design and solder mask.
# Keep the general guide separate from the two-layer capability table. The
# latter describes the process limit, not the default ordering conditions.
PRODUCTION_SOURCE = "https://www.jlc.com/portal/1/serviceGuide"
VIA_SOURCE = "https://www.jlc.com/portal/server_guide_15544.html"
SLOT_SOURCE = "https://www.jlc.com/portal/server_guide_48279.html"
MASK_SOURCE = "https://www.jlc.com/portal/server_guide_34402.html"
HOLE_GUIDE = {
    "via_drill_mm": 0.30,
    "via_outer_mm": 0.50,
    "via_gap_mm": 0.254,
    "tent_preferred_mm": 0.40,
    "tent_max_mm": 0.50,
    "ink_mm": [0.15, 0.50],
    "cap_mm": [0.15, 0.55],
    "slot_ratio": 2,
    "slot_optimum": 2.5,
    "long_slot_mm": 5,
    "slot_ring_mm": 0.20,
    "slot_ring_preferred_mm": 0.30,
}

# Domestic manufacturing instructions describe a two-layer order with via
# tenting only. Preserve the older /22 diameter-only comparison for replay.
DUAL_LAYER_GUIDE = {
    **HOLE_GUIDE,
    "ink_land_gap_mm": 0.35,
    "slot_tool_mm": 0.65,
    "cnc_edge_mm": 0.30,
}

# 国内服务指引，制造要求「线路制作」。焊盘到异网线路有单列的
# 最小值，不能沿用双面板线宽线隙的极限值。文件按标称尺寸核对。
ROUTING_GUIDE = {
    "width": 0.127,
    "line": 0.127,
    "pad_line": 0.127,
}
