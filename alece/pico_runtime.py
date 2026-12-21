"""Pinned upstream Pico runtime; never mount, reset, flash or write a device."""

import ast
import hashlib
import os
import struct
import tempfile
import urllib.request
import wave
from pathlib import Path

from .circuit import require
from .panel_firmware import RATE

NAME = "adafruit-circuitpython-raspberry_pi_pico-en_US-11.0.0.uf2"
URL = "https://downloads.circuitpython.org/bin/raspberry_pi_pico/en_US/" + NAME
SHA = "d6e78f12c2d1be4454a6d794d745274286a42e335644eba30632fbf6dcb395c5"
SIZE = 1849856
MODULES = {
    "board",
    "time",
    "keypad",
    "rotaryio",
    "usb_hid",
    "busio",
    "audiocore",
    "audiomixer",
    "audiopwmio",
}


def validate(raw):
    require(len(raw) == SIZE, "UF2 文件长度不符")
    for i in range(SIZE // 512):
        require(
            struct.unpack_from("<8I", raw, i * 512)
            == (
                0x0A324655,
                0x9E5D5157,
                0x2000,
                0x10000000 + 256 * i,
                256,
                i,
                SIZE // 512,
                0xE48BFF56,
            )
            and struct.unpack_from("<I", raw, i * 512 + 508)[0] == 0x0AB16F30,
            "UF2 块或目标芯片不符",
        )
    require(hashlib.sha256(raw).hexdigest() == SHA, "CircuitPython 摘要不符")
    payload = b"".join(raw[i + 32 : i + 288] for i in range(0, SIZE, 512))
    require(
        all(
            name.encode() + b"\x00" in payload
            for name in MODULES | {"raspberry_pi_pico", "11.0.0"}
        ),
        "固件模块标识不符",
    )
    return raw


def cache():
    return (
        Path(os.getenv("LOCALAPPDATA") or Path.home() / ".cache")
        / "ALECE"
        / "runtime"
        / NAME
    )


def load(path):
    require(
        path.is_file() and not path.is_symlink() and path.stat().st_size == SIZE,
        "UF2 缓存无效",
    )
    return validate(path.read_bytes())


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("运行时下载地址已变化")


def prepare(source=None):
    if source:
        raw = load(source)
    else:
        opener = urllib.request.build_opener(NoRedirect())
        with opener.open(URL, timeout=45) as reply:
            require(reply.url == URL, "运行时下载地址已变化")
            raw = validate(reply.read(SIZE + 1))
    path = cache()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as work:
        tmp = Path(work) / NAME
        tmp.write_bytes(raw)
        tmp.replace(path)
    return {"file": NAME, "sha256": SHA, "status": "cached"}


def inspect(root, bindings):
    folder = root / "firmware"
    tree = ast.parse((folder / "code.py").read_text("ascii"))
    imports = {
        n.name
        for row in ast.walk(tree)
        if isinstance(row, ast.Import)
        for n in row.names
    }
    require(
        imports <= MODULES
        and not any(isinstance(r, ast.ImportFrom) for r in ast.walk(tree)),
        "未核实的固件依赖",
    )
    for action in bindings["sounds"]:
        try:
            with wave.open(str(folder / (action + ".wav")), "rb") as f:
                count = f.getnframes()
                require(
                    f.getparams()[:3] == (1, 2, RATE)
                    and 0 < count <= 2 * RATE
                    and len(f.readframes(count)) == 2 * count,
                    "音频资源参数或长度不符",
                )
        except (wave.Error, EOFError) as exc:
            raise ValueError("音频资源损坏") from exc
    assets = {
        f.name: {
            "bytes": f.stat().st_size,
            "sha256": hashlib.sha256(f.read_bytes()).hexdigest(),
        }
        for f in folder.iterdir()
    }
    require(
        set(assets) == {"code.py", *(a + ".wav" for a in bindings["sounds"])},
        "程序文件不符",
    )
    status = "not_cached"
    if cache().exists():
        try:
            data = load(cache())
        except (ValueError, OSError):
            status = "invalid_cache"
        else:
            (root / "runtime").mkdir()
            (root / "runtime" / NAME).write_bytes(data)
            status = "bundled"
    return {
        "runtime": NAME,
        "url": URL,
        "sha256": SHA,
        "status": status,
        "imports": sorted(imports),
        "assets": assets,
        "device_verified": False,
    }


def devices(port=None):
    try:
        import serial
        from serial.tools.list_ports import comports
    except ImportError as exc:
        raise ValueError("需要安装 pySerial") from exc
    rows = [
        {
            "port": p.device,
            "vid": p.vid,
            "pid": p.pid,
            "product": p.product,
            "pico_hint": "raspberry pi pico" in (p.product or "").lower(),
        }
        for p in comports()
    ]
    if port is None:
        return rows
    require(
        any(p["port"] == port and p["vid"] is not None for p in rows),
        "请选择已枚举的 USB 串口",
    )
    with serial.Serial(port, 115200, timeout=2) as dev:
        raw = dev.read(4096)
    faults = [
        tag
        for tag in (
            "Traceback",
            "ImportError",
            "MemoryError",
            "OSError",
            "ValueError",
            "RuntimeError",
        )
        if tag.encode() in raw
    ]
    return {
        "port": port,
        "bytes": len(raw),
        "text": raw.decode("utf8", "replace"),
        "errors": faults,
        "status": "error" if faults else "data" if raw else "silent",
    }
