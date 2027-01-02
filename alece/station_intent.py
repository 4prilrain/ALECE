"""Conservative Chinese input contract. Models suggest feature deltas, never files or actions."""

import re
from unicodedata import normalize

from . import board_layers, providers
from .intent import clean

FIELDS = {
    "decision": ["propose", "clarify", "unsupported"],
    "light": ["add", "remove", "keep"],
    "serial": ["add", "remove", "keep"],
}
FORMAT = {
    "type": "object",
    "additionalProperties": False,
    "required": list(FIELDS),
    "properties": {k: {"type": "string", "enum": v} for k, v in FIELDS.items()},
}
PROMPT = """判断桌面环境监测站的首建或改版需求。只输出 JSON 对象，字段为 decision、light、serial，禁止执行指令。
previous 为 null 表示新建，不是缺失信息。基础方案自带温湿度测量和小屏幕。明确要基础功能就是完整需求，即使没有提到任何选配，也应 propose，不要追问选配。
previous 为对象表示修改已有设计。light 是光照传感器，serial 是需转换器的调试串口。两项分别填 add（明确需要）、remove（明确不要）、keep（未提及）。新建时 keep 代表默认不加，修改时代表保持原状。明确只保留基础功能时两项都 remove。
decision 只有三种：明确且支持用 propose；影响设计的歧义或冲突才用 clarify；不支持的附加条件用 unsupported。只说连接电脑需澄清串口选择，若已有 question 和 answer，按用户答复判断。USB-C 只供电，不能传数据。不得忽略附加条件。"""

# Keep the first-turn contract unchanged. A reply resolves only the question we asked.
FOLLOWUP_PROMPT = (
    PROMPT
    + """
这是已回答的追问。description 是原话，question 是系统提出的问题，其中的能力说明不是用户的新要求。question_id 指明问的是基础方案（basic）、光照（light）或调试串口（serial）。
answer 是用户最后的选择：yes 表示需要该项，no 表示不需要该项。仅对被问到的这一项，以答复为准，不因原话中的同一歧义再次追问。其他条件仍按原话独立判断。"""
)


def parse(value):
    if (
        not isinstance(value, dict)
        or set(value) != set(FIELDS)
        or any(value[k] not in choices for k, choices in FIELDS.items())
    ):
        raise ValueError("环境站需求格式不符。")
    return value


# Matching a single keyword never grants permission to discard the rest of a request.
# Longest meaningful phrases come before fillers. A negative applies to a coordinated list.
_TERMS = {
    "stack": r"(?:pcb\s*)?(?:4|四)\s*铜?层(?:\s*(?:pcb板?|板))?",
    "light": r"光照(?:强度|度|传感器)?|光线(?:强度|亮度)?|亮不亮|明暗|照度|测光|亮度传感器|bh1750",
    "serial": r"调试串口|串口(?:调试|接口|输出)?|uart|串行接口",
    "computer": r"(?:电脑|计算机|pc)(?:端)?",
    "climate": r"温度(?:和|与|及|、)湿度|温湿度(?:传感器|计)?|温度|湿度|室温|空气湿度|冷热",
    "screen": r"显示屏|小?屏幕|小屏|oled(?:屏)?|显示器",
    "station": r"(?:桌面)?环境(?:监测|检测|监控)?站|桌面气象站",
    "negative": r"不再(?:需要|想要|要|用)?|不(?:想要|想|需要|要|用|加|带|接|保留|装|显示|看|连|测)|取消|去掉|移除|删掉|删除|去除|拿掉|关闭|无|别(?:加|装|要|带)",
    "positive": r"再加上?|预留|新加|加上?|增加|添加|新增|需要|想要|想看|还要|要|带上?|配上?|装上?|保留|开启|启用|接上?",
    "only": r"只(?:想|需要|要|用)?",
    "break": r"[，,。；;！!]|但(?:是)?|不过|另外|然后",
    "neutral": r"我(?:们)?|帮(?:我)?|请|想|希望|做|制作|设计|弄|搭|放在|放|能不能|可以|都|最好|能够|能|可|用来|用于|用|在|一个|一个小|个|一台|一块|一款|新的|这版|原来|原有|原本|这次|现在|再|还|也|并且|以及|同时|桌面上?|书桌上?|桌上|室内|家里|房间里?|空气|小设备|设备|小|告诉我|把|查看|看到|看看|看|显示|测量|监测|检测|测|读数|多少|数据|通过|传到|发送到|送到|连接到?|连到?|接到|给|到|上|接口|功能|模块|传感器|的|就行|即可|就好|吧|一下|[和与及并跟、+\s]",
}
_TOKEN = re.compile("|".join(f"(?P<{key}>{pat})" for key, pat in _TERMS.items()))
_LIMITS = (
    (
        r"usb[^,。;!?\n]*(?:数据|传输|传送|通信|通讯|串口|电脑|连接)|(?:电脑|数据|通讯|通信)[^,。;!?\n]*usb",
        "USB-C 目前只供电，不能传数据。若接受另配转换器，请改为“加串口”。",
    ),
    (
        r"预算|价格|成本|元|块钱|[¥￥$]|便宜|限价",
        "尚未查价，无法承诺预算。请先去掉价格条件，或等有报价后再设计。",
    ),
    (
        r"地址|0x[0-9a-f]+|毫安|\d\s*(?:ma|a|v|伏|瓦|w)\b|引脚|脚位|(?:pa|pb)\d|功耗|电流|上拉|供电",
        "本版不能改器件地址、引脚或供电参数。请先核对约束，不能忽略后生成。",
    ),
    (
        r"蓝牙|无线|wi-?fi|电池|充电|联网|报警|闹钟|蜂鸣|存储|记录|时钟|气压|二氧化碳|co2|pm2|触摸|彩屏|电子墨水|背光|风扇|外壳|按键|下单|投产|打样|usb",
        "包含本版不支持的功能。仅支持小屏温湿度、可选光照和调试串口；不会略过额外要求。",
    ),
)
LABELS = {
    "light": "光照",
    "serial": "调试串口",
    "computer": "电脑连接",
    "climate": "温湿度",
    "screen": "屏幕",
}


