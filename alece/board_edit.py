"""Local, version-bound layout changes to independently reopened studies."""

import math
import re
from decimal import Decimal, localcontext
from unicodedata import normalize

from . import board_layers, board_study, layout_rules
from .intent import clean
from .workflow import read

_REF = r"([A-Z]+[1-9][0-9]*)"
_NUMBER = r"(\d+(?:\.\d+)?|\.\d+)"
_UNIT = r"(?:MM|毫米)"
_MOVE = re.compile(
    rf"{_REF}(?:移动|移|挪动|挪)?(?:向|往|朝)?([上下左右])(?:移动|移|挪动|挪|平移)?{_NUMBER}{_UNIT}"
)
_ABSOLUTE = re.compile(
    rf"{_REF}(?:移动|移|挪|放|调整|摆放)(?:到|至|在)(?:坐标)?"
    rf"(?P<bracket>\()?(?:X=?)?{_NUMBER}{_UNIT}?,(?:Y=?)?{_NUMBER}"
    rf"(?P<unit>{_UNIT})?(?(bracket)\))(?(unit)|{_UNIT})"
)
_ROTATE = re.compile(
    rf"{_REF}(顺时针|逆时针)?(?:旋转|转动|转)(到|至|为)?([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?:°|度)"
)
_STACK = re.compile(
    r"(?:PCB|板子|电路板|板|铜层数|层数|PCB层数)?(?:改成|改为|换成|调整为|更改为|改用)([2468二两双四六八]层)(?:板|PCB)?"
)
_DIRECTIONS = {"左": (-1, 0), "右": (1, 0), "上": (0, 1), "下": (0, -1)}
_BREAK = re.compile(
    r"[;。](?:然后|并且)?|,?(?:然后|并且|再把|再将)"
    r"|,(?=请|把|将|再|[A-Z]+\d+[向往朝移挪放调摆转旋顺逆上下左右平])"
)


def _angle(raw):
    with localcontext() as context:
        context.prec = len(raw) + 4
        value = Decimal(raw)
        return float((value % 360 + 360) % 360)


def parse(text):
    """Only complete unambiguous commands. Never apply one part of a mixed request."""
    command = re.sub(r"\s+", "", normalize("NFKC", clean(text))).upper().rstrip("。.!")
    edits = []
    for item in _BREAK.split(command):
        item = re.sub(r"^(?:麻烦|请)?(?:帮我)?(?:再)?(?:把|将)?", "", item)
        if m := _MOVE.fullmatch(item):
            ref, direction, value = m.groups()
            dx, dy = _DIRECTIONS[direction]
            edits.append(("move", ref, dx * float(value), dy * float(value)))
        elif m := _ABSOLUTE.fullmatch(item):
            ref, _, x, y, _ = m.groups()
            edits.append(("to", ref, float(x), float(y)))
        elif m := _ROTATE.fullmatch(item):
            ref, direction, absolute, angle = m.groups()
            if direction and absolute:
                raise layout_rules.LayoutError("请分别说明旋转角度或最终朝向。")
            edits.append(
                (
                    "angle" if absolute else "turn",
                    ref,
                    _angle(angle) * (-1 if direction == "顺时针" else 1),
                )
            )
        elif m := _STACK.fullmatch(item):
            edits.append(("layers", None, board_layers.requested(m[1])))
        else:
            raise layout_rules.LayoutError(
                "请用位号、方向和毫米数，或角度数值描述调整。可用分号分开多项。更换器件或改接线请先回到设计方案。本次未创建工程。"
            )
    if sum(e[0] == "layers" for e in edits) > 1:
        raise layout_rules.LayoutError("一次调整请只指定一个目标层数。")
    return edits


def _check_geometry(rows, positions, obs, size):
    """Predict pad rectangles from the measured footprint, then check again in CAD."""
    predicted = []
    rectangles = []
    layout_rules.check_rectangle(obs["outline"], size)
    for row in rows:
        x, y, angle = row["at"]
        u, v, rot = positions[row["ref"]]
        delta = math.radians(rot - angle)
        cosine, sine = math.cos(delta), math.sin(delta)
        pads = []
        for pad in row["geometry"]:
            dx, dy = pad["x"] - x, pad["y"] - y
            moved = {
                **pad,
                "x": u / 0.0254 + dx * cosine - dy * sine,
                "y": v / 0.0254 + dy * cosine + dx * sine,
                "rotation": (pad["rotation"] + rot - angle) % 360,
            }
            px, py, a, b = layout_rules.pad_bounds(moved)
            for other, ox, oy, c, d in rectangles:
                if (
                    other != row["ref"]
                    and abs(px - ox) < a + c
                    and abs(py - oy) < b + d
                ):
                    raise layout_rules.LayoutError(
                        f"{row['ref']} 与 {other} 焊盘可能重叠，请调整位置。"
                    )
            rectangles.append((row["ref"], px, py, a, b))
            pads.append(moved)
        predicted.append({"geometry": pads})
    return layout_rules.check_clearance(predicted, obs["mounts"], size)


