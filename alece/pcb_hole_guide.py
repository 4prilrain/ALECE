"""Offline, top-view location drawing and domestic JLC drill review for a specific PCB."""

from collections import Counter
from html import escape

from . import jlc_holes, jlc_specs

FILE = "review/钻孔定位.svg"
BLUE = "#175b9b"
RUST = "#b53e11"
TEAL = "#006e61"


def _fmt(value):
    return f"{value:.6f}".rstrip("0").rstrip(".")


def _label(row):
    return row["ref"] + " 封装" if row["ref"] else "布线"


def _faces(row):
    labels = {"GTS": "顶面", "GBS": "底面"}
    return "、".join(labels[k] for k in row["ring_review"]) or "未见相交"


def _dot(x, y, radius, color, width):
    return f'<circle cx="{_fmt(x)}" cy="{_fmt(y)}" r="{_fmt(radius)}" stroke="{color}" stroke-width="{_fmt(width)}" fill="none"/>'


def drawing(manifest):
    """Top view. Centre coordinates are DRL values. Highlight radii are illustrative."""
    report = manifest["hole_process"]
    current = "ink_included" in report
    w, h = manifest["board"]["board_mm"]
    key = escape(manifest["version"][:12])
    size = max(90, w, h)
    u = size / 100
    left = (size - w) / 2
    sx, sy = size + 16 * u, h + 39 * u
    body = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_fmt(sx)} {_fmt(sy)}" width="1392" height="{round(1392 * sy / sx)}" role="img" aria-labelledby="title desc">',
        f'<title id="title">ALECE 钻孔定位 · {key} · 顶视图</title>',
        '<desc id="desc">左下角为原点，右为 X 正方向，上为 Y 正方向。蓝圈为过孔，橙框为待核对过孔，绿色为金属化槽，灰圈为无铜孔。请核对生产稿。</desc>',
        '<rect width="100%" height="100%" fill="#fff"/>',
        f'<g font-family="Microsoft YaHei, sans-serif" fill="#133e39" font-size="{_fmt(1.55 * u)}">',
        f'<text x="{8 * u}" y="{5 * u}" font-size="{_fmt(2.8 * u)}" font-weight="bold">钻孔定位　/　顶面朝上</text>',
        f'<text text-anchor="end" x="{108 * u}" y="{5 * u}">ALECE　{key}</text>',
        f'<text x="{8 * u}" y="{9 * u}">{_fmt(w)} × {_fmt(h)} mm　·　左下角为原点　·　X 向右，Y 向上</text>',
        f'<g transform="translate({8 * u + left} {15 * u})">',
        f'<rect width="{w}" height="{h}" fill="#f6faf9" stroke="#173e3c" stroke-width="{0.2 * u}"/>',
    ]
    if current:
        body.insert(
            3,
            "<style>g:target .focus{opacity:1}g:hover .focus{opacity:1}</style>",
        )
    # Use one grid pitch for both axes. Centre positions do not move to
    # accommodate the visual callouts, including on a very narrow board.
    pitch = next(d for d in (5, 10, 20, 50, 100) if d >= 6 * u)
    for x in range(0, int(w) + 1, pitch):
        if 0 < x < w:
            body.append(
                f'<path d="M{x} 0v{h}" stroke="#d9e5e2" stroke-width="{0.085 * u}"/>'
            )
        body.append(
            f'<text text-anchor="middle" x="{x}" y="{h + 2.5 * u}" fill="#47605f">{x}</text>'
        )
    for y in range(0, int(h) + 1, pitch):
        if 0 < y < h:
            body.append(
                f'<path d="M0 {h - y}h{w}" stroke="#d9e5e2" stroke-width="{0.085 * u}"/>'
            )
        body.append(
            f'<text text-anchor="end" x="{-1.2 * u}" y="{h - y + 0.52 * u}" fill="#47605f">{y}</text>'
        )
    for x, y, diameter in report["locating_mm"]:
        body.append(_dot(x, h - y, diameter / 2, "#687c7c", 0.15))
    for i, row in enumerate(report["slots"], 1):
        x, y = row["xy_mm"]
        a, b = row["width_mm"], row["length_mm"]
        dx, dy = ((b - a) / 2, 0) if row["horizontal"] else (0, (b - a) / 2)
        marker = _target(x, h - y, u) if current else ""
        if current and (row["ring_review"] or row["tool_review"]):
            marker += _dot(x, h - y, b / 2 + 0.35, RUST, 0.14)
        body.append(
            f'<g id="slot-{i}"><title>{escape(row["pin"])}　{_fmt(a)} × {_fmt(b)} mm</title>'
            f"{marker}"
            f'<path d="M{_fmt(x - dx)} {_fmt(h - y - dy)}L{_fmt(x + dx)} {_fmt(h - y + dy)}" stroke="{TEAL}" stroke-linecap="round" stroke-width="{a}"/></g>'
        )
    for i, row in enumerate(report["vias"], 1):
        x, y = row["xy_mm"]
        flag = (
            bool(row["ring_review"])
            or row["check_nonstandard"]
            or row["tent"] != "candidate"
        )
        radius = max(0.43, row["outer_mm"] / 2 + 0.1)
        color = RUST if flag else BLUE
        label = f"V{i}　{_label(row)}　X {_fmt(x)}　Y {_fmt(y)}　钻径 {_fmt(row['drill_mm'])} mm　开窗复核 {_faces(row)}"
        if current:
            label += f"　网络 {row['net']}　邻近焊盘 {_nearest(row, 'ring')}"
        marker = (
            f'<rect x="{_fmt(x - radius)}" y="{_fmt(h - y - radius)}" width="{_fmt(2 * radius)}" height="{_fmt(2 * radius)}" fill="none" stroke="{color}" stroke-width=".14"/>'
            if flag
            else _dot(x, h - y, radius, color, 0.12)
        )
        if current:
            marker += _target(x, h - y, u)
        body.append(
            f'<g id="via-{i}"><title>{escape(label)}</title>{marker}<circle cx="{_fmt(x)}" cy="{_fmt(h - y)}" r=".085" fill="{color}"/></g>'
        )
    body.append("</g>")
    body.append(f'<g transform="translate({8 * u} {h + 22 * u}) scale({u})">')
    extra = f'<text x="85" y="2" fill="{RUST}">◎　核对槽孔</text>' if current else ""
    body.append(
        f'<text fill="{BLUE}" y="2">○　过孔</text><text x="21" y="2" fill="{RUST}">□　待核对过孔</text>'
        f'<text x="48" y="2" fill="{TEAL}">▬　金属化槽</text><text x="75" y="2" fill="#536864">○　无铜孔</text>{extra}'
        '<text y="6">高亮圈和方框只标示孔心位置，不能量取孔径。具体坐标和钻径见《先读我》。</text>'
        '<text y="10">评审用　·　未选择塞孔、表面处理或加工订单。请按孔位核对嘉立创生产稿。</text>'
        "</g></g></svg>"
    )
    return "".join(body).encode("utf8")


