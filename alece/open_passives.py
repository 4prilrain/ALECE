"""Evidence for a spare bias resistor. A model edit, never an inferred connection."""

import re

from . import (
    bias_review,
    board_modules,
    branch_review,
    electrical,
    som_catalog,
    trusted_parts,
)
from .circuit import fields, require
from .synthesis import STRING, array, obj

GROUP = "悬空偏置电阻"
PROMPT = """
local.open_passives 是实查两端器件中存在 NC 的位号，单独的占位网也没有连到负载。只修单端网不能解决这些断路。逐件复核原用途及其实际电流通路，禁止删除、两端同网或直接跨电源和地。
若有 passive_review，先从 connections 逐脚复读 address.pin、fixed、open 与 sample。原稿 issues 或物料用途不是接线依据，不能把独立的单端网误认为地址脚仍未接线。独立核对原地址选择脚的实接是否已满足固定模式、总线及地址要求，再判断原有悬空电阻能否承担另一处未满足的独立偏置。不得改变原已选地址、按钮、供电端或另增重复上拉。
选择复用时在 changes 只改该电阻的悬空端，before 填原网名（空脚填 NC），active=-1，role 说明新用途。用同一条 fix 的 pins 列出原地址选择脚、电阻悬空端和新偏置对应的主控脚，说明原功能为何保持及按键按下和释放电平。主控脚和原地址脚原有接线不得改变。不要在 add_pulls 重复申请。
其余单端网仍须一并修复。不能证明所有功能保留时，将未解决的问题逐项列为 block，不能推迟到实测或只列 verify。
"""


SELECTOR = array(
    obj(
        pin=STRING,
        original_net=STRING,
        supply_pin=STRING,
        level={"type": "integer"},
        address_7bit={"type": "integer"},
        switch=STRING,
        released={"type": "integer"},
        held={"type": "integer"},
    )
)

SELECTOR_PROMPT = """
先独立读取实查器件和 draft.connections。original_assertions_to_challenge 是初稿的推测，其中的接线和改线建议都可能有误。网络名相似不代表导通。对照两个端点各自的原网络、实际相连的负载、独立下载键和器件选址表。
另交 selector_states 数组一行，字段为 pin（选址物理脚）、original_net（该脚在原表中的网络）、supply_pin（资料规定的选址参考电源物理脚）、level（原选址电平 0/1）、address_7bit（按器件资料独立计算十进制七位地址，非读写字节）、switch（实际维护按键位号）、released 和 held（修订后松开与按下时主启动脚预期电平，各为整数 0/1）。无法证明就明确 block。
"""

ADDRESS_BITS = array(obj(**SELECTOR["items"]["properties"], address_bits=STRING))
ADDRESS_PROMPT = """
本次 selector_states 每项还须提交 address_bits 字符串。先按 passive_review.address.encoding 查两线模式的位定义，从实际选址脚与参考电源关系判定 x。按高位在前填写恰好七位二进制数字，保留前导零，不附加读写位。把同一串二进制数转换为十进制整数 address_7bit，再检查末位与选址电平一致。不能照搬基础地址、其他模式或上一轮的数字。
"""


def verify_selector(facts, rows, table):
    """Derive the address from the matched part and the original wiring alone."""
    require(type(rows) is list and len(rows) == 1, "缺少独立的选址与维护键状态复核")
    row = rows[0]
    address = facts["address"]
    encoded = "encoding" in address
    schema = ADDRESS_BITS if encoded else SELECTOR
    fields(row, *schema["items"]["properties"])
    verify_address(facts, row, table)
    require(
        type(row["released"]) is int
        and type(row["held"]) is int
        and row["switch"] == facts["contact"]
        and row["released"] == 1
        and row["held"] == 0,
        "维护键的真实触点或两个采样状态不符",
    )


