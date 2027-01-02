"""Station v2: local wiring on the drawing grid; no edits to the electrical BOM."""

from .host_verify import check

V = "VCC_3V3"
G = "GND"
VIN = "VBUS_5V"


def wire_station(design):
    parts = {p["ref"]: p for p in design["parts"]}
    routes = []
    design["sheet"]["circuits"] = routes

    def place(ref, x, y, dx, dy, angle=0):
        parts[ref].update(sch=[x, y], extent=[dx, dy], rotation=angle)

    def connect(net, anchors, paths, flag=None):
        for key in anchors:
            ref, number = key.split(".", 1)
            check(parts[ref]["pins"][number] == net, "局部连线与引脚规划冲突：" + key)
        routes.append({"net": net, "anchors": anchors, "paths": paths, "flag": flag})

    # VIN and EN share the input. GND crosses the EN lead without a junction.
    place("U2", 595, 665, 55, 34)
    place("C1", 470, 650, 33, 22, 90)
    place("C2", 695, 650, 35, 22, 90)
    connect(
        VIN,
        {"C1.1": [470, 670], "U2.1": [545, 675], "U2.3": [545, 655]},
        [
            [545, 675, 470, 675, 470, 670],
            [505, 675, 505, 655, 545, 655],
            [470, 675, 470, 695],
        ],
        [470, 695],
    )
    connect(
        V,
        {"U2.5": [645, 675], "C2.1": [695, 670]},
        [[645, 675, 695, 675, 695, 670], [695, 675, 695, 695]],
        [695, 695],
    )
    connect(
        G,
        {"U2.2": [545, 665], "C1.2": [470, 630], "C2.2": [695, 630]},
        [
            [470, 630, 470, 615, 695, 615, 695, 630],
            [545, 665, 530, 665, 530, 615],
            [595, 615, 595, 610],
        ],
        [595, 610],
    )

    # J1 shield contacts share one physical return rather than four text stubs.
    connect(
        G,
        {f"J1.{i}": [260, 540 + 10 * i] for i in range(1, 5)},
        [
            [260, 580, 315, 580, 315, 530],
            [260, 570, 315, 570],
            [260, 560, 315, 560],
            [260, 550, 315, 550],
        ],
        [315, 530],
    )
    for r, x in [("R1", 135), ("R2", 315)]:
        connect(
            G,
            {r + ".2": [x + 20, 470]},
            [[x + 20, 470, x + 55, 470, x + 55, 450]],
            [x + 55, 450],
        )

    place("R3", 880, 700, 75, 17)
    place("R4", 1045, 700, 75, 17)
    place("C10", 895, 645, 40, 22, 90)
    place("K1", 985, 645, 45, 30, 90)
    connect(
        "NRST",
        {"C10.1": [895, 665], "K1.A": [985, 675]},
        [[895, 665, 895, 675, 985, 675]],
    )
    connect(
        G,
        {"C10.2": [895, 625], "K1.B": [985, 615]},
        [[895, 625, 895, 615, 985, 615], [940, 615, 940, 610]],
        [940, 610],
    )

    # Parallel capacitors. The rail is created first, then each end-on tap.
    def bank(numbers, xs, y, mid, high, low, top, bottom):
        for i, x in zip(numbers, xs, strict=True):
            place(f"C{i}", x, y, 31, 22, 90)
        for net, pin, tap, rail, end in [
            (V, 1, y + 20, high, top),
            (G, 2, y - 20, low, bottom),
        ]:
            anchors = {
                f"C{i}.{pin}": [x, tap] for i, x in zip(numbers, xs, strict=True)
            }
            if len(xs) == 1:
                paths = [[mid, tap, mid, end]]
            else:
                paths = [[xs[0], tap, xs[0], rail, xs[-1], rail, xs[-1], tap]]
                paths.extend([x, tap, x, rail] for x in xs[1:-1])
                paths.append([mid, rail, mid, end])
            connect(net, anchors, paths, [mid, end])

    bank([3, 4, 5, 6], [100, 180, 260, 340], 255, 220, 280, 225, 285, 220)
    bank([7, 8], [100, 180], 115, 140, 145, 85, 155, 75)
    bank([9], [315], 115, 315, None, None, 155, 75)
    return design
