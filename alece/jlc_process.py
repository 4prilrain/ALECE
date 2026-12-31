"""Process-specific allowances. Never use fabrication tolerances to accept changed CAD."""

import json
import math

from . import jlc_specs, layout_rules
from .circuit import require

PCB_SOURCE = jlc_specs.SOURCE
RESIN_SOURCE = "https://www.jlc-3dp.cn/processParam"
PROFILE = jlc_specs.PCB
# JLC 3DP, unpainted and without warpage. Simple moving parts are printed separately.
RESIN = {
    "source": RESIN_SOURCE,
    "process": "光敏树脂，分件打印，未喷涂",
    "nominal_wall_mm": 2.0,
    "min_assembly_mm": 0.2,
    "motion_reference_mm": 0.5,
    "hole_diameter_pm_mm": 0.3,
    "up_to_100_pm_mm": 0.2,
    "over_100_pm_ratio": 0.003,
}
SHAFT_MM = 3.0
KEY_FLANGE_MM = 1.0
PRINTED_HOLE_MM = (
    math.ceil(
        10 * (SHAFT_MM + RESIN["hole_diameter_pm_mm"] + 2 * RESIN["min_assembly_mm"])
    )
    / 10
)
POST_OUTER_MM = round(PRINTED_HOLE_MM + 2 * 1.5, 4)


def post_clearance(placed, mounts, size, vias=()):
    """Reserve supports and insulating shims on the actual mounting axes."""
    radius = POST_OUTER_MM / 2
    gap = RESIN["min_assembly_mm"]
    distances = []
    for mount in mounts:
        u, v = mount["x"] * 0.0254, mount["y"] * 0.0254
        require(
            min(u, v, size[0] - u, size[1] - v) >= radius + gap, "支柱或垫片紧靠板边"
        )
        for row in placed:
            for pad in row["geometry"]:
                x, y, a, b = layout_rules._bounds(pad)
                distances.append(
                    math.hypot(max(0, abs(x - u) - a), max(0, abs(y - v) - b)) - radius
                )
        for via in vias:
            distances.append(
                math.dist((via["x"] * 0.0254, via["y"] * 0.0254), (u, v))
                - via["diameter"] * 0.0254 / 2
                - radius
            )
    require(
        distances and all(math.isfinite(d) and d >= gap for d in distances),
        "焊盘或过孔与外壳支柱、垫片的净距不足",
    )
    return {
        "post_outer_mm": POST_OUTER_MM,
        "post_clearance_mm": round(min(distances), 4),
    }


def stack_thickness(obs, nominal):
    """Compare nominal CAD dimensions. Never absorb changes into fab tolerance."""
    stack = obs["stack"]
    layers = stack["layers"]
    actual = stack["totalThickness"] * 0.0254
    copper = [l for l in layers if l["kind"] == "copper"]
    require(
        type(nominal) in (int, float)
        and nominal in jlc_specs.SYSTEM_THICKNESS_MM
        and stack["unit"] == "mil"
        and obs["enabled"] == [1, 2]
        and [l["material"] for l in layers if l["kind"] == "dielectric"] == ["FR4"]
        and [(l["layerId"], l["layerType"]) for l in copper]
        == [(1, "TOP"), (2, "BOTTOM")]
        and all(math.isfinite(l["thickness"]) and l["thickness"] >= 0 for l in layers)
        and all(abs(l["thickness"] * 0.0254 - 0.035) < 0.0001 for l in copper)
        and abs(sum(l["thickness"] for l in layers) * 0.0254 - actual) < 0.001
        and abs(actual - nominal) < 0.001,
        "尚未核对该叠层或板厚适用的嘉立创工艺",
    )
    return actual


def layer_table(stack):
    """LCEDA serializes layer thicknesses to 0.001 mil on save."""
    layers = stack["layers"]
    result = {}
    for row in layers:
        key = row["layerId"]
        require(
            type(key) is int
            and key not in result
            and row["kind"] in ("copper", "dielectric", "other"),
            "铜层或介质编号重复或无效",
        )
        result[key] = {
            "type": row["layerType"],
            "thickness_mil": round(row["thickness"], 3),
            "material": row["material"],
            "order": row["zIndex"],
        }
    return result


