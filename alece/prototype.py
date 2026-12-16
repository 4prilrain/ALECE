"""Station prototype constraints; proposed modules remain external to both boards."""

from itertools import combinations
from math import dist, hypot

from .host_verify import check
from .station_verify import HALF

# The board is routed in a later milestone. Names here specify intent, not copper.
PROFILE = "JLC04161H-7628"
LAYERS = (
    (1, 35, None, None),
    (361, 210.4, "PP", 4.4),
    (15, 15.2, None, None),
    (362, 1065, "FR4", 4.6),
    (16, 15.2, None, None),
    (363, 210.4, "PP", 4.4),
    (2, 35, None, None),
)
# role: product, model, default address, per-line pull-up, internal reservation (not a measured peak)
KITS = {
    "显示屏": (4440, "0.91″ OLED 128×32", 0x3C, None, 40),
    "环境传感器": (2857, "SHT31-D", 0x44, 10000, 10),
    "光照传感器": (4681, "BH1750", 0x23, 10000, 5),
}
# Product-page envelopes are not drilling templates; see the separate QT fabrication prints.
ENVELOPES = {4440: [35, 20, 4], 2857: [12.7, 18, 2.6], 4681: [25.3, 17.7, 4.5]}
HOST = ("VCC_3V3", "GND", "I2C_SCL", "I2C_SDA")
QT = ("GND", "VCC_3V3", "I2C_SDA", "I2C_SCL")


def select_modules(bus):
    check(
        {"显示屏", "环境传感器"} <= {p["role"] for p in bus["ports"]},
        "此原型需显示屏和温湿度传感器。",
    )
    modules = []
    conductance = 1 / 4700
    for i, p in enumerate(bus["ports"], 2):
        role = p["role"]
        pid, model, address, pullup, reserve = KITS[role]
        check(
            p["address"] == address and p["mv"] == 3300,
            f"{role}：原型仅支持 3.3 V、默认 7 位地址 0x{address:02X}。",
        )
        check(
            p["peak_ma"] >= reserve,
            f"{role}：原型设计至少预留 {reserve} mA，实物峰值仍待验证。",
        )
        if pullup:
            conductance += 1 / pullup
        modules.append(
            {
                "role": role,
                "connector": f"J{i}",
                "model": model,
                "listed_size_mm": ENVELOPES[pid].copy(),
                "adafruit_id": pid,
                "address": address,
                "allocated_ma": p["peak_ma"],
                "pullup_ohm": pullup,
            }
        )
    return {
        "modules": modules,
        "host_connector": "J3",
        "fanout_input": "J1",
        "adapter": [
            {"header": i, "net": net, "qt": QT.index(net) + 1}
            for i, net in enumerate(HOST, 1)
        ],
        "known_parallel_ohm": round(1 / conductance, 1),
        "measured": False,
    }


def check_clearance(holes, parts, size):
    # A 4.4 mm screw-head envelope is a project constraint, not a fab tolerance.
    width, height = size
    for name, (x, y) in holes.items():
        check(min(x, y, width - x, height - y) >= 2.2, f"{name} 安装空间越过板边。")
        for ref, (u, v, angle) in parts.items():
            a, b = HALF.get(ref, (1.25, 0.65))
            check(
                angle in (0, 180)
                and hypot(max(abs(x - u) - a, 0), max(abs(y - v) - b, 0)) >= 2.2,
                f"{name} 与 {ref} 安装范围冲突。",
            )
    for a, b in combinations(holes.values(), 2):
        check(dist(a, b) >= 4.4, "安装孔相互干涉。")


