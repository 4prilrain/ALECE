"""Self-contained read-only handoff. Never insert raw model prose, URLs or paths."""

from base64 import b64encode
from html import escape
from pathlib import Path
from string import Template


def _table(data):
    modes = data["mounting"]
    names = {"surface": "贴片", "through": "插件", "mixed": "混装"}
    refs = {ref: mode for mode, items in modes.items() for ref in items}
    for group in data["materials"]:
        mode = refs[group["refs"][0]]
        parts = ", ".join(group["refs"])
        value = escape(group["value"])
        model = escape(group["model"])
        title = value if value == model else f"{value} <small>{model}</small>"
        yield (
            f'<tr data-type="{mode}"><td>{title}</td><td>{escape(parts)}</td>'
            f"<td>{escape(group['code'])}</td><td>{names[mode]}</td><td>{len(group['refs'])}</td></tr>"
        )


def render(data, run):
    def image(name):
        return "data:image/png;base64," + b64encode((run / name).read_bytes()).decode(
            "ascii"
        )

    modules = data["modules"]
    names = {"显示屏": "屏幕", "环境传感器": "温湿度", "光照传感器": "光照"}
    external = "".join(
        f"<li><span>{names[m['role']]}</span><b>{escape(m['model'])}</b><small>扩展板 {escape(m['connector'])}</small></li>"
        for m in modules
    )
    ref = data["reference"]
    points = []
    for side, label in [("top", "顶层"), ("bottom", "底层")]:
        for net, locations in sorted(ref[side]["sample_mm"].items()):
            for x, y in locations:
                points.append(f"{label} {escape(net)}（{x}, {y} mm）")
    return Template(
        Path(__file__).with_name("assembly_page.html").read_text("utf8")
    ).substitute(
        digest=escape(data["request_sha256"][:8]),
        features="温度、湿度" + ("和光照" if len(modules) == 3 else ""),
        serial="带调试串口" if data["serial"] else "不带调试串口",
        count=data["parts"],
        kinds=len(data["materials"]),
        surface=len(data["mounting"]["surface"]),
        through=len(data["mounting"]["through"]),
        mixed=len(data["mounting"]["mixed"]),
        modules=external,
        current=data["budget"]["allocated_ma"],
        limit=data["budget"]["rail_limit_ma"],
        layout=image("layout.png"),
        schematic=image("schematic.png"),
        rows="".join(_table(data)),
        pads=data["pads"],
        holes=data["round_pth"],
        slots=data["slots"],
        vias=data["vias"],
        concerns="、".join(points) or "本次采样未发现异常",
    )
