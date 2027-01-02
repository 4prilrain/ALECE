"""Compile a bounded, explicitly *partial* digital input stage from user facts.

No product templates and no model-supplied pin numbers, library IDs or quantities.
A proposed interface does not satisfy the enclosing system requirement.
"""

import re
from dataclasses import dataclass
from decimal import Decimal
from unicodedata import normalize

from .blocks import PARTS, Block, Port, assemble, part
from .intent import clean
from .requirements import NUM, number
from .sheet import A4_FRAME, preflight, region_error, require
from .verify import _inspect

SCHEMA = "alece.signal-bank/1"
TITLE = "数字信号缓冲子板 · 非整机"
# TI SN74LVC2G17, DBV top view (SCES381O fig. 4-1); LCEDA C10429.
BUFFER = ("C10429", "SN74LVC2G17DBVR", "SOT-23-6")
LABELS = ("1A", "GND", "2A", "2Y", "VCC", "1Y")
RAIL = "VCC_3V3"
SIGNALS = {
    "PWM": r"PWM|脉宽调制",
    "STEP": r"STEP|步进脉冲",
    "DIR": r"DIR|方向(?:信号|控制)?(?!盘|键|灯|传感器)",
    "TRG": r"TRG|TRIG(?:GER)?|触发信号",
    "CLK": r"CLK|时钟信号",
    "DATA": r"DATA|数据信号",
    "GPIO": r"GPIO|数字输入",
    "PUL": r"PUL|脉冲信号",
}
COUNTS = re.compile(NUM + r"(台|组|路|轴|通道|个通道|个设备)")


def _per_device(s, match):
    # “每台设备单独一路方向信号” describes a per-device allocation,
    # not a competing system total. Never swallow a bare “只有一路”.
    if match[2] not in ("路", "通道", "个通道") or number(match[1]) != 1:
        return False
    prefix = re.split(r"[;。,!?：:]", s[: match.start()])[-1]
    return bool(
        re.search(
            r"每(?:一)?(?:台|轴|个|路|组)[\u4e00-\u9fffA-Z]*?"
            r"(?:单独|独立|各自|分别|分配|需要|使用|用|有|给|接)$",
            prefix,
        )
        and not re.search(r"不|除|共用|取消|只要|只有|改成|改为|至多|至少", prefix)
        and any(
            re.match(pattern, s[match.end() :].lstrip()) for pattern in SIGNALS.values()
        )
    )


def _logic_text(s):
    # Ignore only voltages directly attached to an identifiable supply or load.
    # Keep every other number, especially separate and explicitly tagged levels.
    v = r"(?<![\d.])\d+(?:\.\d+)?\s*(?:V|伏)"
    s = re.sub(v + r"\s*(?:的)?(?:锂)?电池", "", s)
    s = re.sub(
        r"(?:^|[;。,!?])\s*(?:电池|电池组|电源|供电|负载)(?:规格|电压|输入|输出)?[:为是]\s*"
        r"(?:[一二两三四五六七八九十多0-9]+节(?:串联)?|串联|单节|约|标称|\s)*"
        + v
        + r"(?=\s*(?:$|[;。,!?]))",
        ";",
        s,
    )
    # A voltage next to a load noun is not automatically a logic level.
    # Restrict uncounted load phrases to requests with explicit logic levels.
    if re.search(r"(?:电平|逻辑电压)[:为是]?\s*3\.3\s*(?:V|伏)", s):
        s = re.sub(
            r"(?:^|[;。,!?])(?:给我|请|帮我|想要|需要|做|设计|一块|一个|的|\s)*"
            + v
            + r"(?=(?:无刷|直流|交流|有刷|步进|伺服)?(?:电机|马达|负载|风扇|水泵|灯带|继电器|电磁阀))",
            ";",
            s,
        )
    return re.sub(
        NUM
        + r"(?:台|只|个)\s*\d+(?:\.\d+)?\s*(?:V|伏)(?=(?:(?!电平|供电|不|和|与)[\u4e00-\u9fff])*?(?:电机|马达|负载|风扇|水泵))",
        "",
        s,
    )


def _buffer_row(index):
    y = 675 - 135 * index
    return y, [35, y - 57, 1135, y + 68]


