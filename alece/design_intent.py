"""Open-ended requirements and planning are not authority to start a CAD job."""

import re

from . import architecture, board_layers, modes, modules, providers, station
from .intent import clean
from .station_intent import local

FIELDS = {"goal": str, "blocks": list, "questions": list, "checks": list}
FORMAT = {
    "type": "object",
    "additionalProperties": False,
    "required": list(FIELDS),
    "properties": {
        k: (
            {"type": "string"}
            if t is str
            else {"type": "array", "items": {"type": "string"}}
        )
        for k, t in FIELDS.items()
    },
}
PROMPT = """你是 ALECE 的硬件需求规划助手。理解用户真正想做的硬件，不默认任何样例。只返回 JSON：goal 一句话保留所有需求；blocks 按需列全候选功能模块及接口关系；questions 按需列出会改变设计且用户尚未回答的问题，无问题时为空数组；checks 列全待验证条件。均为简短中文字符串。不要生成代码、执行操作、杜撰已验证参数或宣称已绘制。仅作架构建议，不得提供危险用途的设计细节。"""


def parse_brief(value):
    if not isinstance(value, dict) or value.keys() != FIELDS.keys():
        raise ValueError("设计草案字段不完整。")
    out = {"goal": clean(value["goal"])}
    for field in ("blocks", "questions", "checks"):
        items = value[field]
        if not isinstance(items, list) or (field != "questions" and not items):
            raise ValueError("设计草案条目异常。")
        out[field] = [clean(s) for s in items]
    return out


def candidate(text):
    # A suggestion can be edited, never approved directly. Compile the entire
    # alternative again after the user has deliberately selected it.
    if not text or not isinstance(text, str):
        return ""
    return text if modules.decode(clean(text)) else ""


def parse_plan(value):
    if not isinstance(value, dict) or not isinstance(value.get("candidate"), str):
        raise TypeError("缺少建议规格。")
    return parse_brief({k: v for k, v in value.items() if k != "candidate"}), candidate(
        value["candidate"]
    )


def brief(text, provider, work_mode=modes.DEFAULT, *, previous=None, proposed=None):
    context = {"description": text}
    if previous is not None:
        context.update(previous=previous, proposed=proposed)
    plan, _ = providers.request(
        provider,
        context,
        providers.credential(provider),
        parse=parse_plan,
        prompt=modes.planner(PROMPT, work_mode)
        + """额外字段 candidate 是一个字符串。只有全部明确要求能用一种已知电路完整表达时，才给出可编辑中文候选规格，否则填空字符串。不能丢弃约束，不要替用户决定按键顺序、器件参数或整机范围。格式示例：三键控制台，从左到右是复制、粘贴、撤销（无主控输入子板，每个按键占用排针一个独立信号脚）；两口 I2C 扩展板，接显示屏和光照传感器（无源分线板，外设用途和地址不得重复）；先分压再低通的信号调理板（高通、低通、分压按需串联，固定参数，单页须能容纳）。其他硬件请正常规划，candidate 为空。""",
        schema={
            **FORMAT,
            "required": [*FIELDS, "candidate"],
            "properties": {**FORMAT["properties"], "candidate": {"type": "string"}},
        },
        name="hardware_brief",
    )
    return plan


