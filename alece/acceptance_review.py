"""Trace proposed checks to the conversation without certifying physical behaviour."""

import re

from .circuit import require
from .workflow import fingerprint

ORIGINS = {"user": "用户原话", "design": "设计选择", "test": "验证条件"}
PROMPT = """
checks 是先前模型提出的验收方法，可能夹带用户没有要求的功能。逐项核实，不把它们当作用户原话。
每条 coverage 填 source 和 extra 两个字符串。source 只能从 source_options 选一个键。用户明确要求选对应的 Q 编号，设计者自己选的办法填 design，未被用户要求的测试方法、安全测量、接电前核实规格填 test。至少一项对应用户原话。不可引用你写的 checks，不能随意选无关的 Q 编号，不能编写引文。
extra 通常是空串。若验收文字中混入用户未要求、当前也没有实现的附加功能，逐字摘录该项 checks 中的附加功能放到 extra，说明其缺口。混合要求仍保留用户的部分、原编号和全部风险。不要把用户要求、禁止条件、实物测试、安全措施或设计者应完成的实现当作 extra。用户明确要求且做不到的列为 block。核实 action_scope 中实际能执行的动作，不能把有芯片、有引脚、能编译或可由未来固件实现当作已经实现。
对 extra 单独作判断。用户没有提、设计没有承诺、仅是你先前在检查方法中额外设想的操作，不得把这个设想误判成用户要求而阻断。保留检查原文，明确告知此功能未实现，列 verify 并说明需要验证的实际用户目标。实际缺件、电气错误或原需求没有实现仍必须 block。"""


def scope(current):
    if current.get("voice_checks"):
        if current.get("draft_checks", 0) >= 18:
            requested = current["firmware_requested"]
            return {
                "kind": "voices" if requested else "pcb_voices",
                "actions": (
                    "本轮拟按声音表生成固件，实际触发和声音需烧录后实测。"
                    if requested
                    else "本轮只交付 PCB，声音表表示设计意图。逐项核对实际输入、音频通路和用户禁止条件。"
                    "本轮不生成固件，不能声称已经发声或验证听感。不能仅因没有固件拒绝匹配的硬件。"
                )
                + "设计按多键可同时触发短音、固定限幅核对，无用户音量调节、力度采集、录音或长按延音。",
            }
        return {
            "kind": "voices",
            "actions": "普通键按下触发固定短音，可多键同时触发。数字限幅固定，无用户音量调节、力度采集、录音或长按延音。",
        }
    if current.get("state_checks"):
        if current.get("draft_checks", 0) >= 14:
            requested = current["firmware_requested"]
            return {
                "kind": "states" if requested else "pcb_states",
                "actions": (
                    "本轮拟为已核对的按下、松开、灯光和定时状态表生成固件。实际效果仍须烧录后实测。"
                    if requested
                    else "本轮只交付 PCB，动作表表示设计意图。逐项核实按键、灯位、控制引脚、供电和用户禁止条件，"
                    "保留全部时序和交互要求。本轮不生成固件，不代表能执行定时或灯光动作，实物效果待验证。"
                    "硬件与动作表不匹配必须阻断，不能仅因没有固件拒绝匹配的硬件。"
                ),
            }
        return {
            "kind": "states",
            "actions": "只执行已核对的按下、松开、灯光和定时状态表。",
        }
    return {
        "kind": "wiring",
        "actions": "本轮验收 PCB 电路。逐项核实器件、实接引脚和禁止条件。程序动作和实物效果标为待验证，不能以未生成程序或外壳为由拒绝可用的硬件连接。",
    }


def binding(digest, description, checks, current):
    return fingerprint(digest, description, checks, scope(current))


def excerpts(description):
    """Copy actual user clauses. Never obtain a quote from the model's test plan."""
    return list(
        dict.fromkeys(
            part.strip()
            for turn in description.split("；补充：")
            for part in re.split(r"[。！？，,；;!?\n]", turn)
            if 2 <= len(part.strip()) <= 120
        )
    )


def source_options(description):
    """Give the reviewer fixed references to the actual conversation only."""
    choices = []
    for turn in description.split("；补充："):
        for raw in re.split(r"[。！？，,；;!?\n]", turn):
            clause = raw.strip()
            # A reference may overlap the preceding one, never cross turns.
            for i in range(0, len(clause), 120):
                start = min(i, max(0, len(clause) - 120))
                choices.append(clause[start : start + 120].strip())
    choices = list(
        dict.fromkeys(x for x in choices if len(x) >= 2 and re.search(r"\w", x))
    )
    return {
        **{f"Q{i}": value for i, value in enumerate(choices, 1)},
        "design": ORIGINS["design"],
        "test": ORIGINS["test"],
    }