def _target(x, y, unit):
    return (
        f'<circle class="focus" cx="{_fmt(x)}" cy="{_fmt(y)}" r="{_fmt(2.6 * unit)}" '
        f'fill="none" stroke="#9b2586" stroke-width="{_fmt(0.42 * unit)}" opacity="0"/>'
    )


def _nearest(row, kind):
    item = row["nearest"][kind]
    face = "顶" if item["side"] == "GTL" else "底"
    return f"{face} {item['pin']}　{_fmt(item['mm'])}"


def _table(head, body, *, target=None):
    labels = "".join(
        f'<th scope="col" style="padding:6px;text-align:left">{s}</th>' for s in head
    )
    rows = "".join(
        "<tr>"
        + "".join(
            '<td style="padding:6px;border-top:1px solid #d4e0db">'
            + (
                f'<a href="{FILE}#{target}-{i}">{escape(str(s))}</a>'
                if target and j == 0
                else escape(str(s))
            )
            + "</td>"
            for j, s in enumerate(row)
        )
        + "</tr>"
        for i, row in enumerate(body, 1)
    )
    return (
        '<div tabindex="0" style="overflow:auto;max-height:29rem"><table style="border-collapse:collapse;width:100%;white-space:nowrap;font-size:.9rem;font-variant-numeric:tabular-nums">'
        f'<thead style="position:sticky;top:0;background:#eef5f2"><tr>{labels}</tr></thead><tbody>{rows}</tbody></table></div>'
    )