def native_stack(project, drawing, obs, nominal):
    """Compare placement, persisted .epcb2 and independent readback layer by layer."""
    for measured in (drawing, obs):
        stack_thickness(measured, nominal)
    expected = layer_table(obs["stack"])
    require(expected == layer_table(drawing["stack"]), "独立重开后 PCB 叠层已改变")
    (board,) = project.rglob("*.epcb2")
    actual = persisted_stack(board.read_text("utf-8-sig"), obs["identity"]["pcb"])
    require(actual == expected, "原生文件与重开的介质、铜层或厚度不符")
    return [
        dict(layer=key, **row)
        for key, row in sorted(expected.items(), key=lambda pair: pair[1]["order"])
    ]


def persisted_stack(text, pcb=None):
    from .eda.native_pcb import documents, rows

    docs, body = documents(text)
    require(pcb is None or ("PCB", pcb) in docs, "叠层来源与 PCB 身份不符")
    actual = {}
    for key, row in rows(body, "LAYER_PHYS"):
        kind, layer = json.loads(key)
        require(
            kind == "LAYER_PHYS"
            and type(layer) is int
            and layer not in actual
            and type(row["thickness"]) in (int, float)
            and math.isfinite(row["thickness"])
            and row["thickness"] >= 0,
            "原生文件的叠层记录无法核对",
        )
        actual[layer] = {
            "type": body["LAYER", json.dumps(["LAYER", layer], separators=(",", ":"))][
                1
            ]["layerType"],
            "thickness_mil": row["thickness"],
            "material": row["material"],
            "order": row["zIndex"],
        }
    return actual


def pcb_process(size, obs, *, nominal=1.6):
    """Use the readback layer stack, mount diameters and full trace widths."""
    actual = stack_thickness(obs, nominal)
    clear = layout_rules.check_clearance(obs["placed"], obs["mounts"], size)
    edges = []
    w, h = size

    def measure(x, y, diameter):
        require(
            all(math.isfinite(t) for t in (x, y, diameter)) and diameter > 0,
            "铜图形尺寸异常",
        )
        u, v = x * 0.0254, y * 0.0254
        edges.append(min(u, v, w - u, h - v) - diameter * 0.0254 / 2)

    widths = []
    for line in obs["copper"]["lines"]:
        require(
            line["layer"] in (1, 2)
            and line["lineWidth"] * 0.0254 >= PROFILE["min_trace_mm"],
            "线宽或所在铜层不符合嘉立创双面板工艺",
        )
        widths.append(line["lineWidth"] * 0.0254)
        for end in ("start", "end"):
            measure(line[end + "X"], line[end + "Y"], line["lineWidth"])
    drills = []
    for via in obs["copper"]["vias"]:
        inner, outer = (via[k] * 0.0254 for k in ("holeDiameter", "diameter"))
        require(
            via["viaType"] == 0
            and inner >= PROFILE["min_via_drill_mm"]
            and outer >= PROFILE["min_via_outer_mm"]
            and outer - inner >= PROFILE["min_via_difference_mm"],
            "过孔孔径或外径不足，无法核对嘉立创双面板工艺",
        )
        drills.append((inner, outer, outer - inner))
        measure(via["x"], via["y"], via["diameter"])
    require(
        widths and min(edges) >= PROFILE["min_edge_mm"],
        "走线缺失或铜距普锣板边小于 0.2 mm",
    )
    holes = [m["hole"][1] * 0.0254 for m in obs["mounts"]]
    nominal = round(actual, 2)
    delta = nominal * PROFILE["thickness_pm_ratio"]
    return {
        **PROFILE,
        "stack_mm": actual,
        "nominal_mm": nominal,
        "thickness_range_mm": [round(nominal - delta, 4), round(nominal + delta, 4)],
        "mount_min_diameter_mm": round(min(holes) - PROFILE["npth_diameter_pm_mm"], 5),
        "trace_via_edge_mm": round(min(edges), 5),
        "trace_width_mm": round(min(widths), 6),
        "via_minima_mm": dict(
            zip(
                ("drill", "outer", "difference"),
                [round(min(v), 6) for v in zip(*drills)],
                strict=True,
            )
        )
        if drills
        else {},
        **clear,
    }