def verify_address(facts, row, table):
    """Reject an address inferred from prose, a dangling net, or a read/write byte."""
    address = facts["address"]
    encoded = "encoding" in address
    pin = address["pin"]
    owner = pin.split(".")[0]
    matches = [
        (model, lock)
        for model, lock in trusted_parts.LOCKS.items()
        if lock.code == address["code"]
        and electrical.CODECS.get(model, {}).get("static_address")
    ]
    require(len(matches) == 1, "选址器件实查身份不唯一")
    model, lock = matches[0]
    profile = electrical.CODECS[model]
    config = profile["static_address"]
    labels = {owner + "." + str(i): v for i, v in enumerate(lock.pins, lock.first)}
    supply = row["supply_pin"]
    require(
        row["pin"] == pin
        and labels.get(pin) == config["selector"]
        and row["original_net"] == address["net"] == table[pin]
        and type(supply) is str
        and labels.get(supply) == config["supply"]
        and table.get(supply) == facts["rail"]
        and table[pin] in ("GND", table[supply]),
        f"选址声明与原表不符。重新对照 {pin} 和资料规定的参考电源脚，区分电阻孤网与实际选址网络",
    )
    level = int(table[pin] == table[supply])
    if encoded:
        encoding = config["encoding"]
        pattern = encoding["pattern_msb_first"]
        require(
            address["encoding"] == encoding
            and re.fullmatch(r"[01]{6}x", pattern)
            and int(pattern[:-1], 2) * 2 == profile["address_base"],
            "两线地址位定义与器件资料不符",
        )
        bits = row["address_bits"]
        require(
            type(bits) is str
            and bits == pattern.replace("x", str(level))
            and row["level"] == level,
            f"核对 {pin} 与 {supply} 的原网络，按两线模式 {pattern} 逐位计算 address_bits，末位取决于实际选址，不含读写位",
        )
        require(
            type(row["address_7bit"]) is int and int(bits, 2) == row["address_7bit"],
            "address_7bit 与提交的 address_bits 数值不一致。按二进制位权重算十进制，不得截去选址位或加入读写位",
        )
    require(
        all(type(row[k]) is int for k in ("level", "address_7bit"))
        and row["level"] == level
        and row["address_7bit"] == profile["address_base"] + level,
        "按固定选址的实际电平核实七位总线地址，不能使用读写字节",
    )


def direct_role(role, model, ref, config, *, topology=False, implied_bit=False):
    """Accept only an explicitly assigned static connection, with no extra role."""
    if topology:
        # Parse the owner, labelled terminal, positive connection and purpose
        # separately. A polarity, another use or a qualifier cannot be discarded.
        prefix = re.match(
            rf"^(?:{re.escape(model)}|{re.escape(ref)})\s*"
            rf"{re.escape(config['selector'])}(?:\s*引?脚)?",
            role.strip(),
            re.IGNORECASE,
        )
        if not prefix:
            return False
        rest = re.sub(r"\s+", "", role.strip()[prefix.end() :]).rstrip("。.")
        address = r"(?:(?:I2C|I²C|两线|双线)(?:总线)?)?(?:地址(?:选择)?|选址)(?:引?脚)?"
        purpose = address
        connection = rf"(?:直)?接(?:至|到)?{re.escape(config['supply'])}"
        # A trailing address-bit assertion is a constraint. Only consume it
        # if the source explicitly maps this selector to the low bit and the
        # supply selects high. Actual level, bus and encoding are checked again.
        encoding = config.get("encoding", {})
        bit = config.get("address_bit")
        if (
            bit
            and re.fullmatch(r"[01]{6}x", encoding.get("pattern_msb_first", ""))
            and config.get("supply_level") == 1
        ):
            suffix = rf"[，,]?{re.escape(bit)}[=＝]1"
            if implied_bit and len(config.get("bus", ())) == 2:
                # Only one selectable bit in this seven-bit encoding, bound to
                # the verified supply level above. Never consume a full address.
                suffix += r"|位(?:为|[=＝])1"
            address += rf"(?:{suffix})?"
        # Exactly one static connection, optionally qualified by its bus role.
        return bool(
            re.fullmatch(
                rf"(?:{address})?固定{connection}|{address}{connection}|"
                rf"(?:{purpose})?(?:固定)?{connection}[，,]?(?:以|用于)?固定{address}|"
                rf"固定{address}[，,]?{connection}",
                rest,
                re.IGNORECASE,
            )
        )
    return bool(
        re.fullmatch(
            rf"(?:{re.escape(model)}|{re.escape(ref)})\s*{re.escape(config['selector'])}\s*"
            rf"(?:引?脚)?\s*(?:(?:I2C|I²C|两线|双线)?\s*(?:地址(?:选择)?|选址)(?:引?脚)?)?\s*"
            rf"固定(?:直)?接(?:至|到)?\s*{re.escape(config['supply'])}[。.]?",
            role.strip(),
            re.IGNORECASE,
        )
    )


