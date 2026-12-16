"""A first, editable placement, in mm from the lower left. No copper routing."""


def place_station(design):
    # USB faces the bottom edge; keep SWD, UART and the I2C cable accessible.
    positions = {
        "J1": [10, 3.9, 0],
        "R1": [7, 9, 180],
        "R2": [13, 9, 0],
        "U2": [10, 14, 0],
        "C1": [9.75, 10.9, 0],
        "C2": [9.75, 17.1, 0],
        "K1": [8, 23.5, 0],
        "J2": [10, 32, 0],
        "J4": [26, 32, 0],
        "J3": [39, 32, 0],
        "U1": [26, 18.5, 0],
        # VDD24/36/48, bulk, the VDDA pair, VBAT, then reset.
        "C3": [32.6, 21.25, 0],
        "C4": [23.95, 25, 0],
        "C5": [19.45, 15.75, 180],
        "C6": [19.45, 13.6, 180],
        "C7": [28.2, 12, 0],
        "C8": [28.2, 9.9, 0],
        "C9": [22.1, 12, 180],
        "C10": [25.15, 12, 180],
        "R3": [19.45, 18, 180],
        "R4": [32.6, 18.4, 0],
        "R5": [38, 26, 0],
        "R6": [41, 26, 0],
    }
    # Native designators: upright, outside the compact groups of passives.
    labels = {
        "J1": (3, 6.5),
        "R1": (4, 8.65),
        "R2": (14.9, 8.65),
        "U2": (12.4, 13.65),
        "C1": (11.7, 10.55),
        "C2": (11.7, 16.75),
        "U1": (21.2, 24.65),
        "R3": (16.1, 17.65),
        "C5": (16.1, 15.4),
        "C6": (16.1, 13.25),
        "C9": (21.5, 10.2),
        "C10": (24.2, 10.2),
        "C7": (30.1, 11.65),
        "C8": (30.1, 9.55),
        "R4": (34.5, 18.05),
        "C3": (34.5, 20.9),
        "C4": (23.25, 26.3),
        "K1": (4, 26.0),
        "J2": (3.6, 34.0),
        "J4": (22.2, 34.0),
        "J3": (33.9, 34.0),
        "R5": (37.3, 27.1),
        "R6": (40.3, 27.1),
    }
    for part in design["parts"]:
        part["pcb_mm"] = positions[part["ref"]]
        part["label_mm"] = list(labels[part["ref"]])
    design.update(
        module="station-core/3",
        scope="station_layout",
        board_mm=[46, 36],
        copper_layers=4,
    )
    return design
