"""Pack a controller, its shared support network and peripheral groups in three columns."""

from .active_devices import DEVICES
from .sheet import inside, require

_SUPPORT_BOX = [445, 355, 735, 770]
_SUPPORT_HALF = (65, 22)


def _site(i):
    return 515 + (i % 2) * 150, 720 - 55 * (i // 2)


def fits_support(count):
    dx, dy = _SUPPORT_HALF
    for i in range(count):
        x, y = _site(i)
        if not inside([x - dx, y - dy, x + dx, y + dy], _SUPPORT_BOX, 3):
            return False
    return True


def columns(graph, parts, settings):
    host = graph["controller"]
    sections, texts = [], []
    cfg = settings["controller"]

    def section(box, title, sites):
        title = f"{len(sections) + 1:02}    /    " + title
        sections.append({"title": title, "box": box, "refs": [r for r, _, _ in sites]})
        texts.append([box[0] + 15, box[3] - 24, 11, title])
        for ref, x, y in sites:
            parts[ref]["sch"] = [x, y]

    resources = list(dict.fromkeys(link["resource"] for link in graph["links"]))
    header = f"{host}   /   CONTROLLER   ·   " + " + ".join(resources)
    bias = [(p["ref"], 135 + 200 * i, 400) for i, p in enumerate(graph["bias"])]
    section([35, 355, 435, 770], header, [(host, 235, 580), *bias])
    texts.append([50, 365, 8, "HSI    /    SWD    /    EXTERNAL 3V3    /    BOOT LOW"])
    for ref, _, _ in bias:
        parts[ref].update(extent=[90, 23], lead=70)
    parts[host].update(extent=[180, 145], lead=95)

    # A short trace occupies 65 units each side. Labels below each capacitor name
    # the physical pin that needs it; numbering follows the original graph.
    passive = graph["capacitors"] + graph["pullups"]
    require(fits_support(len(passive)), "旁路或上拉器件越出单页分区。")
    sites = []
    for i, p in enumerate(passive):
        x, y = _site(i)
        sites.append((p["ref"], x, y))
        parts[p["ref"]].update(extent=list(_SUPPORT_HALF), lead=45)
        texts.append(
            [
                x - 45,
                y - 27,
                7,
                "@ " + p.get("anchor", p["a"] if p["a"].endswith("_AL") else "I2C"),
            ]
        )
    section(_SUPPORT_BOX.copy(), "BYPASS & BIAS   /   NOMINAL", sites)

    devices = [c for c in graph["chips"] if c["mode"] != "controller"]
    h = [
        250 if c["mode"] == "spi" else 150 if len(c["pins"]) == 7 else 125
        for c in devices
    ]
    require(sum(h) + 10 * (len(devices) - 1) <= 415, "外设分区超过单页容量。")
    top = 770
    for c, height in zip(devices, h, strict=True):
        ref = c["ref"]
        if c["mode"] == "spi":
            title = f"{ref} / SPI  ·  MCLK 8.192 MHz  / VA {graph['rails_mv'][ref + '_VA'] / 1000:g} V"
            center = top - 135
            parts[ref].update(extent=[185, 103], lead=90)
        else:
            require(c["mode"] == "i2c", "尚未支持此主控接口。")
            title = f"{ref}   /   I2C   ·   0x{c['address']:02X}   /   {DEVICES[c['mpn'].upper()].caption}"
            center = top - 75
            if len(c["pins"]) == 7:
                center = top - 70
                parts[ref].update(extent=[165, 65], lead=105)
            else:
                parts[ref].update(
                    extent=[165, 45], lead=95 if len(c["pins"]) == 6 else 110
                )
        section([745, top - height, 1135, top], title, [(ref, 940, center)])
        top -= height + 10
    notes = ["Input network and supplies are external."]
    if any(c["mode"] == "spi" for c in devices):
        notes.append(f"SPI {cfg['spi_khz']} kHz requested; verify MCLK sync.")
    elif any(c["mode"] == "i2c" for c in devices):
        notes.append(f"I2C {cfg['i2c_khz']} kHz requested; verify rise time.")
    return sections, texts, notes