def _signals(text):
    # A single domain, one external source per line. No inferred voltage levels,
    # bidirectional wiring, inversion or safety state. A missing level is a
    # *bench assumption* displayed before issuing a manual-only ticket.
    s = normalize("NFKC", clean(text)).upper()
    if not re.search(r"外(?:部|接|置)|板外|信号源|输入|接收|缓冲|整形|控制器给", s):
        return ()
    if re.search(
        r"隔离|差分|双向|开漏|开集|反相|低有效|直通|直连|无源|只引出|总线|上拉|禁止下拉|不下拉|控制器接收|板载生成|不做子板|取消子板|不做缓冲|不加缓冲|不用缓冲|不想要缓冲|信号输出给|禁止缓冲|无需缓冲|不要分板|只能整板|不接受子板|仅整板|低电平有效|共用|共享|并联|复用|不共地|不要子板|只要整板|不要缓冲|不需要缓冲|电平转换|三态|或|二选一|只做整板|外部[^;。,!?：:]*接收|由本板|板内产生|板上产生|输出给外部",
        s,
    ):
        return ()
    matches = [m for m in COUNTS.finditer(s) if not _per_device(s, m)]
    counts = {number(m[1]) for m in matches}
    if len(counts) != 1 or any(
        re.search(
            r"(?:至少|至多|约|最多|以上|以下|到|至|[~–—-])\s*$",
            s[: m.start()],
        )
        or re.match(r"以上|以下|左右", s[m.end() :])
        for m in matches
    ):
        return ()
    n = counts.pop()
    found = {}
    for name, pattern in SIGNALS.items():
        for m in re.finditer(r"(?<![A-Z0-9_])(?:" + pattern + r")(?![A-Z0-9_])", s):
            clause = re.split(r"[;。,!?：:]", s[: m.start()])[-1]
            if re.search(r"不|没有|取消|去掉|无需|替换|禁止|排除|改为|改成", clause):
                return ()
            found.setdefault(name, m.start())
    names = sorted(found, key=found.get)
    # Each pair shares a two-channel buffer and two connectors. All channels
    # must have an explicit function and the last row must clear the title block.
    total = n * len(names)
    if not total or names == ["DIR"] or total % 2:
        return ()
    if len(names) > 2 and not (
        all(m[2] == "组" for m in matches) or re.search("每台|每轴|每组|各自", s)
    ):
        return ()
    for index in range(total // 2):
        if region_error(_buffer_row(index)[1], A4_FRAME):
            return ()
    if (
        len(names) == 1
        and all(m[2] in ("台", "轴", "个设备") for m in matches)
        and not re.search("每台|每轴|各自|独立", s)
    ):
        return ()
    logic = _logic_text(s)
    if re.search(
        r"(?:\d+\s*MV|\d+V\d+|负电平|负压|±|[-−]\d+\s*V|[一二两三四五六七八九十]伏)",
        logic,
    ) or any(
        Decimal(v) not in (Decimal(0), Decimal("3.3"))
        for v in re.findall(r"(\d+(?:\.\d+)?)\s*(?:V|伏)", logic)
    ):
        return ()
    return tuple(f"{name}{i}" for i in range(1, n + 1) for name in names)


def next_fact(text):
    """Mention an actionable boundary, never infer an external controller."""
    s = normalize("NFKC", text).upper()
    if (
        any(re.search(pattern, s) for pattern in SIGNALS.values())
        or not re.search("驱动|调速|控制板|控制卡", s)
        or re.search("隔离|差分|无外|不外|不用外|不要子板|只要整板|板载主控", s)
    ):
        return None
    counts = {number(m[1]) for m in COUNTS.finditer(s)}
    if len(counts) == 1:
        return "如果已有外部控制器，告诉我它发出的信号名称和路数，就能判断是否可先画独立的信号子板。"
    return None


def load_check(text):
    """A conditional conservation check, never a converter or battery rating."""
    s = normalize("NFKC", text).upper()
    if re.search(
        r"相电流|峰值|瞬时|启动电流|堵转|轮流|交替|不同时|并非|不是|改成|改为|不要|无需|至少|最多|或者",
        s,
    ):
        return None
    loads = re.findall(NUM + r"(?:台|个|只|路)\s*(\d+(?:\.\d+)?)\s*(?:V|伏)", s)
    supplies = re.findall(
        r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:V|伏)\s*(?:的)?(?:锂)?电池", s
    )
    currents = re.findall(
        r"每(?:台|个|只|路)(?:的)?(?:负载|母线|输入|工作)?(?:电流)?\s*[:为]?\s*(\d+(?:\.\d+)?)\s*A?\s*[-–—~至到]\s*(\d+(?:\.\d+)?)\s*(?:A(?![A-Z])|安培)",
        s,
    )
    if (
        len(loads) != 1
        or len(supplies) != 1
        or len(currents) != 1
        or len({number(m[1]) for m in COUNTS.finditer(s)}) > 1
    ):
        return None
    n = number(loads[0][0])
    v = Decimal(loads[0][1])
    src = Decimal(supplies[0])
    lo, hi = map(Decimal, currents[0])
    if not (src > 0 and v > 0 and 0 < lo <= hi):
        return None
    low, high = n * v * lo, n * v * hi

    def fmt(x):
        return f"{x:.2f}".rstrip("0").rstrip(".")

    return (
        f"仅当 {lo}–{hi} A 是每路 {v} V 直流输入电流，且 {n} 路同时工作：总功率 {fmt(low)}–{fmt(high)} W，"
        f"{src} V 电池端理想电流约 {fmt(low / src)}–{fmt(high / src)} A，计入损耗还会更高。"
        "若是相电流或峰值，此估算不适用。不能据此选电池、定线宽或承诺续航。"
    )


