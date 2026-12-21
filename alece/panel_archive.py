"""Read-only checks for the original saved panel format. Never a generation driver."""

from . import controllers, panel_controls
from .circuit import require


def verify_layout(card):
    hardware = card.get("hardware")
    require(
        not hardware or controllers.retired(hardware.get("mpn")), "未知的整机布局格式"
    )
    spec = card["product"]
    # The original format did not persist a separate pin allocation in the spec.
    expected = panel_controls.layout(
        spec,
        key_pins=(16, 17, 18, 19, 20, 21, 22, 26, 0, 1, 2, 3)[: len(spec["actions"])],
        pins={"ENC_A": 28, "ENC_B": 13, "PUSH": 12, "PWM": 27, "SDA": 10, "SCL": 11},
    )
    require(expected == card["panel"], "历史面板设计不一致")


def read_controller(panel, cpu, geometry, position, anchor):
    anchor("U1", "1", panel["usb"][0] - 8.89, 1.37)
    usb = [position[0], position[1] - 25.5]
    gpios = {
        p["net"]: int(cpu["labels"][p["number"]][2:])
        for p in geometry
        if p["net"] and cpu["labels"][p["number"]].startswith("GP")
    }
    return usb, gpios
