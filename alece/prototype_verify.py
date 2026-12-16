"""Check LCEDA readback against the vendor cross-section, not the serializer."""

from math import dist, isfinite

from .prototype import check_clearance
from .verify import physical


def _near(value, expected, tolerance):
    return (
        type(value) in (float, int)
        and isfinite(value)
        and abs(value - expected) <= tolerance
    )


def inspect_prototype(design, obs, result):
    proto = design["prototype"]
    findings = []

    def require(condition, source, detail):
        if not condition:
            findings.append({"source": source, "object": detail})

    stack = obs["stack"]
    require(stack["unit"] == "mil", "stack.unit", stack["unit"])
    layers = [row for row in stack["layers"] if row["kind"] != "other"]
    # JLC04161H-7628, including L2/L3 copper separately from the core.
    thickness = [35, 210.4, 15.2, 1065, 15.2, 210.4, 35]
    physical_ids = [1, 361, 15, 362, 16, 363, 2]
    require(
        [r["layerId"] for r in layers] == physical_ids,
        "stack.order",
        "铜层和介质层顺序",
    )
    require(
        proto["stack_id"] == "JLC04161H-7628"
        and proto["nominal_mm"] == 1.6
        and proto["inner_intent"] == ["GND", "VCC_3V3"],
        "stack.intent",
        "目标型号或内层用途",
    )
    require(
        [(l["layer"], l["um"]) for l in proto["layers"]]
        == list(zip(physical_ids, thickness, strict=True)),
        "stack.target",
        "批准的叠层厚度",
    )
    measured = []
    for i, (row, um) in enumerate(zip(layers, thickness)):
        n = row["layerId"]
        require(_near(row["thickness"], um / 25.4, 0.002), "stack.thickness", n)
        measured.append(round(row["thickness"] * 25.4, 2))
        if i % 2:
            material, dk = ("FR4", 4.6) if i == 3 else ("PP", 4.4)
            require(
                row["kind"] == "dielectric"
                and row["material"] == material
                and _near(row["permittivity"], dk, 0.001),
                "stack.dielectric",
                n,
            )
        else:
            require(row["kind"] == "copper", "stack.copper", n)
        if i:
            require(layers[i - 1]["zIndex"] < row["zIndex"], "stack.z", n)
    # LCEDA includes its pair of 0.394 mil solder mask layers, not just the laminate.
    total = stack["totalThickness"]
    require(
        _near(total, sum(thickness) / 25.4 + 0.788, 0.015)
        and _near(total, sum(l["thickness"] for l in stack["layers"]), 0.015),
        "stack.total",
        total,
    )
    pads, _, locations = physical(obs["placed"])
    require(obs["pad_count"] == len(pads) + 4, "mount.count", obs["pad_count"])
    holes = {}
    expected = proto["mounts_mm"]
    require(
        proto["npth_mm"] == 2.4 and proto["head_diameter_mm"] == 4.4,
        "mount.constraints",
        "孔径与螺钉头",
    )
    for p in obs["mounts"]:
        name = p["number"]
        at = [p["x"] * 0.0254, p["y"] * 0.0254]
        require(
            name in expected and name not in holes and dist(at, expected[name]) <= 0.01,
            "mount.xy",
            name,
        )
        holes[name] = at
        require(
            p["plated"] is False
            and p["net"] == ""
            and p["layer"] == 12
            and p["dx"] == p["dy"] == 0,
            "mount.isolation",
            name,
        )
        hole, pad = p["hole"], p["pad"]
        require(
            isinstance(hole, list)
            and len(hole) == 2
            and hole[0] == "ROUND"
            and _near(hole[1], 2.4 / 0.0254, 0.02)
            and isinstance(pad, list)
            and len(pad) == 3
            and pad[0] == "ELLIPSE"
            and all(_near(t, 2.4 / 0.0254, 0.06) for t in pad[1:]),
            "mount.shape",
            name,
        )
    require(
        holes.keys() == expected.keys() == {"H1", "H2", "H3", "H4"},
        "mount.set",
        sorted(holes),
    )
    try:
        check_clearance(holes, locations, design["board_mm"])
    except ValueError as exc:
        require(False, "mount.clearance", str(exc))
    # A straight cable would swap power and ground. Verify the pin mapping using actual pads.
    links = proto["external"]["adapter"]
    target = {1: "GND", 2: "VCC_3V3", 3: "I2C_SDA", 4: "I2C_SCL"}
    require(
        len(links) == 4
        and {r["qt"] for r in links} == set(target)
        and {r["header"] for r in links} == set(target)
        and all(
            pads.get(f"J3.{r['header']}") == r["net"] == target[r["qt"]] for r in links
        ),
        "harness",
        "J3 → 扩展板 → STEMMA QT",
    )
    result["prototype"] = {
        "profile": proto["stack_id"],
        "comparison": "fail" if findings else "pass",
        "read_um": measured,
        "eda_total_mm": round(total * 0.0254, 5),
        "npth_count": len(holes),
        "module_count": len(proto["external"]["modules"]),
        "planes_verified": False,
        "harness_measured": False,
    }
    result["not_verified"].append(
        "板厂订单叠层、安装及 USB 插拔、转接线通断、外设功耗与 I²C 时序"
    )
    if findings:
        result["errors"].extend(findings)
        result["status"] = "fail"