def apply(spec, obs, edits):
    """Preserve every measured pose, including previous takeovers. No model input."""
    if board_study.is_test_project(spec) or board_study.is_test_project(obs):
        raise layout_rules.LayoutError(board_study.TEST_NOTICE)
    design = board_study.compose(spec)
    if (
        spec["type"] not in {"graph", "placement"}
        or design.get("system")
        or design.get("panel")
        or design.get("measure_layout")
    ):
        raise layout_rules.LayoutError(
            "此工程使用专用布局，无法直接微调摆位。可回到设计方案调整需求。"
        )
    width, height = design["board_mm"]
    old = {
        row["ref"]: [
            row["at"][0] * 0.0254,
            row["at"][1] * 0.0254,
            row["at"][2],
        ]
        for row in obs["placed"]
    }
    if set(old) != {p["ref"] for p in design["parts"]} or len(old) != len(
        obs["placed"]
    ):
        raise layout_rules.LayoutError("回读位号不完整。")
    positions = {ref: at.copy() for ref, at in old.items()}
    layers = len(obs["enabled"])
    board_layers.verify(layers, obs)
    if layers != design.get("copper_layers", 2):
        raise layout_rules.LayoutError("工程层数与原始记录不符。")
    target = layers
    for op, ref, *args in edits:
        if op == "layers":
            target = args[0]
            if spec["type"] != "graph":
                raise layout_rules.LayoutError(
                    "仅摆位的工程没有布线，需先核对接线再调整层数。"
                )
            continue
        if ref not in positions:
            raise layout_rules.LayoutError(f"当前 PCB 没有 {ref}，请核对位号。")
        at = positions[ref]
        if op == "move":
            at[:2] = [at[i] + args[i] for i in range(2)]
        elif op == "to":
            at[:2] = args
        elif op in ("angle", "turn"):
            at[2] = (args[0] + (at[2] if op == "turn" else 0)) % 360
        else:
            raise layout_rules.LayoutError("不支持这项调整。")
        if not 0 < at[0] < width or not 0 < at[1] < height:
            raise layout_rules.LayoutError(f"{ref} 中心超出板框。请重新给出位置。")
    changes = []
    for ref, at in positions.items():
        before = old[ref]
        if at[:2] == before[:2] and layout_rules.same_rotation(at[2], before[2]):
            positions[ref] = before
            continue
        if at[:2] != before[:2] and all(
            layout_rules.placement_grid(a) == layout_rules.placement_grid(b)
            for a, b in zip(at[:2], before[:2], strict=True)
        ):
            raise layout_rules.LayoutError(
                f"{ref} 的位移在写入 LCEDA 时会舍入到原位置，请调整移动量。"
            )
        changes.append({"ref": ref, "before": before, "after": at})
    if not changes and target == layers:
        raise layout_rules.LayoutError("位置、朝向和层数没有变化，未创建工程。")
    _check_geometry(obs["placed"], positions, obs, design["board_mm"])
    revised = {**spec, "positions_mm": positions}
    if target != layers:
        revised.pop("copper_layers", None)
        if target in board_layers.MULTILAYER:
            revised["copper_layers"] = target
        revised["layer_choice"] = {
            "source": "user",
            "count": target,
            "reason": f"按微调要求从 {layers} 层改为 {target} 层，请复核参考平面和回流。",
        }
    return revised, {
        "positions": changes,
        "before_layers": layers,
        "after_layers": target,
    }


def revision(path, expected, text):
    """Recompute from immutable local evidence both at preview and at dispatch."""
    if not isinstance(expected, str) or not expected:
        raise layout_rules.LayoutError("请先重新打开要修改的版本。")
    edits = parse(text)
    source = read(path / "decision.json")
    if board_study.is_test_project(source, path, check_boards=True):
        raise layout_rules.LayoutError(board_study.TEST_NOTICE)
    if board_study.is_test_project(board_study.result(path, expected)):
        raise layout_rules.LayoutError(board_study.TEST_NOTICE)
    board_study.review(path)
    obs = read(path / "core" / "observe.json")
    spec, changes = apply(source["spec"], obs, edits)
    board_study.result(path, expected)
    return {
        "kind": "study",
        "description": source["description"],
        "context": source["context"],
        "spec": spec,
        "source": {"id": path.name, "version": expected},
        "edit": {"request": text, **changes},
        **(
            {"input_lookup": source["input_lookup"]} if "input_lookup" in source else {}
        ),
    }
