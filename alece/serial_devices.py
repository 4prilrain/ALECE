"""Enumerate USB serial ports. Only listen when a port is explicitly selected."""

from .circuit import require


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
