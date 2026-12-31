"""Keep model-selected energy storage distinct from the user's power requirements."""

import re

from . import requirements
from .circuit import require


def storage_terms(text):
    """Distinguish onboard energy storage from an external USB source."""
    text = re.sub(
        r"充电宝|(?:手机|平板|USB[- ]?C?)?充电(?:头|器|线|插头)(?:供电|取电)?|"
        r"\b(?:power[ -]?bank|(?:wall|phone|USB[- ]?C?|laptop|mains) charger|charging cable)\b|"
        r"(?:外接|接入|插上)?(?:移动电源|电池盒)的?USB(?:接口)?供电",
        "",
        text,
        flags=re.IGNORECASE,
    )
    storage = r"(?:锂离子|锂|干|纽扣|蓄|可充电)?电池|电芯|锂电(?:池)?|充电(?:管理|电路|功能|芯片)?"
    text = re.sub(
        rf"(?:{storage})(?:\s*(?:、|和|或|以及|及|与)\s*(?:{storage}))+"
        r"(?:都|全部|一律)?(?:不要|取消|去掉|不需要|不用)",
        "",
        text,
    )
    # An exclusion can govern several nouns. Never extend its scope past a
    # clause break or a new request, e.g. “不加显示屏、但要保留电池”.
    exclusion = r"(?:无须|无需|不再需要|取消|撤掉|去掉|移除|禁止|不想要|不需要|不要|不用|不含|不支持|不提供|不带|不装|不设置|不设|不加|不接|不能|不可|不|无|免)"
    noun = r"(?:(?![或及和与但仍却只改再要需可加带配装有接含]|以及|保留|使用|支持|设置|充电|电池|电芯|锂电)[\w-]){1,16}?"
    text = re.sub(
        rf"(?:不设置|不设|不添加|不包括|不采用|不安装|不配备|不要|无需|不需要|不含|不带|不加|不装|不提供|不支持|不连接|不接|无)"
        rf"\s*(?:{noun}\s*(?:、|或|以及|和|与|及)\s*){{1,8}}(?={storage})",
        "不含",
        text,
    )
    text = re.sub(
        rf"{exclusion}"
        rf"\s*(?:再|给|内置|外接|使用|安装|加装|配备|增加|添加|采用|包括|依赖|连接|自带|板载|支持|任何)*\s*"
        rf"(?:{storage})(?:供电|充电)?(?:\s*(?:、|和|或|及|与)\s*(?:{storage}))*|"
        rf"(?:{storage})(?:供电|功能)?(?:都)?(?:不要|免了|不需要|不用|去掉|取消|移除)|"
        r"\bbattery[- ]free\b|\b(?:no|without|remove|drop|skip|cancel|no longer need|does not need|do not need|don['’]t need)\s+"
        r"(?:(?:an?|the|any|internal|onboard|rechargeable|built[- ]in|USB)\s+)*"
        r"(?:batter(?:y|ies)(?:\s+charging)?|charg(?:e|er|ing))"
        r"(?:\s+(?:and|or)\s+(?:batter(?:y|ies)|charg(?:e|er|ing)))?",
        "",
        text,
        flags=re.IGNORECASE,
    )
    return text


CELL = re.compile(
    r"电池|电芯(?!片)|锂电|\b(?:batter(?:y|ies)|li[- ]?ion|lipo|ni[- ]?mh)\b",
    re.IGNORECASE,
)
CHARGE = re.compile(r"充电|\b(?:rechargeable|charg(?:er|ing))\b", re.IGNORECASE)


def battery_intent(text):
    terms = storage_terms(text)
    return bool(CELL.search(terms) or CHARGE.search(terms))