def route(
    text,
    *,
    provider,
    base=None,
    answer=None,
    expected_version=None,
    previous_questions=None,
    previous_blocks=None,
    deferred=None,
    revise=None,
    evidence=None,
    work_mode=modes.DEFAULT,
    corrections=None,
):
    if not isinstance(provider, str) or (
        provider not in providers.TARGETS and not providers.is_profile(provider)
    ):
        raise ValueError("请选择已配置的模型。")
    text = clean(text)
    layers = board_layers.requested(text)
    if layers == board_layers.UNRESOLVED:
        return {
            "state": "clarify",
            "message": "请明确本次 PCB 的铜层数。可按 2、4、6 或 8 层规划，其他层数暂不能绘制。",
            "question": {
                "id": "copper_layers",
                "options": [
                    "层数改为模型选择",
                    *[f"改为 {n} 层 PCB" for n in board_layers.SUPPORTED],
                ],
            },
        }
    current = base.name.partition("-")[0] if base else None
    if current in ("v1", "v2"):
        current = "station"
    source = None
    if current in modules.TITLES:
        source = modules.parent(base)
        if expected_version is not None and source["version"] != expected_version:
            raise ValueError("当前工程已变化，请重新打开版本后再预览。")
    if current and (current == "station" or source is not None):
        fixed_layers = 4 if current == "station" else 2
        if fixed_layers not in board_layers.options(text):
            return {
                "state": "unsupported" if work_mode == modes.TUNE else "separate",
                "message": f"本机这类原版只支持 {fixed_layers} 层。请用所需层数新建设计，原版未改动。",
            }
    if current == "circuit" and answer is None:
        return architecture.design(
            text,
            provider,
            source,
            modules.status(base),
            previous_questions=previous_questions,
            previous_blocks=previous_blocks,
            deferred=deferred,
            revise=revise,
            evidence=evidence,
            work_mode=work_mode,
            corrections=corrections,
        )
    if previous_questions is not None and current is None and answer is None:
        if expected_version is not None:
            raise ValueError("当前工程已变化，请重新打开。")
        return architecture.design(
            text,
            provider,
            previous_questions=previous_questions,
            previous_blocks=previous_blocks,
            deferred=deferred,
            revise=revise,
            evidence=evidence,
            work_mode=work_mode,
            corrections=corrections,
        )
    if (
        not current
        and work_mode == modes.TUNE
        and answer is None
        and re.match(
            r"^(?:请)?(?:帮我|我想|麻烦)?(?:在原版上|在这块板上)?(?:再|只)?"
            r"(?:加(?!湿|热|速|工)|增加|新增|添加|删除|去掉|去除|取消|移除|删掉|替换|换成|改成|改为|对调|调换|交换|互换|移动|调整|把|将)",
            text.replace(" ", ""),
        )
    ):
        return {
            "state": "unsupported",
            "message": "还没有选择原版。请先打开要修改的本地版本或草案，或写清现有电路和本次改动。未创建工程。",
        }
    decoded = modules.decode(text)
    tuning = source is not None and work_mode == modes.TUNE
    if tuning and not decoded:
        decoded = modules.adjust(text, current, source)
    if (
        decoded
        and current in (None, decoded[0])
        and (current or work_mode != "pro")
        and not board_layers.needs_multilayer(text)
    ):
        if answer is not None:
            raise ValueError("这条需求没有待回答的问题。")
        kind, spec = decoded
        card = modules.card_for(text, kind, spec, source)
        if source and source["functions"] == card["proposal"]["functions"]:
            return {
                "state": "unchanged",
                "message": "顺序与配置未变化，没有生成新工程。",
            }
        # A failed model review must not leave a locally approved fallback.
        advice, _ = brief(
            text,
            provider,
            work_mode,
            previous=source["functions"] if tuning else None,
            proposed=card["proposal"]["functions"] if tuning else None,
        )
        return {**card, "advice": advice}
    if current == "station" and not decoded and layers in (None, 4):
        verdict = local(text, True, answer)
        if verdict["state"] != "unsupported":
            return station.preview(
                text,
                base=base,
                answer=answer,
                provider=provider,
                expected_version=expected_version,
            )
        if work_mode == modes.TUNE:
            return verdict
    if current and work_mode == modes.TUNE:
        return {
            "state": "unsupported",
            "message": "无法在原版上完整应用这次改动。请明确要交换、替换、增减的项目，或写出完整的新配置。原版未改动。",
        }
    if current:
        return {
            "state": "separate",
            "message": "这条需求不能作为当前电路的直接改版。可带着原话新建独立设计，不会改写此工程。",
        }
    if expected_version is not None:
        raise ValueError("当前工程已变化，请重新打开版本后再预览。")
    if (
        layers == 4
        and work_mode not in (modes.TUNE, "pro")
        and re.search(
            r"温湿度|温度|湿度|室温|冷热|环境(?:监测|检测|监控)?站|气象站", text
        )
        and local(text, False, answer)["state"] != "unsupported"
    ):
        return station.preview(text, answer=answer, provider=provider)
    if answer is not None:
        raise ValueError("这条需求没有待回答的问题。")
    return architecture.design(
        text,
        provider,
        evidence=evidence,
        work_mode=work_mode,
        corrections=corrections,
    )


def note(text):
    """A verbatim draft, not a design or a substitute for a failed request."""
    return {
        "kind": "idea",
        "state": "concept",
        "description": clean(text),
        "provider": None,
    }