POWER = re.compile(
    r"供电|电源|受电|上电|接电|通电|电池|电压|电流|充电|压差|极性|反接|插电|带电|"
    r"伏特|\d\s*(?:伏|[mμ]?[va](?![a-z]))|(?<![a-z])(?:usb|dc|ac|power|battery|voltage|polarity)(?![a-z])",
    re.IGNORECASE,
)
PRECAUTION = re.compile(
    r"待定|未定|未(?:指定|确定|明确|确认|核实)|(?:上|通|接)电前|(?:先|须|需)核[实对验]|"
    r"(?:再|不|勿|禁止)(?:直接)?(?:上|通|接)电|确认.{0,8}安全|"
    r"before (?:connecting|applying) power|power (?:is )?(?:undecided|unspecified)",
    re.IGNORECASE,
)


def source_limits(checks, options):
    """An inferred power precaution needs its own evidence, not a product name."""
    direct = [
        key
        for key, clause in options.items()
        if key.startswith("Q") and POWER.search(clause)
    ]
    return {
        str(n): ["test", *direct]
        for n, check in enumerate(checks, 1)
        if POWER.search(check) and PRECAUTION.search(check)
    }


def resolve_sources(answer, options):
    """Expand explicit choices, never infer attribution from the acceptance text."""
    require(
        type(answer) is dict and type(answer.get("coverage")) is list,
        "请逐项提交 coverage 和 source_options 中的来源编号",
    )
    coverage = []
    for row in answer["coverage"]:
        require(
            type(row) is dict
            and type(row.get("source")) is str
            and row["source"] in options
            and "origin" not in row
            and "quote" not in row,
            "每项 coverage.source 只能选 source_options 中一个 Q 编号、design 或 test，不能另写引文",
        )
        item = dict(row)
        key = item.pop("source")
        if key in ("design", "test"):
            item.update(origin=key, quote="")
        else:
            item.update(origin="user", quote=options[key])
        coverage.append(item)
    return {**answer, "coverage": coverage}


def remind(description, rows):
    """Return every misattribution at once, within the same repair budget."""
    invalid = []
    turns = description.split("；补充：")
    for row in rows:
        quote = row["quote"]
        if row["origin"] == "user" and not (
            type(quote) is str
            and 2 <= len(quote) <= 120
            and quote.strip() == quote
            and re.search(r"\w", quote)
            and any(quote in turn for turn in turns)
        ):
            invalid.append(str(row["check"]))
    require(
        not invalid,
        "验收项 "
        + "、".join(invalid)
        + " 引文不在用户原话中。逐项对照 user_excerpts，缺少用户依据的设计和验证条件应填 design 或 test 并留空 quote。",
    )


# Positive requests, separate from an output level measurement, noise limit
# or a negative constraint. Scope these to the actual one-shot renderer.
LEVEL = r"(?:音量(?:大小)?|声音大小|响度)"
ADJUST = r"(?:调节|调整|调大|调小|调高|调低|增减|改变|控制)"
VOLUME = re.compile(
    rf"{LEVEL}(?:应|需|要|必须|支持|是)?(?:能够|可以|能不能|可不可以|能|可)?"
    rf"(?:自己|手动|自由|随时|独立|由用户|用按键|用旋钮)?"
    rf"(?:{ADJUST}|调(?!试)|旋钮|按键|键|多档|分档|加减|[+-])"
    rf"|(?:{ADJUST}|调)(?:一下|耳机|播放|输出|鼓声|总体|整体)?的?{LEVEL}"
    r"|\b(?:adjust(?:able)?|change|vary|control|raise|lower)\s+(?:the\s+)?volume\b"
    r"|\bvolume\s+(?:control|knob|buttons?|adjustment|up|down|is adjustable)\b",
    re.IGNORECASE,
)
NEGATED = re.compile(
    r"(?:不要|不需要|不要求|不必|不支持|不提供|无需|没有|禁止|取消|不能|勿|别|不用|无|不含|不带|不设|"
    r"\bno|\bwithout|\bnot|\bdon't)(?:再|另外|任何|提供|支持|添加|设置|配备|加|做|用|有|用户|一个|可|手动|耳机|输出|播放|\s){0,6}$",
    re.IGNORECASE,
)