AUTONOMY = re.compile(
    r"续航|脱线(?:用|使用|工作|运行|供电)?|断电(?:续用|使用|工作|运行|保持|备用)|"
    r"(?:拔(?:掉|下|出)?|断开|脱离|离开|不接|不用|无需|不能接|没有|不插|不连)(?:着|上)?\s*"
    r"(?:外接电源|外部电源|充电线|电源线|电源|插座|插头|市电|电线|USB(?!\s*(?:[- ]?C)?\s*(?:数据|调试|下载|通信|通讯|信号|传输))(?:[- ]?C)?(?:线|供电)?|线缆)|"
    r"(?:断电|掉电|停电|拔线|无线缆|不插电|不插线|没有插座|不连线)[^，,。；;]{0,10}?(?:用|玩|工作|运行|维持|亮|响|供电)|"
    r"\b(?:unplugged|cordless|untethered|backup power|power outage|run time on a charge|"
    r"without (?:a )?(?:power cord|wall power|external power|usb(?! (?:data|debug|communication|signals?))(?: power| cable)?))\b",
    re.IGNORECASE,
)
NO_STORAGE = re.compile(
    r"(?:不要|不用|不接|不装|不含|不带|无需|取消|去掉|移除|撤掉|不用再|不需要|不再需要|不想要|禁止)"
    r"(?:再|加|带|用|有|使用|配备|安装|内置|自带|外接|板载|任何)*"
    r"(?:锂电(?:池)?|(?:锂|干|纽扣|可充电)?电池|电芯(?!片))|"
    r"(?:电池|锂电|电芯)(?:供电)?(?:和充电|与充电|、充电)?(?:都)?(?:不要|取消|去掉|免了|不需要)|"
    r"\b(?:battery[- ]free|(?:no|without|remove|drop|skip|cancel|no longer need|does not need|do not need|don['’]t need) (?:(?:an?|the|any|internal|built[- ]in|onboard|rechargeable) )*batter(?:y|ies))\b",
    re.IGNORECASE,
)


EXTERNAL_ONLY = re.compile(
    r"(?:(?:改成|改为|改用|换成|只靠|只能用|仅靠|只需|只要|仅需|只用|仅用|一直|始终|必须)\s*(?:使用|用|接|靠|外接)?\s*"
    r"(?:USB(?:[- ]?C)?|Type[- ]?C|外接电源|电源线|插座|市电|插电|插着电|插线)(?:\s*5\s*V)?\s*(?:取电|供电|运行|使用|工作|就行|即可|$))|"
    r"(?:供电改为|改成|换成)?(?:USB|Type[- ]?C|插电|插线|接线|外接电源)\s*(?:供电|使用|运行)?(?:就行|就好|即可|就够)|"
    r"\b(?:(?:just|only|always|switch to|require) (?:use )?(?:USB(?:[- ]?C)?(?: power)?|wall power|external power|plugged in)|"
    r"(?:USB(?:[- ]?C)?(?: power)?|wall power|mains|plugged in)[ -]only|must (?:stay|be) plugged in)\b",
    re.IGNORECASE,
)
NO_AUTONOMY = re.compile(
    r"(?:不再需要|不需要|不要|无需|不用再|不必|取消|去掉|不要求|不考虑|不追求|放弃|移除|不想要|不支持|不能|不要再)"
    r"(?:再|长|长时间|支持|能|在|实现|有|可以|保留|持续|考虑|保证|的|\s){0,6}$|"
    r"\b(?:no longer (?:needs?|required)|no need|don['’]t need|do not need|need not|not required|"
    r"doesn['’]t need|does not need|drop|remove|skip|cancel|avoid|no|not)"
    r"(?:\s+(?:it|to|for|the|work|working|run|running|operate|use|mode|operation|when|be|a)){0,6}\s*$",
    re.IGNORECASE,
)
NO_CHARGING = re.compile(
    r"(?:取消|去掉|移除|不要|不用|不需|不带|无需|不支持|禁止)(?:要|再|任何|内置|带|支持|添加|加|可|给|电池和|电池与|电池、|电池)*充电(?!宝|头|线|器)|"
    r"充电(?:电路|功能|管理)?(?:都)?(?:不要|取消|去掉|不需要)|"
    r"\b(?:no|without|drop|remove|cancel|don['’]t need) (?:(?:the|onboard|battery|and|or) )*charg(?:er|ing)\b",
    re.IGNORECASE,
)


def energy_requirements(text):
    """A charging circuit and an energy source can be cancelled independently."""
    cell = charge = None
    for clause in requirements.user_clauses(text):
        if EXTERNAL_ONLY.search(clause):
            # An external-only revision supersedes earlier requests. Keep
            # explicit prohibitions distinct from that choice of source so
            # a later request for untethered use can reopen the choice.
            if cell:
                cell = None
            if charge:
                charge = None
        terms = storage_terms(clause)
        if CELL.search(terms):
            cell = True
        elif NO_STORAGE.search(
            re.sub(
                r"(?:锂电池|电池|电芯)(?=充电(?!池))|\bbattery(?= charging\b)",
                "",
                clause,
                flags=re.IGNORECASE,
            )
        ):
            cell = False
        if CHARGE.search(terms):
            charge = True
        elif NO_CHARGING.search(clause):
            charge = False
    return cell, charge


