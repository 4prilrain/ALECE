"""Small, explicit input language for the console input module, not an LLM."""

import re
import unicodedata
from dataclasses import dataclass

from .blocks import SIGNAL_HEADERS, Port, assemble, header, key_channel
from .requirements import QUANTITY, number

ACTIONS = {
    "撤销": "UNDO",
    "重做": "REDO",
    "复制": "COPY",
    "粘贴": "PASTE",
    "静音": "MUTE",
    "播放暂停": "PLAY",
    "上一曲": "PREV",
    "下一曲": "NEXT",
    "音量加": "VOL_UP",
    "音量减": "VOL_DOWN",
    "上一帧": "FRAME_BACK",
    "下一帧": "FRAME_FWD",
}


@dataclass(frozen=True)
class Panel:
    text: str
    keys: tuple[str, ...]

    @classmethod
    def parse(cls, text: str) -> "Panel":
        if not isinstance(text, str) or not text.strip():
            raise ValueError("请输入按键需求。")
        line = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))
        match = re.fullmatch(
            rf"(?:(?:我想要|请做|做|我要|我需要)(?:一个|一块)?)?({QUANTITY})键"
            r"(?:桌面)?(?:控制台|输入板|按键板)[,:]?(?:从左到右|左起)(?:依次)?(?:是|为|:)?"
            r"([\u4e00-\u9fff、,]+)[。.]?",
            line,
        )
        if not match:
            raise ValueError(
                "请明确按键数与顺序，例如：四键控制台，从左到右是撤销、重做、播放暂停、静音。"
                "这个输入子板需要为每个动作分配独立信号脚。"
            )
        n = number(match[1])
        if n not in SIGNAL_HEADERS:
            raise ValueError(
                f"需要 {n} 路信号及电源、地。输入子板缺少匹配的 {n + 2} 脚排针。"
            )
        keys = tuple(re.split(r"[、,]", match[2]))
        if len(keys) != n or len(set(keys)) != n or not all(k in ACTIONS for k in keys):
            raise ValueError(f"请指定 {n} 个不重复的动作，可选：" + "、".join(ACTIONS))
        return cls(text, keys)

    def record(self) -> dict:
        return {
            "schema": "console.keys/1",
            "text": self.text,
            "left_to_right": list(self.keys),
            "supply": "3.3 V",
            "active": "low",
            "scope": "input_daughterboard",
        }


def propose(panel: Panel) -> dict:
    """Preserve the keys-rc/1 wire format, including number types and part order."""
    n = len(panel.keys)
    if (
        n not in SIGNAL_HEADERS
        or len(set(panel.keys)) != n
        or not all(k in ACTIONS for k in panel.keys)
    ):
        raise ValueError("按键组合无效。")
    size = [18 * n + 12, 34]
    rows = [key_channel(i, ACTIONS[k]) for i, k in enumerate(panel.keys, 1)]
    signals = tuple("KEY_" + ACTIONS[k] for k in panel.keys)
    host = header(
        "J1",
        "HOST",
        [1030, 495 if n % 2 == 0 else 500],
        [size[0] / 2, 28, 0],
        signals,
        (
            Port("VCC_3V3", "supply"),
            Port("GND", "reference", 0),
            *(Port(s, "input") for s in signals),
        ),
    )
    return {
        "module": "keys-rc/1",
        "board_mm": size,
        "parts": assemble([*rows, host], size),
    }