def address_pull_role(role, model, ref, config):
    """A dedicated high address strap. Never infer this from a net name."""
    subject = rf"(?:{re.escape(model)}|{re.escape(ref)}){re.escape(config['selector'])}"
    purpose = r"(?:(?:I2C|I²C|两线|双线)(?:总线)?)?(?:地址(?:选择)?|选址)"
    return bool(
        re.fullmatch(
            rf"{subject}(?:引?脚)?{purpose}(?:引?脚)?上拉(?:至|到){re.escape(config['supply'])}[。.]?",
            re.sub(r"\s+", "", role),
            re.IGNORECASE,
        )
    )


def fixed_address(record, items, catalog, role, rail, *, revised_pull=False):
    """A statically wired selector on an observed two-wire bus has no missing load."""
    owners = [
        p for p in items if electrical.CODECS.get(p["mpn"], {}).get("static_address")
    ]
    controllers = [p for p in items if p["mpn"] in som_catalog.CATALOG]
    if len(owners) != 1 or len(controllers) != 1:
        return None
    owner, chip = owners[0], controllers[0]
    model, ref = owner["mpn"], owner["ref"]
    row = catalog[owner["code"]]
    profile = electrical.CODECS[model]
    config = profile["static_address"]
    label = config["selector"]
    flags = (record.get("review_inputs") or [{}])[-1]
    explicit = bool(
        flags.get("branch_isolation")
        and direct_role(
            role,
            model,
            ref,
            config,
            topology=flags.get("selector_topology"),
            implied_bit=flags.get("draft_checks", 0) >= 25,
        )
    )
    if revised_pull:
        # An actual model decision is checked by bill_review. Do not reinterpret
        # an unchanged pull as an unused part in any other repair path.
        if not address_pull_role(role, model, ref, config):
            return None
        explicit = True
    # A bus name qualifies the address, not the electrical connection. Retain
    # the narrow historical vocabulary when replaying pre-observation receipts.
    if len(config["bus"]) == 2 and (record.get("review_inputs") or [{}])[-1].get(
        "selector_checks"
    ):
        role = re.sub(
            r"(?:I\s*(?:2|²|I)\s*C|两线|二线|双线)\s*(?:总线)?\s*(?=地址)",
            "总线",
            role,
            flags=re.IGNORECASE,
        )
    if (
        model not in trusted_parts.LOCKS
        or not electrical.observed_part(owner, row)
        or not trusted_parts.matches(model, row)
        or owner["footprint"] != trusted_parts.CONTACT_FOOTPRINTS.get(model)
        or not explicit
        and not re.fullmatch(
            rf"(?:{re.escape(model)}|{re.escape(ref)})\s*(?:{re.escape(label)}\s*(?:引?脚)?\s*)?"
            rf"(?:(?:控制模式|模式|地址选择|地址)\s*固定偏置(?:电阻)?|地址选择\s*固定接\s*{re.escape(config['supply'])}|固定接\s*{re.escape(config['supply'])}\s*[，,]?\s*(?:设定|确定|选择|设置)(?:控制|总线|通信)?地址)",
            role,
            re.IGNORECASE,
        )
        or re.search(
            rf"地址|选址|片选|控制模式|切换模式|固定偏置|{re.escape(model)}|\b{re.escape(label)}\b|"
            r"SPI|address|select|bias|resistor|保留|不可|不能改|仅限|维持|不动",
            record["description"],
            re.IGNORECASE,
        )
    ):
        return None
    named = electrical.named(owner)
    state = named[label]
    if (
        named[config["supply"]] != rail
        or state not in ("GND", rail)
        or any(named[n] != "GND" for n in profile["grounds"])
        or any(named[n] != rail for n in profile["supply"])
    ):
        return None
    if ("固定接" in role or explicit) and state != rail:
        return None
    bus = {}
    for line in config["bus"]:
        net = named[line]
        if (
            not net
            or net in ("GND", rail)
            or list(owner["pins"].values()).count(net) != 1
            or list(chip["pins"].values()).count(net) != 1
        ):
            return None
        loads = [
            p for p in items if p not in (owner, chip) and net in p["pins"].values()
        ]
        if len(loads) != 1:
            return None
        pull = loads[0]
        if not (
            set(pull["pins"].values()) == {rail, net}
            and electrical.verified_resistor(
                pull, catalog[pull["code"]], "10kΩ", existing=True
            )
        ):
            return None
        bus[line] = net
    if len(set(bus.values())) != len(config["bus"]):
        return None
    pad = next(n for n, name in owner["labels"].items() if name == label)
    return {
        "pin": f"{ref}.{pad}",
        "label": label,
        "net": state,
        "code": owner["code"],
        "bus": bus,
        "source": config["source"],
        **(
            {"encoding": dict(config["encoding"])}
            if (record.get("review_inputs") or [{}])[-1].get("address_checks")
            else {}
        ),
    }