def prototype(design, bus):
    holes = {"H1": [2.7, 3], "H2": [43.3, 3], "H3": [2.7, 27.8], "H4": [43.3, 27.8]}
    parts = {p["ref"]: p for p in design["parts"]}
    # Clear the upper screw heads. Keep the fanout and host pinouts intact.
    parts["K1"]["label_mm"] = [6, 26]
    for ref in ("R5", "R6"):
        parts[ref]["pcb_mm"][0] -= 2
        parts[ref]["label_mm"][0] -= 2
    check_clearance(
        holes, {ref: p["pcb_mm"] for ref, p in parts.items()}, design["board_mm"]
    )
    design.update(
        module="station-core/4",
        prototype={
            "stack_id": PROFILE,
            "nominal_mm": 1.6,
            "layers": [
                {"layer": n, "um": um, "material": mat, "dk_assumed": dk}
                for n, um, mat, dk in LAYERS
            ],
            "inner_intent": ["GND", "VCC_3V3"],
            "mounts_mm": holes,
            "npth_mm": 2.4,
            "head_diameter_mm": 4.4,
            "external": select_modules(bus),
        },
    )
    return design


def assembly(design):
    proto = design["prototype"]
    bus = proto["external"]
    lines = [
        "# 环境站 · 装配预检单",
        "",
        (
            "**布线草案，禁止投产。** "
            if "routing" in design
            else "**未布线，禁止投产。** "
        )
        + "下列外设为候选模块，不在主板贴片清单中。",
        "",
        f"主板 {design['board_mm'][0]} × {design['board_mm'][1]} mm；{proto['stack_id']}，标称 1.6 mm。",
        "铜与介质自上而下（μm）："
        + " / ".join(str(x["um"]) for x in proto["layers"])
        + (
            "。拟铺 L2 地与 L3 3.3 V 配电，连通与制造文件请查重开报告。"
            if "routing" in design
            else "。L2 地与 L3 配电仍是规划，未铺铜。"
        ),
        "四孔 Ø2.4 mm 非金属化；以板框左下为原点，单位 mm，孔心："
        + "、".join(f"{k} ({x}, {y})" for k, (x, y) in proto["mounts_mm"].items())
        + "。",
        "预留 Ø4.4 mm 螺钉头范围。USB-C 朝板下边，插头、壳体和线缆尚未试装。",
        "",
        "## 先核对线序",
        "",
        "主板 J3 → 扩展板 J1 同号连接。**扩展板输出到 STEMMA QT 必须转接，不能同号直连，直连会反接电源。** 断电逐线查通断，确认 1 脚和 3.3 V。",
        "",
        "| 扩展板输出针 | 信号 | QT 针 |",
        "|---:|---|---:|",
    ]
    lines += [f"| {p['header']} | {p['net']} | {p['qt']} |" for p in bus["adapter"]]
    lines += [
        "",
        "## 外设候选（默认地址，非实测）",
        "",
        "| 扩展板输出 | 外设 | 7 位地址 | 预留 | 每线标称上拉 | 商品页尺寸 mm |",
        "|---|---|---|---:|---|---|",
    ]
    for p in bus["modules"]:
        pull = str(p["pullup_ohm"]) + " Ω" if p["pullup_ohm"] else "待核对"
        pid = p["adafruit_id"]
        lines.append(
            f"| {p['connector']} | [{p['model']} · #{pid}](https://www.adafruit.com/product/{pid}) | 0x{p['address']:02X} | {p['allocated_ma']} mA | {pull} | {' × '.join(map(str, p['listed_size_mm']))} |"
        )
    lines += [
        "",
        f"主控与外设合计预留 {design['budget']['allocated_ma']} mA / 200 mA。不是实测峰值，本预算要求禁用 SHT31-D 加热器。",
        f"仅并计主板每线 4.7 kΩ 和已知模块上拉，每线约 {bus['known_parallel_ohm']} Ω；未计 OLED 与电平转换影响，不能据此判定总线合格。",
        "商品页尺寸仅用于初筛。OLED 和 SHT31-D 均有不同修订版，均不得直接用于开孔。",
        "待确认：实际模块版本和尺寸、全亮峰值、线缆及并联上拉、总线上升时间、传感器通风和避光布局、制造订单层叠。",
        "",
    ]
    return "\n".join(lines)