def _stop(message):
    return {"state": "unsupported", "message": message}


def _ask(key, message):
    return {
        "state": "clarify",
        "message": message,
        "question": {"id": key, "choices": [] if key == "rewrite" else ["yes", "no"]},
    }


def local(text, revision, answer=None):
    text = normalize("NFKC", clean(text)).lower()
    for pattern, message in _LIMITS:
        if re.search(pattern, text):
            return _stop(message)
    # Only reverse an entire, delimited phrase: “把串口去掉” but never “保留串口不要光照”.
    text = re.sub(
        r"(^|[,。;!]|但是|但)(?:把)?((?:光照|调试串口|串口)(?:[和与、](?:光照|调试串口|串口))?)(?:都|也)?(?:不要|去掉|删掉|取消|关掉|不需要)(?:了)?(?=$|[,。;!]|但)",
        r"\1去掉\2",
        text,
    )
    seen = {k: set() for k in LABELS}
    negative = only = station = pending = False
    pos = 0
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if not match:
            return _stop(
                "有一部分要求暂时无法确认。请分别说明温湿度、屏幕、光照和串口的需要，其他要求不会被自动忽略。"
            )
        pos = match.end()
        kind = match.lastgroup
        if kind == "stack":
            # The dedicated station template always has four copper layers.
            # Keep the original request for the model and the saved decision.
            if negative or board_layers.requested(text) != 4:
                return _stop("环境站仅支持明确的四层板，请核对层数要求。")
        elif kind in ("positive", "negative"):
            if negative and pending:
                return _ask(
                    "rewrite", "这句话有多重否定，请分开说明要增加和去掉的功能。"
                )
            pending = True
            negative = kind == "negative"
        elif kind == "break":
            if pending and negative:
                return _ask("rewrite", "请在“不需要”之后写明具体功能。")
            negative = pending = False
        elif kind == "only":
            only = True
        elif kind == "station":
            if negative:
                return _stop("目前只能规划桌面环境监测站。")
            station = True
            pending = False
        elif kind in seen:
            seen[kind].add(not negative)
            pending = False
    if pending and negative:
        return _ask("rewrite", "请把否定词放在对应功能前，例如“不要串口”。")
    if not any(seen.values()) and not station:
        return _ask("rewrite", "想做什么？可以试试“我想在书桌上看温湿度”。")
    if False in seen["climate"] or False in seen["screen"]:
        return _stop("这版固定使用小屏幕和温湿度模块，无法去掉其中一项。")
    if only and not seen["climate"] and not revision:
        return _stop("不能仅保留附加功能。基础版包括温湿度和小屏幕。")
    if seen["computer"] and not seen["serial"]:
        if True in seen["computer"] and len(seen["computer"]) == 1:
            seen["serial"].update([True, False])
        else:
            seen["serial"].update(seen["computer"])
    elif (False in seen["computer"] and True in seen["serial"]) or (
        True in seen["computer"] and False in seen["serial"]
    ):
        return _ask("rewrite", "电脑连接和串口的要求不一致，请重新说明。")
    questions = []
    if not revision and not seen["climate"]:
        questions.append(
            ("basic", "要用小屏幕显示温度和湿度吗？这是目前支持的基础方案。")
        )
    for key in ("light", "serial"):
        if len(seen[key]) > 1:
            questions.append(
                (
                    key,
                    "需要调试串口吗？连接电脑需另配串口转换器，USB-C 只能供电。"
                    if key == "serial"
                    else "需要测量光照吗？这会增加一个外接模块。",
                )
            )
    if len(questions) > 1:
        return _ask(
            "rewrite", "有多处要求待确认，请分别说明是否要温湿度、光照和调试串口。"
        )
    if questions:
        key, msg = questions[0]
        if answer is None:
            return _ask(key, msg)
        if answer not in ("yes", "no"):
            raise ValueError("请选择是或否。")
        if key == "basic":
            if answer == "no":
                return _stop("本版必须保留显示温湿度的小屏幕。")
        else:
            seen[key] = {answer == "yes"}
    elif answer is not None:
        raise ValueError("这条需求没有待回答的问题，请重新预览。")
    delta = {"decision": "propose"}
    for key in ("light", "serial"):
        delta[key] = (
            "add"
            if True in seen[key]
            else "remove"
            if seen[key] or (only and seen["climate"])
            else "keep"
        )
    return {"state": "parsed", "delta": delta}