def inspect(record, raw, *, existing=False):
    """Offer only an unused terminal with an independently proved original function."""
    catalog, items = branch_review.inventory(record, raw)
    parts = {p["ref"]: p for p in items}
    dangling = board_modules.open_passives(parts)
    flags = (record.get("review_inputs") or [{}])[-1]
    if flags.get("bias_proposals"):
        return {}
    singles = {}
    if flags.get("endpoint_checks"):
        owners = {}
        for p in items:
            for v in p["pins"].values():
                if v:
                    owners.setdefault(v, []).append(p["ref"])
        singles = {
            refs[0]: v
            for v, refs in owners.items()
            if len(refs) == 1 and re.fullmatch(r"R\d+", refs[0])
        }
        if flags.get("series_end_checks") and len(singles) > 1:
            protected, _ = branch_review.feedthrough_evidence(record, raw)
            for pin, net in protected.get("open_series", {}).items():
                ref = pin.split(".")[0]
                if singles.get(ref) == net:
                    del singles[ref]
        dangling = sorted(set(dangling) | set(singles))
    if len(dangling) != 1:
        return {}
    ref = dangling[0]
    part = parts[ref]
    rails = electrical.source_rails(parts)
    if (
        len(rails) != 1
        or not electrical.verified_resistor(
            part, catalog[part["code"]], "10kΩ", existing=existing
        )
        or set(part["pins"].values()) != {singles.get(ref), rails[0]}
    ):
        return {}
    rail = rails[0]
    roles = [r["reason"] for r in record["assignments"] if r["refs"] == [ref]]
    if len(roles) != 1 or not (
        address := fixed_address(record, items, catalog, roles[0], rail)
    ):
        return {}
    if ref in singles:
        owner = address["pin"].split(".")[0]
        if (
            address["net"] != rail
            or singles[ref].upper()
            not in {address["label"].upper(), (owner + "_" + address["label"]).upper()}
            or any(s["pin"].startswith(ref + ".") for s in raw["signals"])
        ):
            return {}
    topology = {}
    if ref in singles and flags.get("selector_topology"):
        # Reassignment and withdrawal must prove the same original function.
        # Import here because selector_review also uses the address decoder.
        from . import selector_review

        link = selector_review.inspect(record, raw)
        if (
            not link
            or "alias" in link
            or link["ref"] != ref
            or link["address"] != address
        ):
            return {}
        topology = {"topology": link["topology"]}
    options = bias_review.inspect(record, raw, existing=existing)
    sites = {
        p: s
        for p, s in options.get("candidates", {}).items()
        if not s.get("from_nc")
        and s.get("download_level") == 0
        and len(s["loads"]) == 1
    }
    if len(sites) != 1 or part["code"] not in options["inspected"]:
        return {}
    pin, site = next(iter(sites.items()))
    leads = {v: ref + "." + k for k, v in part["pins"].items()}
    return {
        "ref": ref,
        "code": part["code"],
        "nominal": part["nominal"],
        "original_role": roles[0],
        "open": leads[singles.get(ref)],
        **({"stub": singles[ref]} if ref in singles else {}),
        "fixed": leads[rail],
        "rail": rail,
        "address": address,
        "sample": pin,
        "contact": site["loads"][0],
        "condition": site["condition"],
        "source": site["source"],
        **topology,
    }


