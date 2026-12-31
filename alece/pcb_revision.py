"""Dimension-only branches of a verified local PCB. No model, edits or writes here."""

import re
from copy import deepcopy
from unicodedata import normalize

from . import (
    board_study,
    layout_rules,
    modes,
    pcb_changes,
    pcb_delivery,
    pcb_guide,
    pcb_native_revision,
    pcb_request,
    pcb_route_origin,
    review_readback,
    system_preflight,
)
from .circuit import require
from .workflow import fingerprint, read

NAME = re.compile(r"study-[0-9]{8}-[0-9]{6}-[a-f0-9]{8}")
ERROR = "这里只能修改电路板的明确尺寸，请写清板宽、板高或板厚及单位。其他改动请用原需求继续设计。"
AXIS = {"宽": "width_mm", "高": "height_mm", "长": "height_mm", "厚": "nominal_mm"}
OP = r"(?:(?:调|改|更正|调整|设置|设|变更|换)(?:成|为|到)|做成|为|是|=|:|要)"
OBJECT = r"(?:(?:电路板|板子|线路板|主板|板框|pcb板?|板)(?:的)?)"
NUM = pcb_request.NUMBER
UNIT = pcb_request.UNIT
METHOD = rf"(?:(?:请)?(?:只)?(?:将|把)?(?:{OBJECT})?)"
MEASURE = re.compile(
    rf"{METHOD}(?P<axis>宽|高|厚|长)度?(?:{OP})?(?P<num>{NUM})(?P<unit>{UNIT})"
)
RECT = re.compile(
    rf"{METHOD}(?:尺寸|大小)?(?:{OP})?(?P<w>{NUM})(?P<u1>{UNIT})?[x×*乘](?P<h>{NUM})(?P<u2>{UNIT})"
)
UNCHANGED = re.compile(
    r"(?:其余|其他|其它|其他尺寸|其他条件|其他部分|其他要求)(?:都)?(?:保持)?不变"
)
DIGEST = re.compile("[0-9a-f]{64}")


def edit(text):
    """Accept a complete, unambiguous instruction. Never drop an unparsed clause."""
    require(type(text) is str and 0 < len(text) <= 240, ERROR)
    normalized = normalize("NFKC", text).strip().lower()
    require(not re.search(r"\d\s+\d", normalized), ERROR)
    clauses = re.split(r"[,;、。\n]+", normalized)
    change = {}

    def put(key, number, unit):
        require(key not in change, "同一尺寸有多项要求，请只保留一个明确的新数值。")
        change[key] = pcb_request._measure(number, unit)

    for clause in clauses:
        phrase = re.sub(r"\s+", "", clause)
        if not phrase or UNCHANGED.fullmatch(phrase):
            continue
        if row := MEASURE.fullmatch(phrase):
            put(AXIS[row["axis"]], row["num"], row["unit"])
        elif rect := RECT.fullmatch(phrase):
            put("width_mm", rect["w"], rect["u1"] or rect["u2"])
            put("height_mm", rect["h"], rect["u2"])
        else:
            raise ValueError(ERROR)
    require(change, ERROR)
    pcb_request.validate(change)
    return change


def revise(request, size, text):
    """Unmentioned dimensions keep the actual previous nominal, including defaults."""
    pcb_request.verify(request, size)
    old = {
        **request,
        "width_mm": size[0],
        "height_mm": size[1],
        "nominal_mm": request.get("nominal_mm", pcb_request.DEFAULT_MM),
    }
    current = {**old, **edit(text)}
    require(current != old, "新尺寸与原板相同，未发起绘图。")
    pcb_request.validate(current)
    return current


def _seal(card):
    """All non-dimensional compiler inputs remain byte-equivalent canonical JSON."""
    return fingerprint(
        {
            k: v
            for k, v in card.items()
            if k not in ("spec", "pcb_revision", "pcb_files")
        },
        {k: v for k, v in card["spec"].items() if k != "pcb_request"},
    )


def replay(card, original):
    """Recompute constraints from original text and each authorized dimension edit."""
    history = card["pcb_revision"]
    require(
        set(history) == {"version", "input_digest", "circuit", "steps"}
        and type(history["version"]) is int
        and history["version"] == 1
        and history["input_digest"] == _seal(card)
        and DIGEST.fullmatch(history["circuit"])
        and card["outputs"] == modes.default_outputs("standard")
        and card.get("pcb_files") is True
        and type(history["steps"]) is list
        and history["steps"],
        "改板记录与原有器件、接线、动作或附加选项不一致",
    )
    request = original
    size = board_study.compose({**card["spec"], "pcb_request": request})["board_mm"]
    seen = set()
    for step in history["steps"]:
        require(
            set(step) - {"native"} == {"source", "version", "sha256", "text"}
            and (
                "native" not in step
                or (
                    set(step["native"]) - {"routing", "instances"}
                    == {"project", "sheets", "seed"}
                    and not (
                        pcb_native_revision.retained(step)
                        and pcb_route_origin.inherited(step)
                    )
                    and all(DIGEST.fullmatch(v) for v in step["native"].values())
                )
            )
            and NAME.fullmatch(step["source"])
            and step["source"] not in seen
            and DIGEST.fullmatch(step["version"])
            and DIGEST.fullmatch(step["sha256"]),
            "改板来源不明确或版本重复",
        )
        seen.add(step["source"])
        request = revise(request, size, step["text"])
        if pcb_route_origin.inherited(step):
            require(
                size == [request["width_mm"], request["height_mm"]],
                "板框变化时不能保留原版布线",
            )
        if pcb_native_revision.retained(step):
            require(
                size != [request["width_mm"], request["height_mm"]],
                "仅改板厚时不能重排原版器件",
            )
        size = [request["width_mm"], request["height_mm"]]
    return request


