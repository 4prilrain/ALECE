"""Compile ordered passive stages, not a stored board. One signal path, no power rail."""

from dataclasses import dataclass

from .blocks import part
from .sheet import A4_FRAME, CLEARANCE, region_error, text_box

STAGES = {
    "低通": ("series", "cap", "LP", "1 kΩ 串联，100 nF 对地"),
    "高通": ("cap", "pull", "HP", "100 nF 串联，10 kΩ 对地"),
    "分压": ("pull", "pull", "DIV", "10 kΩ 串联，10 kΩ 对地"),
}


def _stage_positions(count):
    # e.g. eda/draw.js creates a 735 x 130 frame around each pair, its
    # upper edge 70 units above the wire. Keep existing designs stable
    # when the preferred spacing fits. Otherwise pack below the title.
    heading = text_box(75, 775, 15, "ALECE   /   PASSIVE SIGNAL PATH")
    top = int((heading[1] - CLEARANCE - 70) // 10) * 10
    for first, pitch in ((650, 150), (top, 130 + CLEARANCE)):
        positions = []
        for i in range(count):
            center = first - i * pitch
            if region_error([75, center - 60, 810, center + 70], A4_FRAME):
                break
            positions.append(center)
        else:
            return positions
    raise ValueError("无源信号链的分区超出图框或侵入图签。请改用通用逐脚设计分页。")


@dataclass(frozen=True)
class Chain:
    stages: tuple[str, ...]

    @classmethod
    def parse(cls, spec):
        if (
            not isinstance(spec, dict)
            or set(spec) != {"schema", "stages"}
            or spec["schema"] != "passive.chain/1"
            or not isinstance(spec["stages"], list)
            or not spec["stages"]
            or any(not isinstance(k, str) or k not in STAGES for k in spec["stages"])
        ):
            raise ValueError("请给出明确的无源信号处理顺序。")
        _stage_positions(len(spec["stages"]))
        return cls(tuple(spec["stages"]))

    def record(self):
        return {"schema": "passive.chain/1", "stages": list(self.stages)}

    def propose(self):
        stages = Chain.parse(self.record()).stages
        positions = _stage_positions(len(stages))
        width = 32 + 14 * len(stages)
        parts = [
            part(
                "J1",
                "header2",
                "SIGNAL",
                [1010, 545],
                [width / 2, 26, 0],
                {"1": "SIG_IN", "2": "GND", "3": "GND", "4": "SIG_OUT"},
            )
        ]
        rows = []
        incoming = "SIG_IN"
        for i, k in enumerate(stages, 1):
            a, b, label, _ = STAGES[k]
            outgoing = "SIG_OUT" if i == len(stages) else f"NODE_{i}"
            y = positions[i - 1]
            x = 16 + 14 * (i - 1) + 7
            row = []
            for pos, (role, left, right) in enumerate(
                ((a, incoming, outgoing), (b, outgoing, "GND"))
            ):
                ref = ("C" if role == "cap" else "R") + str(2 * i - 1 + pos)
                row.append(ref)
                parts.append(
                    part(
                        ref,
                        role,
                        label,
                        [270 + 330 * pos, y],
                        [x - 4 + 8 * pos, 14, 0],
                        {"1": left, "2": right},
                    )
                )
            rows.append({"pair": row, "label": label})
            incoming = outgoing
        return {
            "module": "passive-chain/1",
            "parts": parts,
            "rows": rows,
            "board_mm": [width, 34],
        }