def validate(facts, answer, table):
    """The model must explicitly authorize the use and cite both independent functions."""
    pin, sample = facts["open"], facts["sample"]
    changes = {row["pin"]: row for row in answer["changes"]}
    required = {pin, sample, facts["address"]["pin"]}
    require(
        pin in changes,
        f"缺少 {pin} 的实际修订。逐项对照原接线和 changes，只描述用途不会改变电路",
    )
    require(
        type(changes[pin].get("active")) is int and changes[pin]["active"] == -1,
        f"{pin} 是无源电阻端，active 必须为 -1，不能填按键的触发电平。按下与松开电平写入 fix 的依据",
    )
    require(
        changes[pin]["before"] == facts.get("stub", "NC")
        and changes[pin]["after"] == table[sample]
        and not (required - {pin} | {facts["fixed"]}).intersection(changes)
        and any(
            f["kind"] == "fix" and required <= set(f["pins"])
            for f in answer["findings"]
        )
        and not any(
            type(p) is not dict or p.get("pin") == sample
            for p in answer.get("add_pulls", [])
        ),
        "悬空电阻仍未通过用途核对。须同时保留原地址选择和独立采样条件，以同一条 fix 逐脚列出依据，不得另加重复偏置。",
    )


def guidance(facts, link, state=None):
    text = (
        f"{facts['ref']}（{facts['nominal']}）将 {facts['sample']} 上拉至 {link['rail']}，"
        f"按下 {facts['contact']} 接地。{facts['address']['pin']} 仍接 {link['address_net']}，"
    )
    if state is None:
        return text + "原地址选择不变，启动与下载时序须实测。"
    return (
        text
        + f"按 {state['supply_pin']} 的参考电源核算，七位地址为 0x{state['address_7bit']:02X}。"
        + "预计松开时为高电平，按下时为低电平。须实测选址、启动和下载时序。"
    )


ARCHIVE_PREFIX = "原稿备查（接线建议已由复核结果替代，风险与实测要求仍保留）· "


