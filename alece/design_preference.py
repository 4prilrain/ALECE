"""Architecture preference for new designs, not a controller whitelist."""

import re

from . import board_modules, controllers, modes, requirements, som_catalog
from .circuit import fields, require
from .intent import clean
from .selection_catalog import OPTIONS

MODULES = frozenset(controllers.BUILTINS.keys() & som_catalog.CATALOG.keys())
CHIPS = frozenset({"STM32F103C8T6", "RP2040", "NRF52840-QIAA-F-R7"})
GUIDANCE = {
    "som_first": "优先主控模组、SoM 或可装配核心板，可选表外真实型号。只在全部适用模组均与明确硬性要求冲突时回退裸片。便宜、较小、性能过剩、不需要无线、暂时查不到或资料不全均不是不可用证据。",
    "som_only": "主控只能使用实际采购的模组、SoM 或核心板，禁止使用裸芯片。",
    "balanced": "由模型根据需求自主权衡模组、核心板和裸芯片。",
}


def current():
    policy = modes.active.get() or {}
    preference = policy.get("design_preference", "som_first")
    # Professional boards can start from chips. A modules-only constraint
    # remains binding, including for custom presets based on Professional.
    if policy.get("base") == "pro" and preference == "som_first":
        return "balanced"
    return preference


def guidance():
    return GUIDANCE[current()]


def candidates(text):
    prefs = controllers.preferences()
    for m in prefs.keys() & OPTIONS.keys():
        if OPTIONS[m].category == "controllers":
            prefs[m] = OPTIONS[m].role
    if current() == "balanced":
        return prefs
    return {
        m: ("系列偏好，须选择具体模组型号" if family_hint(m) else hint)
        for m, hint in prefs.items()
        if kind(m) != "chip"
        or family_hint(m)
        or (current() == "som_first" and explicit_chip(text, m))
    }


def family_hint(model):
    # A family preference can guide module selection, but is not itself a module.
    return bool(re.fullmatch(r"ESP32(?:-[CSH]\d)?", model))


def catalog_options():
    return {
        m: spec.notes()
        for m, spec in (som_catalog.CATALOG | board_modules.CORES).items()
        if not controllers.disabled(m)
    }


def module_candidates():
    # Custom names are not assumed to be chips, nor silently dropped from review.
    return set(catalog_options()) | {
        m for m in controllers.preferences() if kind(m) != "chip"
    }


def kind(model):
    if model in som_catalog.CATALOG or model in board_modules.CORES:
        return "module"
    if model in CHIPS or re.fullmatch(
        r"(?:STM32[A-Z0-9]+|RP(?:2040|2350[AB]?)|NRF52\d{3}(?:-.*)?|ESP32(?:-[CSH]\d)?(?:R\d+)?)(?:TR)?",
        model,
    ):
        return "chip"
    return None


def explicit_chip(text, mpn):
    specified = requirements.controller_specs(text).get(mpn, "")
    return bool(
        specified
        and not re.search(r"模组|核心板|开发板|SoM|module", specified, re.IGNORECASE)
    ) or any(
        requirements.positive(
            r"(?:必须|要求|只允许|仅限|只能|只)(?:使用|采用|用)?(?:主控)?裸(?:芯片|片)|(?:禁止|不用|不要)(?:使用)?(?:所有模组和核心板|任何模组或核心板)",
            c,
        )
        for c in requirements.user_clauses(text)
    )


def decision(text, hardware, form, exclusions):
    """Validate model arguments; module incompatibilities are claims, not test evidence."""
    model = hardware["mpn"]
    require(
        form in ("module", "chip") and type(exclusions) is list,
        "form 只能是 module 或 chip；exclusions 必须为数组",
    )
    known = kind(model)
    require(
        not known or form == known, f"{model} 的采购形态应为 {known}，不能把芯片当模组"
    )
    hardware = {**hardware, "form": form}
    if form == "chip":
        require(
            not re.search(
                r"(?:禁止|不要|不用|不|不得)(?:使用|采用|用)?\s*裸(?:片|芯片)", text
            ),
            "用户排除了裸芯片",
        )
    if form == "module" or current() == "balanced":
        require(not exclusions, "非裸片回退时 exclusions 必须为空")
        return hardware
    require(current() != "som_only", "仅用模组模式禁止裸片，请选择可采购的模组或核心板")
    if explicit_chip(text, model):
        require(not exclusions, "用户指定裸片时无需提供排除清单")
        return hardware
    enabled = module_candidates()
    seen = set()
    notes = []
    for item in exclusions:
        fields(item, "mpn", "constraint", "conflict")
        m, q, why = item["mpn"], item["constraint"], item["conflict"]
        require(
            all(type(v) is str and clean(v) for v in (m, q, why)),
            "请提供明确的模组型号、硬约束原话和冲突",
        )
        require(
            re.fullmatch(r"[A-Z0-9][A-Z0-9._+/-]+", m)
            and not re.fullmatch(r"C[0-9]+", m)
            and m not in seen
            and m != model
            and kind(m) != "chip"
            and not controllers.disabled(m),
            "逐一核对不同的可用模组",
        )
        require(
            q in text
            and re.search(
                r"必须|禁止|不得|不能超过|不超过|至少|限定|只允许|仅限|上限|以内|[0-9]+\s*(?:mm|毫米|元|路|个|MHz|mA|引脚)",
                q,
                re.IGNORECASE,
            ),
            "回退必须引用用户原文中的硬性要求，不能自定约束",
        )
        require(
            re.search(
                r"无法|不支持|不具备|不足|超出|超过|缺少|不兼容|达不到|不满足", why
            )
            and not re.search(
                r"价格|成本|便宜|库存|查询|缺货|过剩|浪费|性价比|查不到|资料|暂时|不确定|可能|更贵|偏高|复杂|未知|未核实",
                why,
            ),
            "需明确说明模组为何不可用；相对优劣和未知不算冲突",
        )
        seen.add(m)
        notes.append(f"{m}：{q} → {why}")
    require(
        seen and enabled <= seen,
        "优先选择可用的 SoM 或核心板；回退须逐一说明启用模组与硬要求的冲突",
    )
    reason = "裸片回退（模型判断，待核实）：" + "；".join(notes)
    return {**hardware, "alternative": reason}


def module_mismatch(hardware, part):
    """A package conflict disproves a claimed module, never certifies one."""
    return hardware.get("form") == "module" and bool(
        re.search(
            r"(?:^|[^A-Z])(?:[A-Z]*(?:QF[NP]|BGA|SOP|DFN)|WLCSP)(?:$|[^A-Z])",
            part.get("package", ""),
            re.IGNORECASE,
        )
    )