def requests_level(text):
    return any(
        not NEGATED.search(text[max(0, m.start() - 32) : m.start()])
        and not re.match(r"(?:就)?(?:不需要|不用|无需|除外|取消)", text[m.end() :])
        for m in VOLUME.finditer(text)
    )


def require_supported(description, kind):
    if kind in ("voices", "pcb_voices"):
        require(
            not requests_level(description),
            "用户要求调节音量，当前短音程序只有固定限幅。保留原要求，不能把固定增益、烧录前修改或外接耳机自带控制算作实现。",
        )


def validate(rows, data):
    """Check exact attribution independently of the proposed evidence and pin edits."""
    description = data["description"]
    kind = data["action_scope"]["kind"]
    require_supported(description, kind)
    remind(description, rows)
    limits = {}
    if "source_limits" in data:
        options = source_options(description)
        limits = source_limits(data["checks"], options)
        require(
            data["source_limits"] == limits and data.get("source_options") == options,
            "接电安全检查的用户原话依据与原始验收项不符",
        )
    quoted = False
    for row in rows:
        check = data["checks"][row["check"] - 1]
        origin, quote, extra = (row[k] for k in ("origin", "quote", "extra"))
        label = f"验收项 {row['check']} "
        if choices := limits.get(str(row["check"])):
            require(
                origin == "test"
                or (
                    origin == "user"
                    and any(quote == options[k] for k in choices if k.startswith("Q"))
                ),
                label
                + "涉及接电前核对，所引文字不能支持供电条件。按 source_limits 选择直接依据，没有依据须选 test。保留完整安全检查。",
            )
        require(
            type(origin) is str
            and origin in ORIGINS
            and type(quote) is str
            and type(extra) is str,
            label + "的来源、用户引文和额外功能必须是规定的字符串",
        )
        if origin == "user":
            quoted = True
        else:
            require(quote == "", label + "设计选择和实测条件不能附上用户引文")
        if extra:
            require(
                2 <= len(extra) <= 120
                and extra.strip() == extra
                and extra in check
                and extra not in description
                and re.search(r"[\w\u3400-\u9fff]", extra),
                label + "额外功能须逐字来自对应的验收文字，不能转移用户要求",
            )
        if requests_level(check):
            if requests_level(description):
                require(not requests_level(extra), label + "用户的音量调节要求必须保留")
            elif kind in ("voices", "pcb_voices"):
                require(
                    requests_level(extra),
                    label
                    + "请核对实际音色表和用户原话，标出未经要求也未实现的音量调节，保留安静和耳机输出要求",
                )
    require(quoted, "缺少可追溯到用户原话的验收项，不能只验收设计者的假设")


def summary(entry):
    """Publish only classification and limits. Do not export conversation excerpts."""
    if entry.get("draft_checks", 0) < 11:
        return {}
    return {
        row["check"]: {
            "origin": row["origin"],
            "extra": bool(row["extra"]),
            "physical_verified": False,
        }
        for row in entry["response"]["coverage"]
    }


def desk_checks(decision, manifest):
    """Join a verified local review to its readback. Never add prose to the ZIP."""
    record = decision["system_record"]
    last = record["model_reviews"][-1]
    if last.get("draft_checks", 0) < 11:
        return None
    coverage = last["response"]["coverage"]
    remind(record["description"], coverage)
    by_id = {item["check"]: item for item in coverage}
    checks = record["plan"]["checks"]
    actual = manifest["acceptance"]
    require(
        len(actual) == len(coverage) == len(by_id) == len(checks)
        and [row["check"] for row in actual] == list(range(1, len(checks) + 1)),
        "验收项编号与当前工程不符",
    )
    entries = []
    for row in actual:
        key = row["check"]
        item = by_id[key]
        require(
            item["origin"] == row["origin"]
            and bool(item["extra"]) is row["extra"]
            and (item["origin"] == "user" or item["quote"] == ""),
            "验收依据与原工程不符",
        )
        entries.append(
            {
                "check": key,
                "source": ORIGINS[item["origin"]],
                "quote": item["quote"],
                "goal": checks[key - 1],
                "extra": item["extra"],
                "assessment": item["evidence"],
            }
        )
    return {
        "items": entries,
        "revisions": [
            step["text"] for step in decision.get("pcb_revision", {}).get("steps", [])
        ],
        "board_mm": manifest["board"]["board_mm"],
        "thickness_mm": manifest["process"]["nominal_mm"],
    }