def corrected(facts, text, note):
    """Replace only claims that contradict the verified selector and pull.

    Match complete, identified clauses, never drop the remaining risks or a
    warning against removal. Net names here belong to the original pin table.
    """
    a = facts["address"]
    pin, label, net, ref, sample, switch = (
        re.escape(v)
        for v in (
            a["pin"],
            a["label"],
            a["net"],
            facts["ref"],
            facts["sample"],
            facts["contact"],
        )
    )
    rail = rf"(?:{net}|{re.escape(facts['rail'])})"
    if "topology" in facts:
        # The role of this exact resistor changed. Keep every linked, original
        # assertion in full, including any separate warning in the same note.
        # Never retire other assertions simply because they mention the rail.
        def mentions(value):
            return re.search(
                rf"(?<![A-Z0-9_]){value}(?![A-Z0-9_])", note, re.IGNORECASE
            )

        if (
            note != text
            and mentions(ref)
            and (
                mentions(re.escape(facts["stub"]))
                or (mentions(pin) and (mentions(label) or re.search("选址|地址", note)))
            )
        ):
            return [text, ARCHIVE_PREFIX + note]
    # A note may suggest several rewires as well as unrelated measurements.
    # Archive the entire mixed claim, and identify which role has been superseded.
    if (
        facts.get("stub")
        and a["net"] == facts["rail"]
        and all(
            re.search(rf"(?<![A-Z0-9_]){value}(?![A-Z0-9_])", note, re.IGNORECASE)
            for value in (pin, ref, re.escape(facts["stub"]), net)
        )
        and re.search(r"未(?:与.{1,24})?(?:合并|同网)|仍为孤网", note)
        and re.search(r"应改为|改接至|建议改接|需改为", note)
    ):
        return [text, ARCHIVE_PREFIX + note]
    selected = rf"{pin}\s*(?:\s*[（(]\s*{label}\s*[）)])?"
    boot = rf"{sample}\s*(?:[（(]\s*(?:GP)?IO\d+\s*[）)])?"
    address_claim = (
        rf"(?:当前|目前|原稿中?)?\s*{ref}\s*将\s*{label}(?:引?脚)?\s*上拉至\s*{rail}|"
        rf"(?:但|而)?\s*{selected}\s*未(?:直接)?连?接(?:至|到)?\s*{net}|"
        rf"(?:必要时|建议|应当|可)?\s*(?:将\s*{selected}\s*直接连?接(?:至|到)?\s*{net}\s*(?:并|后))?"
        rf"\s*(?:删除|移除|去掉|取消)\s*{ref}"
    )
    internal = (
        rf"(?:{boot}\s*)?(?:正常)?(?:启动|上电)(?:时)?(?:仍|仅|只)?"
        r"(?:依赖|依靠|靠|使用)(?:芯片)?内部(?:弱)?上拉"
    )
    # The old note can describe an entire, internally contradictory chain.
    # Match all of it together. A mention of a rail or of a dangling node
    # alone is insufficient to supersede a warning.
    stale_chain = None
    if facts.get("stub") and a["net"] == facts["rail"]:
        stub = re.escape(facts["stub"])
        stale_chain = re.compile(
            rf"^\s*{pin}\s*{label}\s*通过\s*{ref}\s*接\s*{net}\s*[，,]\s*"
            rf"但\s*{pin}\s*网络为\s*{stub}\s*[，,]\s*{ref}\s*另一端为\s*{net}"
            rf"\s*[；;]\s*需在\s*PCB\s*中确认\s*{stub}\s*与\s*{net}\s*实际同网或改为直接连接"
            r"\s*[，,]\s*当前逐脚表保留独立网络名以避免短接\s*(?=[，,；;]|$)",
            re.IGNORECASE,
        )
    matched = False
    kept = []
    for sentence in re.split(r"[。\n]", note):
        if stale_chain and (chain := stale_chain.match(sentence)):
            sentence = sentence[chain.end() :]
            matched = True
        clauses = []
        owns_selector = re.search(
            rf"(?<![a-z0-9_]){pin}(?![a-z0-9_])", sentence, re.IGNORECASE
        )
        owns_boot = re.search(
            rf"(?<![a-z0-9_]){sample}(?![a-z0-9_])", sentence, re.IGNORECASE
        ) and re.search(
            rf"(?<![a-z0-9_]){switch}(?![a-z0-9_])", sentence, re.IGNORECASE
        )
        for clause in re.split(r"[，,；;]", sentence):
            clause = clause.strip()
            if not clause:
                continue
            if (
                owns_selector and re.fullmatch(address_claim, clause, re.IGNORECASE)
            ) or (owns_boot and re.fullmatch(internal, clause, re.IGNORECASE)):
                matched = True
            else:
                clauses.append(clause)
        if clauses:
            kept.append("，".join(clauses) + "。")
    return [text, *kept] if matched else []


def obsolete(facts, note):
    """Do not suppress a note that also mentions an unrelated part or hazard."""
    # A second assertion can contain an independent warning without any
    # designator. Keep mixed notes visible even when their first clause is stale.
    if re.search(r"[。！？!?\n]|\.(?:\s|$)", note.rstrip("。. ")):
        return False
    note = note.upper()
    refs = set(re.findall(r"(?<![A-Z0-9_])[A-Z]{1,3}\d+(?![A-Z0-9_])", note))
    address = facts["address"]["pin"]
    # A complete matched manufacturer number can look like a designator.
    # Exclude it only when this verified library identity owns the selector.
    for model, lock in trusted_parts.LOCKS.items():
        if model in electrical.CODECS and lock.code == facts["address"].get("code"):
            refs.discard(model.upper())
    cited = set(re.findall(r"(?<![A-Z0-9_])[A-Z]{1,3}\d{1,2}\.[A-Z0-9]+", note))
    return bool(
        facts["ref"] in refs
        and refs <= {facts["ref"], address.split(".")[0]}
        and cited <= {address, facts["open"], facts["fixed"]}
        and (
            not facts.get("stub")
            or address in cited
            and (
                facts["stub"].upper() in note
                or facts["address"]["label"].upper() in note
                and "地址" in note
                and "未同网" in note
            )
        )
        and re.search(
            r"未同网|未形成|\bNC\b|悬空|冗余|网络名.{0,14}不一致|未(?:直接)?连到|逐脚表.{0,10}连接缺口",
            note,
        )
        and not re.search(
            r"电流|温升|限值|实测|过压|共用|短路|插拔|额定|风险|安全|烧毁|禁止|冲击|旁路|串扰|电压|波形|时序|警告|失效|开关|声压|耳机|USB|电容|"
            r"温度|发热|功耗|过载|极性|压差|复位|启动|熔丝|纹波|静音|防护|反接|耐压|保护|断电|电源|输出|测试|测量|漏电|浪涌|"
            r"另外|另有|还有|还需|尚需|隐患|待查|可靠性|安全性|误触|异常|超标|余量|极限|安全|整机|"
            r"warning|risk|test|verify|volt|reset|heat|current|boot|power|short|inrush|danger|thermal",
            note,
            re.IGNORECASE,
        )
    )