def _markings(report):
    kinds = Counter((v["drill_mm"], v["outer_mm"], _label(v)) for v in report["vias"])
    return "；".join(
        f"{source} {n} 个，钻径 {_fmt(d)} mm，外径 {_fmt(outer)} mm"
        for (d, outer, source), n in sorted(kinds.items())
    )


def _production(report, m):
    g = report["criteria"]
    slots = "、".join(
        escape(s["pin"])
        for s in report["slots"]
        if s["ring_review"] or s["tool_review"]
    )
    notes = []
    if slots:
        notes.append(
            f"<strong>{slots}</strong> 的槽孔焊环或刀具规格需厂方确认。按下表核对插脚配合和表面处理。"
        )
    if m["mask_review"]:
        notes.append(
            f"有 {m['mask_review']} 个过孔的铜环可能碰到开窗，须核对生产稿上的盖油范围。"
        )
    if report["edge_review"]:
        notes.append("铜到板边的最小距离低于通用制造要求，须先确认锣边方案。")
    notes.append("尚未确认生产稿与表面处理。下图用于定位，请勿把它当作制板文件。")
    return (
        '<div class="warn">' + "<br>".join(notes) + "</div>"
        f'<a href="{FILE}" style="display:block;padding:0;margin:1rem auto;text-align:center">'
        f'<img style="display:block;margin:auto;max-height:720px" src="{FILE}" alt="钻孔定位，点击放大"></a>'
        "<p>顶视图以板框左下角为原点，单位为 mm。橙框标示盖油或孔径待查的过孔，橙圈标示焊环或刀具需核对的槽。点击下表首列可在图中用紫圈定位。</p>"
        f"<p>两面铜层到板边的最小距离为 {_fmt(m['edge_mm'])} mm。普锣能力表下限为 {jlc_specs.PCB['min_edge_mm']} mm，"
        f"通用制造要求为 {g['cnc_edge_mm']} mm。外形加工公差不能用来缩减设计间距。</p>"
    )


def _filling(m, g):
    return (
        "<h3>双面板的过孔如何处理</h3>"
        "<p><strong>常规双面板过孔盖油，孔内不塞油。</strong>盖油不会保证孔内填实，过孔也不能代替元件插脚孔。"
        f"盖油孔径尽量不超过 {g['tent_preferred_mm']} mm，超过 {g['tent_max_mm']} mm 不保证覆盖。</p>"
        f"<p>按通用制造要求，开窗过孔、盘中孔和到开窗焊盘不足 {g['ink_land_gap_mm']} mm 的过孔不能按普通塞油处理。"
        f"由铜环外缘量至开窗焊盘的铜边，有 {m['land_gap_review']} 个低于该距离。若从钻孔边缘量，有 {m['bore_gap_review']} 个。"
        f"另按导出阻焊开窗外廓保守复核，铜环距开窗不足该距离的有 {m['opening_gap_review']} 个。"
        "这些数量有重叠，不能相加。测量起点和成品开窗范围请厂方确认。</p>"
        f"<p>能力表列出塞油墨孔径 {g['ink_mm'][0]}–{g['ink_mm'][1]} mm，需双面盖油。"
        "局部开窗可能只能半塞，双面开窗不能按塞油墨处理。"
        f"树脂或铜浆塞孔加电镀盖帽列出的孔径为 {g['cap_mm'][0]}–{g['cap_mm'][1]} mm，本板有 {m['cap_diameters']} 个孔落在此区间。"
        "这些是工艺参数，厂方尚未确认本单可用的方案。若确需塞孔，应先确认板层、开窗、孔位和订单选项。</p>"
    )