def offer(text):
    names = _signals(text)
    if not names:
        return None
    return {"schema": SCHEMA, "description": clean(text), "signals": list(names)}


def pins(*nets):
    return {str(i): net for i, net in enumerate(nets, 1)}


@dataclass(frozen=True)
class SignalBank:
    description: str
    signals: tuple[str, ...]

    @classmethod
    def parse(cls, spec):
        require(
            type(spec) is dict and type(spec.get("description")) is str,
            "缺少接口依据。",
        )
        require(spec == offer(spec["description"]), "信号数量、名称或设计范围已变化。")
        return cls(spec["description"], tuple(spec["signals"]))

    @property
    def record(self):
        return {
            "schema": SCHEMA,
            "description": self.description,
            "signals": list(self.signals),
        }

    @property
    def pairs(self):
        return list(zip(self.signals[::2], self.signals[1::2], strict=True))

    def summary(self):
        lines = ["J1 · 单独接稳压 3.3 V（1、2 脚），3、4 脚接地。"]
        for i, (a, b) in enumerate(self.pairs, 1):
            lines.append(
                f"J{2 * i} → U{i} → J{2 * i + 1} · 2 脚 {a}，3 脚 {b}，1、4 脚接地。"
            )
        notes = [
            "只生成独立信号子板，包含缓冲、输入下拉和电源去耦。没有主控、供电转换或负载驱动。",
            "试验假设：各线独立，外部 0–3.3 V 推挽输入，共地，输出接 3.3 V 高阻逻辑端。断开输入时默认低，不代表安全停机。",
            "不隔离，不可接电池、动力线或负载。信号电平、极性、频率及上电时序未核实，禁止直接接入整机。",
        ]
        if estimate := load_check(self.description):
            notes.append(estimate)
        return ["外部信号", f"{len(self.signals)} 路同相缓冲", "逻辑输出"], lines, notes

    def propose(self):
        size = [16 + 19 * len(self.pairs), 34]
        sections = []
        texts = [
            [35, 780, 15, "ALECE    /    LOGIC INTERFACE     +3V3"],
            [640, 780, 11, "BENCH ONLY    /    NO POWER STAGE    /    COMMON GROUND"],
        ]

        def placed(ref, role, sch, pcb, nets, extent, **extra):
            if role == "buffer":
                code, mpn, pkg = BUFFER
                p = {
                    "ref": ref,
                    "code": code,
                    "mpn": mpn,
                    "package": pkg,
                    "pins": nets,
                    "sch": sch,
                    "pcb_mm": pcb,
                    "labels": pins(*LABELS),
                    "maker": "TI(德州仪器)",
                }
            else:
                p = part(ref, role, role, sch, pcb, nets)
            return {**p, "extent": extent, **extra}

        supply = placed(
            "J1",
            "header2",
            [180, 95],
            [8, 17, 0],
            pins(RAIL, RAIL, "GND", "GND"),
            [120, 48],
        )
        blocks = [
            Block("supply", (supply,), (Port(RAIL, "supply"), Port("GND", "reference")))
        ]
        sections.append({"refs": ["J1"], "title": "SUPPLY", "box": [35, 30, 425, 175]})
        texts.extend(
            [
                [55, 148, 11, "00    /    REGULATED LOGIC SUPPLY"],
                [260, 103, 10, "1, 2    +3.3 V"],
                [260, 78, 10, "3, 4    GND"],
            ]
        )
        marks = [
            [2, 29, "ALECE"],
            [2, 25, "3V3 ONLY"],
            [2, 12, "+  +  G  G"],
            [2, 4, "LOGIC"],
        ]
        for i, (a, b) in enumerate(self.pairs, 1):
            x = 24 + 19 * (i - 1)
            y, box = _buffer_row(i - 1)
            ai, bi, ao, bo = a + "I", b + "I", a + "O", b + "O"
            ji, jo = f"J{2 * i}", f"J{2 * i + 1}"
            elements = (
                placed(
                    ji,
                    "header2",
                    [175, y],
                    [x, 6, 0],
                    pins("GND", ai, bi, "GND"),
                    [114, 45],
                ),
                placed(
                    f"R{2 * i - 1}",
                    "pull",
                    [390, y + 25],
                    [x - 3, 11, 180],
                    pins(ai, "GND"),
                    [94, 22],
                    label_mm=[x - 5, 12.7],
                    value="10kΩ",
                ),
                placed(
                    f"R{2 * i}",
                    "pull",
                    [390, y - 25],
                    [x + 3, 11, 0],
                    pins(bi, "GND"),
                    [94, 22],
                    value="10kΩ",
                ),
                placed(
                    f"U{i}",
                    "buffer",
                    [615, y],
                    [x, 16, 0],
                    pins(ai, "GND", bi, bo, RAIL, ao),
                    [124, 48],
                    label_mm=[x - 4.7, 16],
                ),
                placed(
                    f"C{i}",
                    "cap",
                    [835, y],
                    [x, 20, 90],
                    pins(RAIL, "GND"),
                    [91, 34],
                    label_mm=[x + 1.8, 20],
                    value="100nF",
                ),
                placed(
                    jo,
                    "header2",
                    [1030, y],
                    [x, 27, 0],
                    pins("GND", ao, bo, "GND"),
                    [95, 45],
                ),
            )
            blocks.append(
                Block("buffer", elements, (Port(RAIL, "load"), Port("GND", "return")))
            )
            title = f"0{i}    /    {a}   +   {b}"
            sections.append(
                {
                    "refs": [p["ref"] for p in elements],
                    "title": title,
                    "box": box,
                }
            )
            texts.extend(
                [
                    [55, y + 46, 11, title],
                    [545, y + 46, 10, "NON-INVERTING"],
                    [970, y + 46, 10, "LOGIC OUT"],
                ]
            )
            marks.extend([[x - 6, 1.8, f"IN  {a} {b}"], [x - 6, 30.8, f"OUT {a} {b}"]])
        design = {
            "module": SCHEMA,
            "board_mm": size,
            "parts": assemble(blocks, size),
            "sheet": {"sections": sections, "texts": texts},
            "marks": marks,
            "ground_inset_mm": 0.5,
        }
        preflight(A4_FRAME, design)
        return design