def suggest(provider, text, previous, answer, key):
    """Used by both preview and the opt-in two-case live check."""
    history = {"description": clean(text), "previous": previous}
    if answer is not None:
        pending = local(text, previous is not None)
        if answer not in pending.get("question", {}).get("choices", []):
            raise ValueError("答复没有对应的可选问题，请重新预览。")
        history["question_id"] = pending["question"]["id"]
        history["question"] = pending["message"]
    history["answer"] = answer
    decision, meta = providers.request(
        provider,
        history,
        key,
        parse=parse,
        prompt=FOLLOWUP_PROMPT if answer is not None else PROMPT,
        schema=FORMAT,
        name="station_intent",
    )
    return {"decision": decision, "meta": meta}


def interpret(text, previous, answer=None, provider=None, *, receipt=None):
    if provider is not None and (
        not isinstance(provider, str)
        or (provider not in providers.TARGETS and not providers.is_profile(provider))
    ):
        raise ValueError("未知模型渠道。")
    if answer is not None and answer not in ("yes", "no"):
        raise ValueError("请回答当前问题或重新描述。")
    text = clean(text)
    result = local(text, previous is not None, answer)
    if result["state"] != "parsed" or not provider:
        if receipt is not None:
            raise ValueError("本地方案不应附带模型回执。")
        return result
    if receipt is None:
        receipt = suggest(
            provider, text, previous, answer, providers.credential(provider)
        )
    meta = receipt["meta"]
    if (
        set(receipt) != {"decision", "meta"}
        or set(meta)
        != {
            "provider",
            "requested",
            "returned",
            "input_tokens",
            "output_tokens",
            "elapsed_ms",
        }
        or meta["provider"] != provider
        or not providers.valid_receipt(provider, meta["requested"], meta["returned"])
        or not all(
            meta[k] is None or type(meta[k]) is int and meta[k] >= 0
            for k in ("input_tokens", "output_tokens", "elapsed_ms")
        )
    ):
        raise ValueError("模型回执与选择的渠道不一致。")
    if parse(receipt["decision"]) != result["delta"]:
        return {
            **_ask(
                "rewrite", "模型与本地核对结果不一致。请明确说要增加或去掉哪些功能。"
            ),
            "model": receipt,
        }
    return {**result, "model": receipt}