def _routing(report):
    """Keep the original workbench report and the portable measurements distinct."""
    guide = report["guide_mm"]
    labels = {
        "width": "最窄走线",
        "line": "其他异网铜间距",
        "pad_line": "焊盘边到异网走线边",
        "smd": "表贴铜焊盘间距",
    }
    faces = {"GTL": "顶层", "GBL": "底层"}
    measurements = [
        (
            labels[key],
            _fmt(row["gap_mm"]),
            _fmt(report["limits_mm"][key]),
            faces[row["side"]],
            " 与 ".join(row["features"]),
        )
        for key in labels
        if (row := report["minimum"].get(key))
    ]
    traces = [
        (
            faces[t["side"]],
            t["name"],
            t["net"],
            *map(_fmt, t["start_mm"]),
            *map(_fmt, t["end_mm"]),
            _fmt(t["width_mm"]),
        )
        for t in report["locations"]
    ]
    warnings = [
        f"{labels[key]}低于通用值 {_fmt(guide[key])} mm，请先向嘉立创确认相应工艺。"
        for key in report["review"]
    ]
    if report["black_white_review"]:
        warnings.append("选黑色或白色阻焊时须复核阻焊桥。")
    return (
        '<h3 id="copper-clearance">在嘉立创 EDA 定位最窄走线和最小间距</h3>'
        f"<p>按双面 FR-4、外层 1 oz 复核 {report['traces']} 段走线。以原生文件确认网络，用制板文件量铜边。"
        f"通用线宽和线隙为 {guide['width']}/{guide['line']} mm，焊盘边到异网走线边至少 {guide['pad_line']} mm。"
        "下表列出设计下限。成品线宽公差不能抵扣设计净距。其他异网铜间距包括过孔、走线及地铜，圆弧采用保守包络。</p>"
        + (f'<p class="warn">{" ".join(warnings)}</p>' if warnings else "")
        + _table(("项目", "实测下界 (mm)", "下限 (mm)", "层", "位置"), measurements)
        + "<p>表贴间距按常规绿色阻焊桥要求核对。走线编号只用于此表，请按层、网络和两个端点在原板定位。"
        "坐标以板框左下角为原点，顶面朝上，单位为 mm。</p>"
        + _table(
            ("层", "走线", "网络", "起点 X", "起点 Y", "终点 X", "终点 Y", "线宽"),
            traces,
        )
    )


