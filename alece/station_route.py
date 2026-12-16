"""Bounded, hand-constrained station routing. Dimensions in mm, widths in mil."""

from itertools import pairwise

from .host_verify import check


def route_station(design):
    parts = {p["ref"]: p for p in design["parts"]}
    check(
        design["module"] == "station-core/4" and design["board_mm"] == [46, 36],
        "只允许已核验的环境站四层原型。",
    )
    # The unrouted layout's label lanes were occupied by new via annuli.
    # Keep the dev11 placement immutable and move only native reference text here.
    labels = {
        "C4": [23.25, 26.95],
        "C1": [12.45, 10.55],
        "C2": [12.45, 16.75],
        "C3": [35.25, 20.9],
        "R3": [15.3, 17.65],
        "R4": [35.35, 18.05],
        "U1": [19.95, 24.65],
        "C9": [21.45, 9.1],
        "C10": [24.1, 9.1],
    }
    for ref, xy in labels.items():
        parts[ref]["label_mm"] = xy
    serial = "J4" in parts
    pins = parts["U1"]["pins"]
    functions = {21: "I2C_SCL", 22: "I2C_SDA", 34: "SWDIO", 37: "SWCLK"}
    if serial:
        functions.update({30: "UART_TX", 31: "UART_RX"})
    check(
        all(pins[str(n)] == net for n, net in functions.items()),
        "此走线方案不支持改绑引脚。",
    )
    lines = []
    vias = []
    g, v, usb = "GND", "VCC_3V3", "VBUS_5V"

    def path(net, width, *points, side=1):
        for a, b in pairwise(points):
            lines.append([net, side, width, *a, *b])

    def drop(net, *points, width=12):
        path(net, width, *points)
        vias.append([net, *points[-1]])

    # USB-C power sink. Separate CC terminations, bottom-side VBUS join.
    for x, sign in [(6.8, -1), (13.2, 1)]:
        end = round(x + sign * 0.55, 2)
        drop(g, (x, 6.37), (x, 7.3), (end, 7.85))
        path(g, 12, (end, 7.85), (end, 9))
    path("CC1", 8, (8.75, 6.37), (8.75, 7.5), (7.75, 8.5), (7.75, 9))
    path("CC2", 8, (11.75, 6.37), (11.75, 7.75), (12.25, 8.25), (12.25, 9))
    for x in [7.6, 12.4]:
        drop(usb, (x, 6.37), (x, 7.55), width=12)
    path(usb, 18, (7.6, 7.55), (9.05, 7.55), (12.4, 7.55), side=2)
    path(usb, 18, (9.05, 7.55), (9.05, 9.7), side=2)
    drop(usb, (9.05, 10.9), (9.05, 9.7), width=18)
    path(
        usb,
        16,
        (9.05, 10.9),
        (9.05, 12.7),
        (9.05, 13.55),
        (9.5, 14),
        (10.5, 14),
        (10.95, 13.55),
        (10.95, 12.7),
    )
    drop(g, (10.45, 10.9), (11.55, 10.9))
    path(g, 12, (10, 12.7), (10, 11.85), (10.45, 11.4), (10.45, 10.9))
    drop(v, (9.05, 15.3), (9.05, 17.1), (7.9, 17.1), width=16)
    drop(g, (10.45, 17.1), (11.6, 17.1), width=16)

    # U1 supply entries: short top-side links to the local capacitors;
    # keep via drills off solderable pads. Shared drops between C5/C6 and C7/C8.
    drop(v, (23.25, 14.25), (23.25, 13.25), (22.8, 12.8), (22.8, 12), (22.8, 10.9))
    drop(g, (21.4, 12), (21.4, 10.9))
    drop(g, (26.75, 14.25), (26.75, 15.8), width=10)
    drop(
        v,
        (27.25, 14.25),
        (27.25, 13.25),
        (27.5, 13),
        (27.5, 12),
        (27.5, 10.95),
        width=10,
    )
    path(v, 12, (27.5, 10.95), (27.5, 9.9))
    drop(g, (28.9, 12), (28.9, 10.95))
    path(g, 12, (28.9, 10.95), (28.9, 9.9))
    drop(g, (30.25, 20.75), (28.65, 20.75), width=10)
    drop(v, (30.25, 21.25), (31.9, 21.25), (31.9, 22.4), width=10)
    drop(g, (33.3, 21.25), (34.4, 21.25))
    drop(g, (23.75, 22.75), (23.75, 21.5), (23.4, 21.15), width=10)
    drop(v, (23.25, 22.75), (23.25, 25), (22.1, 25), width=10)
    drop(g, (24.65, 25), (24.65, 26.15))
    drop(g, (21.75, 16.25), (23.35, 16.25), width=10)
    drop(v, (21.75, 15.75), (20.15, 15.75), (20.15, 14.68), width=10)
    path(v, 12, (20.15, 14.68), (20.15, 13.6))
    drop(g, (18.75, 15.75), (18.75, 14.68))
    path(g, 12, (18.75, 14.68), (18.75, 13.6))

    # Boot pulls and reset, including the reset button and SWD header.
    path("BOOT0", 8, (21.75, 17.75), (20.75, 17.75), (20.5, 18), (20.2, 18))
    drop(g, (18.7, 18), (17.55, 18))
    path("BOOT1", 8, (30.25, 19.25), (31.25, 19.25), (31.85, 18.65), (31.85, 18.4))
    drop(g, (33.35, 18.4), (34.5, 18.4))
    drop(g, (24.45, 12), (24.45, 10.9))
    drop(
        "NRST",
        (26.25, 14.25),
        (26.25, 13.25),
        (25.85, 12.85),
        (25.85, 12),
        (25.85, 10.9),
        width=8,
    )
    path(
        "NRST",
        8,
        (25.85, 10.9),
        (24.45, 9.5),
        (17.2, 9.5),
        (4.75, 21.95),
        (4.75, 23.5),
        side=2,
    )
    path(
        "NRST",
        8,
        (25.85, 10.9),
        (25.85, 17.1),
        (25.18, 17.77),
        (25.18, 22.9),
        (16.08, 32),
        (15.08, 32),
        side=2,
    )

    path("SWCLK", 8, (21.75, 21.25), (20, 21.25), (12.54, 28.71), (12.54, 32))
    drop("SWDIO", (24.25, 22.75), (24.25, 21.95), (24.6, 21.6), (24.6, 21.15), width=8)
    path("SWDIO", 8, (24.6, 21.15), (17.75, 28), (14, 28), (10, 32), side=2)
    if serial:
        path("UART_TX", 8, (26.25, 22.75), (26.25, 30), (26, 30.25), (26, 32))
        drop("UART_RX", (25.75, 22.75), (25.75, 21.15), width=8)
        path("UART_RX", 8, (25.75, 21.15), (28.54, 23.94), (28.54, 32), side=2)
    drop(v, (35.57, 26), (34.55, 26))
    drop(v, (38.57, 26), (37.55, 26))
    drop("I2C_SCL", (30.25, 19.75), (31.99, 19.75), (32.2, 19.54), width=8)
    path(
        "I2C_SCL",
        8,
        (32.2, 19.54),
        (33.95, 19.54),
        (36.43, 22.02),
        (36.43, 24.85),
        side=2,
    )
    drop("I2C_SCL", (36.43, 26), (36.43, 24.85), width=8)
    path("I2C_SCL", 8, (36.43, 26), (36.43, 27.6), (40.27, 31.44), (40.27, 32))
    path(
        "I2C_SDA",
        8,
        (30.25, 20.25),
        (34.7, 20.25),
        (39.43, 24.98),
        (39.43, 26),
        (39.43, 27.6),
        (42.81, 30.98),
        (42.81, 32),
    )
    design.update(
        module="station-core/5",
        routing={
            "planes": [[g, 15], [v, 16]],
            "inset_mm": 0.5,
            "via_mil": [12, 24],
            "vias": vias,
            "lines": lines,
        },
    )
    return design