def inspect(bank, design, identity, observed):
    """Independent terminal oracle: use functional roles, not the writer's pin map."""
    expected = {"J1.1": RAIL, "J1.2": RAIL, "J1.3": "GND", "J1.4": "GND"}
    catalog = {"J1": PARTS["header2"]}
    for index, name in enumerate(bank.signals):
        k, side = divmod(index, 2)
        host, out = 2 * k + 2, 2 * k + 3
        u, c, r = f"U{k + 1}", f"C{k + 1}", f"R{index + 1}"
        catalog.update({u: BUFFER, c: PARTS["cap"], r: PARTS["pull"]})
        expected.update(
            {
                u + ".2": "GND",
                u + ".5": RAIL,
                c + ".1": RAIL,
                c + ".2": "GND",
                r + ".1": name + "I",
                r + ".2": "GND",
            }
        )
        for j, suffix, pin in [(host, "I", (1, 3)[side]), (out, "O", (6, 4)[side])]:
            catalog[f"J{j}"] = PARTS["header2"]
            expected[f"J{j}.1"] = expected[f"J{j}.4"] = "GND"
            expected[f"J{j}.{side + 2}"] = expected[f"{u}.{pin}"] = name + suffix
    report = _inspect(
        expected,
        catalog,
        {p["ref"]: p["pcb_mm"] for p in design["parts"]},
        design["board_mm"][0],
        identity,
        observed,
        bank.summary()[2],
    )
    if sorted(observed.get("enabled", [])) != [1, 2]:
        report["errors"].append({"source": "layers", "object": "双层配置不符"})
        report["status"] = "fail"
    copper = observed["copper"]
    borders, fills = copper["borders"], copper["fills"]
    w, h = design["board_mm"]
    d = design["ground_inset_mm"]
    expected_rect = [d, d, d, h - d, w - d, h - d, w - d, d, d, d]
    polygon = borders[0]["complexPolygon"]["polygon"] if len(borders) == 1 else []
    if not (
        len(borders) == len(fills) == 1
        and len(polygon) == 11
        and polygon[2] == "L"
        and [round(v * 0.0254, 2) for v in polygon[:2] + polygon[3:]] == expected_rect
        and borders[0]["layer"] == fills[0]["layer"] == 2
        and borders[0]["net"] == "GND"
        and borders[0]["pourFillMethod"] == "solid"
        and borders[0]["preserveSilos"] is False
        and borders[0]["primitiveId"] == fills[0]["pourPrimitiveId"]
        and [
            bool(f["path"]["complexPolygon"])
            for f in fills[0]["pourFills"]
            if f["fill"] is True
        ]
        == [True]
    ):
        report["errors"].append({"source": "copper", "object": "缺少底层地铜"})
        report["status"] = "fail"
    if report["status"] == "pass":
        report["status"] = "review"
    return report