def progress(card):
    if history := card.get("pcb_revision"):
        step = history["steps"][-1]
        return {
            "keep_routing": pcb_route_origin.inherited(step),
            **(
                {"reuse_components": True} if pcb_native_revision.retained(step) else {}
            ),
        }
    return {}


def allowed(card, report):
    spec = card["spec"]
    return bool(
        report
        and report.get("status") == "review"
        and (report.get("package") or {}).get("status") == "verified"
        and report["package"].get("format") in pcb_delivery.WITH_ROUTES
        and card.get("system_record", {}).get("model_reviews")
        and card.get("context")
        and spec.get("connection_source") == "system"
        and spec.get("layout_version") == layout_rules.SYSTEM_LAYOUT_VERSION
        and "pcb_request" in spec
        and card.get("outputs") == modes.default_outputs("standard")
        and not spec["electrical_review"]["implementation_gaps"]
    )


def source(path, version):
    """Never trust browser-provided package names, component data or preview facts."""
    require(
        NAME.fullmatch(path.name) and DIGEST.fullmatch(version),
        "请选择一个完整的 PCB 版本",
    )
    result = board_study.result(path, version)
    card = read(path / "decision.json")
    report = system_preflight.status(path, version)
    require(
        allowed(card, report)
        and system_preflight.eligible(result["study"], result["layout_check"])
        and board_study.closed_evidence(path) == read(path / "reviewed.json"),
        "仅支持经过现行检查、没有附加输出的完整 PCB 资料包",
    )
    before = board_study.compose(card["spec"])
    pcb_request.bind(card, before)
    review_readback.check_intent(card["system_record"], card["spec"])
    package = report["package"]
    archive = (
        pcb_delivery.location(system_preflight.location(path)) / package["filename"]
    )
    old = pcb_changes._design(archive, package["sha256"])
    require(
        old[1]["request"] == card["spec"]["pcb_request"]
        and old[1]["board"]["board_mm"] == before["board_mm"]
        and old[1]["process"]["nominal_mm"] == before["nominal_mm"]
        and old[0]["version"]
        == version
        == board_study.digest(path, board_study.review(path)),
        "原工程和独立回执的尺寸或版本不符",
    )
    return card, before, archive, old


def branch(path, version, words):
    parent, before, archive, old = source(path, version)
    card = deepcopy(parent)
    spec = card["spec"]
    spec["pcb_request"] = revise(spec["pcb_request"], before["board_mm"], words)
    circuit = pcb_changes.circuit_identity(old)
    history = card.setdefault(
        "pcb_revision",
        {
            "version": 1,
            "input_digest": _seal(parent),
            "circuit": circuit,
            "steps": [],
        },
    )
    require(history["circuit"] == circuit, "原板的物料、焊盘或接线发生了变化")
    history["steps"].append(
        {
            "source": path.name,
            "version": version,
            "sha256": old[0]["sha256"],
            "text": words,
            "native": pcb_native_revision.plan(path, archive, old, spec["pcb_request"]),
        }
    )
    card["pcb_files"] = True
    proposed = board_study.compose(spec)
    pcb_request.bind(card, proposed)
    require(
        _seal(parent) == _seal(card)
        and before["pages"] == proposed["pages"]
        and len(before["parts"]) == len(proposed["parts"]),
        "改板不能改变原理图或器件数量",
    )
    return card, before, proposed


def verify_parent(path, card):
    step = card["pcb_revision"]["steps"][-1]
    expected, _, _ = branch(path, step["version"], step["text"])
    require(
        fingerprint(expected) == fingerprint(card), "原工程或改板要求在确认后发生变化"
    )


def locked(history, design, *, original=False):
    step = history["steps"][-1]
    if "native" in step:
        require(
            pcb_native_revision.sheets(design[1]) == step["native"]["sheets"],
            "原理图或拼板与原版文件不一致",
        )
    if not original and pcb_route_origin.inherited(step):
        require(
            design[1]["files"][pcb_guide.BOARD] == step["native"]["seed"],
            "交付的 PCB 超出了仅改介质厚度的范围",
        )
    require(
        pcb_changes.circuit_identity(design) == history["circuit"],
        "改板资料与原板的物料、封装、焊盘、逐脚接线或空脚标记不一致",
    )


def compare(previous, current, expected):
    card, _, _, new = source(current, expected)
    history = card["pcb_revision"]
    step = history["steps"][-1]
    require(step["source"] == previous.name, "请选择该工程的直接原版")
    parent, _, _, old = source(previous, step["version"])
    require(
        old[0]["sha256"] == step["sha256"]
        and _seal(parent) == _seal(card)
        and parent.get("pcb_revision", {}).get("steps", []) == history["steps"][:-1],
        "原版的回执或接线记录有变，无法对照",
    )
    locked(history, old, original=True)
    locked(history, new)
    diff = pcb_changes.compare(old, new)
    if pcb_route_origin.inherited(step):
        require(
            not diff["placements"]
            and not diff["mounts"]
            and not diff["routing"]
            and diff["ground"]["identical"],
            "仅改板厚的工程中发现布局、布线、安装孔或地铜变化",
        )
    require(
        not diff["materials"] and not any(diff["connections"].values()),
        "改板出现非预期的物料或接线变化",
    )
    require(
        not diff["stencils"] and "native_openings_mm" not in diff["records"],
        "改板出现非预期的阻焊或锡膏开口变化",
    )
    return diff