def verified(facts, items, signals):
    """Verify final levels and every load, including all normally common switch pads."""
    parts = {p["ref"]: p for p in items}
    controls = electrical.service_controls(items)
    state = controls.get(facts["sample"], {})
    ref = facts["ref"]
    part = parts[ref]
    net = state.get("net")
    a = facts["address"]
    owner, pad = a["pin"].split(".")
    chip = parts[facts["sample"].split(".")[0]]
    rail = electrical.named(chip)["3V3"]
    name = electrical.named(parts[owner])
    rule = electrical.CODECS[parts[owner]["mpn"]]
    config = rule["static_address"]
    require(
        a["source"] == config["source"]
        and a["label"] == config["selector"]
        and a["net"] in ("GND", facts["rail"])
        and name[config["supply"]] == rail
        and set(a["bus"]) == set(config["bus"])
        and len({name[k] for k in a["bus"]}) == len(config["bus"]),
        "原始地址选择依据、总线或供电发生变化",
    )
    for k in config["bus"]:
        signal = name[k]
        loads = [
            p
            for p in items
            if p["ref"] not in (chip["ref"], owner) and signal in p["pins"].values()
        ]
        require(
            signal
            and signal not in (rail, "GND")
            and list(chip["pins"].values()).count(signal) == 1
            and list(parts[owner]["pins"].values()).count(signal) == 1
            and len(loads) == 1
            and set(loads[0]["pins"].values()) == {rail, signal}
            and loads[0].get("nominal") == "10kΩ",
            "偏置复核后的控制总线存在断路、额外负载或上拉变化",
        )
    if link := facts.get("topology"):
        bus = {label: name[label] for label in config["bus"]}
        observed = {
            p["ref"] + "." + n: v
            for p in items
            for n, v in p["pins"].items()
            if v in bus.values()
        }
        require(
            observed.keys() == link["bus_pins"].keys()
            and all(
                (net == sig) == (link["bus_pins"][pin] == a["bus"][key])
                for pin, net in observed.items()
                for key, sig in bus.items()
            ),
            "改配电阻后选址总线物理端点或信号方向发生变化",
        )
    require(
        state.get("kind") == "download"
        and state.get("switch") == facts["contact"]
        and "series" not in state
        and net
        and net not in ("GND", rail)
        and parts[owner]["code"] == a["code"]
        and parts[owner]["labels"][pad] == a["label"]
        and parts[owner]["pins"][pad] == ("GND" if a["net"] == "GND" else rail)
        and part["code"] == facts["code"]
        and part["nominal"] == facts["nominal"]
        and part["pins"][facts["fixed"].split(".")[1]] == rail
        and part["pins"][facts["open"].split(".")[1]] == net
        and all(
            pin not in signals for pin in (a["pin"], facts["open"], facts["fixed"])
        ),
        "复核后的电阻、固定选址或独立下载触点与依据不符",
    )
    key = parts[facts["contact"]]
    ends = {facts["open"], facts["sample"]} | {
        key["ref"] + "." + n for n, v in key["pins"].items() if v == net
    }
    require(
        {p["ref"] + "." + n for p in items for n, v in p["pins"].items() if v == net}
        == ends,
        "独立偏置的采样支路存在额外负载或缺少端点",
    )
    return {
        "ref": ref,
        "net": net,
        "rail": rail,
        "ends": sorted(ends),
        "address_net": parts[owner]["pins"][pad],
    }
