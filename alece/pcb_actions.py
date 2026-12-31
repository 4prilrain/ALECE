"""Read-only control traces for a verified local PCB. No code generation or device I/O."""

from . import layout_rules, system_firmware
from .circuit import require
from .workflow import fingerprint


def desk_actions(decision, manifest, parts):
    """Bind the approved action table to the pads in the closed LCEDA project."""
    spec = decision["spec"]
    panel = manifest.get("panel")
    if (
        not panel
        or not panel["controls"]
        or not layout_rules.system_layout(spec, since=17)
    ):
        return None
    require(
        len(spec["items"]) == len(parts)
        and {p["ref"] for p in spec["items"]} == parts.keys(),
        "操作核对缺少器件",
    )
    for item in spec["items"]:
        native = parts[item["ref"]]
        require(
            native["code"] == item["code"]
            and native["pins"] == item["pins"]
            and native["pad_counts"]
            == {n: item.get("pad_counts", {}).get(n, 1) for n in item["pins"]},
            "操作核对的物理脚与本版 PCB 不符",
        )
    control = {ref for ref, key in panel["reserved"].items() if not key["service"]}
    require(
        len(control) == panel["controls"] == len(spec["control_panel"]["refs"])
        and control == set(spec["control_panel"]["refs"]),
        "操作键与当前板面不一致",
    )
    # These functions only check electrical bindings. They do not start a
    # compiler or require a firmware target. Unsupported boards keep the atlas.
    try:
        pins = system_firmware.bindings(spec)
        keys, high = system_firmware.switch_inputs(spec, pins)
    except ValueError:
        return None
    if set(keys) != control:
        return None
    signals = {row["net"]: pin for pin, row in spec["signals"].items()}
    nets = {gpio: net for net, gpio in pins.items()}
    review = spec["electrical_review"]
    require(len(nets) == len(pins), "操作引脚与网络不唯一")
    inputs = {}
    for ref, gpio in keys.items():
        net = nets[gpio]
        pin = signals[net]
        branch = review.get("series_inputs", {}).get(pin)
        contact = branch["contact_net"] if branch else net
        pads = [n for n, value in parts[ref]["pins"].items() if value == contact]
        require(pads, "当前板面没有该输入的触点")
        inputs[ref] = {
            "contact": contact,
            "pads": pads,
            "series": branch["series"] if branch else None,
            "net": net,
            "pin": pin,
            "active_high": ref in high,
        }
    result = {"inputs": inputs, "physical_verified": False}
    interaction = spec.get("interaction")
    if not interaction or "event_checks" not in interaction:
        return result
    record = decision["system_record"]
    require(
        interaction["description"] == record["description"]
        and fingerprint(interaction["states"]) == fingerprint(record["program"]),
        "本版动作表与原模型复核记录不符",
    )
    lights, states = system_firmware.control_plan(spec, keys, pins)
    behavior = system_firmware.event_mode(spec, states, keys)
    pairs = {key: row["lamp"] for key, row in panel.get("lamp_pairs", {}).items()}
    require(
        lights == review["indicators"]
        and pairs == behavior.get("lamp_pairs", {}) == spec.get("lamp_pairs", {}),
        "按键与指示灯的实接关系发生变化",
    )
    outputs = {}
    for ref, lamp in lights.items():
        row = parts[ref]
        require(row["side"] == 1, "指示灯不在已核实的顶面")
        outputs[ref] = {
            "centre_mm": [round(v * 0.0254, 5) for v in row["at"][:2]],
            "pin": lamp["pin"],
            "net": lamp["net"],
            "series": lamp["series"],
            "active_high": bool(lamp["active_level"]),
        }
    return {
        **result,
        "states": states,
        "outputs": outputs,
        "mode": behavior["event_mode"],
    }