def guide(manifest):
    report = manifest.get("hole_process")
    if not report:
        return ""
    m = jlc_holes.summary(report)
    g = report["criteria"]
    current = "ink_included" in report
    sources = "　".join(
        f'<a rel="noreferrer" href="{escape(href)}">{name}</a>'
        for href, name in zip(
            report["sources"],
            ("工艺能力", "制造要求", "过孔加工", "槽孔设计", "阻焊开窗"),
            strict=True,
        )
    )
    text = [
        '<section id="holes"><h2>过孔与槽孔怎么处理</h2>',
        f"<p>已核对两面铜层、阻焊开窗和钻孔文件。过孔 {m['via_count']} 个，金属化槽孔 {m['slots']} 个，其他金属化孔 {report['other_plated']} 个，无铜孔 {report['non_plated']} 个。</p>",
    ]
    text.extend(
        [_production(report, m)]
        if current
        else [
            '<p class="warn">工厂尚未确认塞孔方式和表面处理。过孔用于层间导通，不能当作元件插脚孔。请勿直接拿定位图制板。</p>',
            f'<a href="{FILE}"><img src="{FILE}" alt="钻孔定位，点击查看顶视图和坐标轴"></a>',
            "<p>点图放大。蓝圈和橙框标出过孔中心，橙框需要单独核对。绿色标出金属化槽孔。下表坐标以板框左下角为原点，单位均为 mm。</p>",
        ]
    )
    if report["vias"]:
        text.extend(
            [
                f"<p>{escape(_markings(report))}。孔径保留钻孔表的精度，不把临近数值合并为一种钻头。</p>",
                f"<p>有 {m['mask_review']} 个过孔铜环可能接触开窗。孔边到开窗的保守净距取自两面导出图形，圆角或多边形按包围轮廓检查。嘉立创新单通常按焊盘与阻焊开窗等大处理，返单需核对原生产稿。</p>",
                _filling(m, g)
                if current
                else f"<p>盖油时尽量不超过 {g['tent_preferred_mm']} mm，超过 {g['tent_max_mm']} mm 不保证覆盖。塞油墨要求孔径 {g['ink_mm'][0]}–{g['ink_mm'][1]} mm 且双面盖油，本版有 {m['ink_candidates']} 个孔可交厂方核对。树脂或铜浆塞孔加电镀盖帽的孔径范围为 {g['cap_mm'][0]}–{g['cap_mm'][1]} mm，本版有 {m['cap_diameters']} 个孔在此范围内。孔径符合不代表工厂已选用该工艺。</p>",
                "<p>若使用 Gerber 申请塞油，请另圈出需要处理的孔，在订单备注中写明孔径和位置，再确认生产稿。图片中的标记只说明设计位置。涉及非常规孔径时要先向嘉立创确认塞油墨或树脂方案。</p>",
            ]
        )
        gap = (
            f"本板过孔间最小净距为 {_fmt(m['via_gap_mm'])} mm。"
            if m["via_gap_mm"] is not None
            else "本板只有一个过孔。"
        )
        text.append(
            f"<p>双面板能力表的过孔内外径下限为 {jlc_specs.PCB['min_via_drill_mm']}/{jlc_specs.PCB['min_via_outer_mm']} mm，孔边间距至少 {jlc_specs.DRILLS['hole_gap']} mm。通用制造要求列出 {g['via_drill_mm']}/{g['via_outer_mm']} mm 和 {g['via_gap_mm']} mm。{gap}有 {m['check_nonstandard']} 个孔的内径或外径低于通用要求。"
            + ("孔间距低于通用要求，须向厂方确认。" if m["via_gap_review"] else "")
            + "</p>"
        )
        rows = [
            [
                f"V{i}",
                _label(r),
                *([r["net"]] if current else []),
                *map(_fmt, r["xy_mm"]),
                _fmt(r["drill_mm"]),
                _fmt(r["outer_mm"]),
                *map(_fmt, r["mask_gap_mm"]),
                _faces(r),
                *(
                    [_nearest(r, k) for k in ("ring", "bore", "mask")]
                    if current
                    else []
                ),
            ]
            for i, r in enumerate(report["vias"], 1)
        ]
        text.append(
            "<details><summary>逐孔查看来源、位置和开窗净距</summary>"
            + (
                "<p>后三列分别列出最近的面、焊盘与净距，负值表示轮廓相交。顶面和底面净距从钻孔边缘量到导出开窗。</p>"
                if current
                else ""
            )
            + _table(
                (
                    "孔号",
                    "来源",
                    *(("网络",) if current else ()),
                    "X",
                    "Y",
                    "钻径",
                    "外径",
                    "顶面净距",
                    "底面净距",
                    "铜环复核",
                    *(("环到焊盘", "孔到焊盘", "环到开窗") if current else ()),
                ),
                rows,
                target="via" if current else None,
            )
            + "</details>"
        )
    if report["slots"]:
        rows = [
            [
                r["pin"],
                *map(_fmt, r["xy_mm"]),
                _fmt(r["width_mm"]),
                _fmt(r["length_mm"]),
                "横向" if r["horizontal"] else "纵向",
                *map(_fmt, r["rings_mm"]),
            ]
            for r in report["slots"]
        ]
        text.append(
            f"<h3>核对插脚和固定槽</h3><p>双面板有铜槽宽至少 {jlc_specs.DRILLS['slot_width']} mm，长至少 {jlc_specs.DRILLS['slot_length']} mm。能力表建议槽长至少为槽宽的 {g['slot_ratio']} 倍，设计指引建议达到 {g['slot_optimum']} 倍。当前分别有 {m['below_double']} 个和 {m['below_optimum']} 个槽孔短于建议，两项会重复计数。请核实钻槽偏斜和插脚配合。</p>"
            f"<p>双面板插件孔焊环下限为 {jlc_specs.DRILLS['component_ring']} mm，建议至少 {jlc_specs.DRILLS['preferred_component_ring']} mm。槽孔指引另列 {g['slot_ring_mm']} mm 极限，建议大于 {g['slot_ring_preferred_mm']} mm，尤其注意长度超过 {g['long_slot_mm']} mm 的槽。测得 {m['ring_review']} 个槽孔低于槽孔指引的焊环极限，{m['finish_review']} 个未超过建议值。涉及差异时请厂方确认槽孔、焊环与沉金等表面处理方案，勿自行扩大插脚孔。</p>"
            + (
                f"<p>槽孔指引列出金属化槽最小钻刀 {g['slot_tool_mm']} mm。这里有 {m['tool_review']} 个槽宽低于该值，请按具体刀具核对。</p>"
                if current
                else ""
            )
            + _table(
                ("位号与脚号", "X", "Y", "宽", "长", "方向", "顶面焊环", "底面焊环"),
                rows,
                target="slot" if current else None,
            )
        )
    if "routing" in report:
        text.append(_routing(report["routing"]))
    text.append(
        f"<p><small>嘉立创国内资料　{report['reviewed']}　{sources}</small></p></section>"
    )
    return "".join(text)