def resin_plan(pcb):
    # These dimensions are ALECE design choices derived from JLC process limits.
    # 3 mm is a shaft gauge, not a verified fastener or a hole positioning tolerance.
    require(pcb["mount_min_diameter_mm"] > SHAFT_MM, "安装孔最小直径不满足直杆通道")
    return {
        "pcb": pcb,
        "resin": dict(RESIN),
        "shaft_mm": SHAFT_MM,
        "printed_hole_mm": PRINTED_HOLE_MM,
        "post_outer_mm": POST_OUTER_MM,
        "pcb_side_gap_mm": 0.7,
        "key_side_gap_mm": 0.6,
        "flange_mm": KEY_FLANGE_MM,
        "flange_thickness_mm": 1.0,
        "flange_gap_mm": 0.5,
        "wall_mm": RESIN["nominal_wall_mm"],
    }


def validate_resin(plan, measurements, case_mm, *, legacy_layout=False):
    """Check dimensions read from generated solids, independently of nominal fit."""
    expected = PROFILE
    if legacy_layout and not (
        {
            "npth_copper_mm",
            "min_trace_mm",
            "min_via_drill_mm",
            "min_via_outer_mm",
            "min_via_difference_mm",
        }
        & plan["pcb"].keys()
    ):
        # Early layout 10 saved just the mechanical profile. Never fabricate
        # copper measurements or substitute them for a manufacturing check.
        expected = {
            key: PROFILE[key]
            for key in (
                "source",
                "process",
                "outline_pm_mm",
                "min_edge_mm",
                "npth_diameter_pm_mm",
                "thickness_pm_ratio",
            )
        }
    require(
        plan == resin_plan(plan["pcb"])
        and all(plan["pcb"].get(k) == v for k, v in expected.items()),
        "嘉立创工艺参数变化",
    )

    def close(actual, expected):
        return math.isclose(actual, expected, abs_tol=0.0001)

    opening = measurements["printed_hole_mm"]
    wall = measurements["wall_mm"]
    gap = measurements["pcb_side_gap_mm"]
    side = measurements["key_side_gap_mm"]
    shoulder = measurements["flange_mm"]
    keys = measurements["key_count"]
    require(
        close(wall, plan["wall_mm"])
        and close(opening, plan["printed_hole_mm"])
        and close(measurements["post_outer_mm"], plan["post_outer_mm"])
        and close(gap, plan["pcb_side_gap_mm"])
        and (
            not keys
            or (
                close(side, plan["key_side_gap_mm"])
                and close(shoulder, plan["flange_mm"])
                and close(measurements["flange_gap_mm"], plan["flange_gap_mm"])
            )
        ),
        "外壳实测与所选嘉立创打印参数不符",
    )
    # A diameter tolerance is divided between two sides for a centred fit.
    # Account for both mating sizes. Position errors and warpage are not covered.
    low_hole = opening - RESIN["hole_diameter_pm_mm"]
    hole_gap = (low_hole - plan["shaft_mm"]) / 2
    allowance = (RESIN["hole_diameter_pm_mm"] + RESIN["up_to_100_pm_mm"]) / 2
    moving = side - allowance if keys else None
    lip = shoulder - side - allowance if keys else None
    dimensions = [
        RESIN["up_to_100_pm_mm"] if v <= 100 else v * RESIN["over_100_pm_ratio"]
        for v in case_mm
    ]
    panel_gap = gap - (PROFILE["outline_pm_mm"] + max(dimensions[:2])) / 2
    require(
        min(hole_gap, panel_gap) >= RESIN["min_assembly_mm"] - 1e-6
        and (
            not keys
            or (
                moving >= RESIN["min_assembly_mm"]
                and lip > 0
                and side >= RESIN["motion_reference_mm"]
                and measurements["flange_gap_mm"] >= RESIN["min_assembly_mm"]
            )
        ),
        "按嘉立创树脂件和电路板尺寸偏差估算，装配余量不足",
    )
    return {
        "pcb": plan["pcb"],
        "resin": dict(RESIN),
        "measured_mm": measurements,
        "case_pm_mm": [round(v, 5) for v in dimensions],
        "centered_min_mm": {
            "pcb_side": round(panel_gap, 5),
            "shaft_side": round(hole_gap, 5),
            **(
                {"key_side": round(moving, 5), "retention": round(lip, 5)}
                if keys
                else {}
            ),
        },
        "position_verified": False,
        "physical_fit_verified": False,
    }