def requested(text):
    return any(energy_requirements(text))


def autonomy(text):
    """Track corrections in conversational order, including explicit cancellations."""
    needed = False
    for clause in requirements.user_clauses(text):
        events = [(m.start(), False) for m in EXTERNAL_ONLY.finditer(clause)]
        for m in AUTONOMY.finditer(clause):
            negative = NO_AUTONOMY.search(clause[: m.start()]) or re.match(
                r"\s*(?:后|时|就|也|模式|功能|要求|运行|工作|使用|供电|\s)*(?:停止|关机|断电|无需|不需要|取消|不用|不能|不必|不要|不工作|即可关机|就关机)|"
                r"\s*(?:mode|operation|use|power)?\s*(?:is |are )?(?:not (?:needed|required)|no longer (?:needed|required))\b",
                clause[m.end() :],
                re.IGNORECASE,
            )
            # Conditional power-down and restrictions on data connections
            # do not ask for an independent source.
            if re.search(
                r"(?:无需|不需要|不用|不必|不能|不会|不工作|不运行|停机|别再|不要再)",
                m[0][2:],
            ):
                negative = True
            events.append((m.start(), not negative))
        if events:
            needed = max(events)[1]
    return needed


def selection(text, previous=None):
    """Describe priorities without supplying a controller, a circuit or an answer."""
    cell, charge = energy_requirements(text)
    facts = {
        "storage_requested": bool(cell or charge),
        "battery": cell,
        "charging": charge,
        "untethered_use": autonomy(text),
        "previous_power": (previous or {}).get("power"),
    }
    facts["review"] = (
        "保留用户明确的供电、供电切换或脱线运行条件，先核对电源如何到达整机负载。"
        "若有电池，电芯接入、充电、保护和向系统供电须分别核实，不得把充电芯片的引脚视为电池座。"
        if facts["storage_requested"] or facts["untethered_use"]
        else "原话没有提出储能或脱线使用。仅根据尺寸、使用地点或便携性不能增加电池、充电管理。"
        "复查已有供电能否继续满足要求，未受影响的供电决定保持不变。"
    )
    return facts


def check_selection(facts, hardware):
    clauses = [storage_terms(hardware.get(k, "")) for k in ("power", "topology")]
    # A controller named after the cell it would charge or protect
    # cannot establish that the design actually includes the cell.
    cell = any(
        CELL.search(
            re.sub(
                r"(?:锂离子电池|锂电池?|电池|电芯)(?:的)?(?:充电|保护|管理|监测|检测)(?:芯片|电路|模块|控制器|管理)?|"
                r"\bbattery (?:charger|management|protection|monitor)\b",
                "",
                t,
                flags=re.IGNORECASE,
            )
        )
        for t in clauses
    )
    charging = any(CHARGE.search(t) for t in clauses)
    storage = cell or charging
    if facts["untethered_use"]:
        require(
            cell
            or any(
                requirements.positive(
                    r"超级电容|太阳能|光伏|能量采集|\b(?:supercapacitor|solar|energy harvesting)\b",
                    t,
                )
                for t in clauses
            ),
            "用户要求脱线运行，现有供电没有独立能源。核对断开外部电源后如何向实际负载供电。充电器或充电管理本身不能供能。",
        )
    if facts.get("battery") is False:
        require(not cell, "用户已明确取消电池，不能重新引入电池。")
    if facts.get("charging") is False:
        require(not charging, "用户已明确取消充电功能，不能重新引入充电电路。")
    if not facts["storage_requested"] and not facts["untethered_use"]:
        require(
            not storage,
            "复核原话和上一轮供电。用户没有要求储能或脱线使用，新增电池或充电会引入额外风险。保留所有用户功能，重新选择供电。",
        )
    elif facts["storage_requested"]:
        require(
            storage
            and (not facts.get("battery") or cell)
            and (not facts.get("charging") or charging),
            "原话含电池或充电需求，当前供电及拓扑没有体现。重新核实用户要求，不能用单一外部供电代替。",
        )
