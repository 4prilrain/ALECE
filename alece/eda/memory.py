"""Wait before an expensive LCEDA operation, never retry an uncertain write."""

import json
import sys
import time


class ResourceTimeout(RuntimeError):
    """No operation was started at this stage."""


# Available physical RAM and system commit headroom, in MiB. A route runs
# inside an existing editor. The other stages start a fresh headless session.
MINIMUM = {
    "design": (1536, 3584),
    "route": (768, 2048),
    "close": (512, 1024),
    "verify": (1024, 2560),
    "export": (1280, 3072),
}
# Some Windows hosts release commit in waves several minutes apart. Keep
# one confirmed job alive across a peak, without repeating any EDA operation.
WAIT_SECONDS = 900
INTERVAL = 5


def headroom():
    """Available physical and committable MiB. No application or process inventory."""
    if sys.platform != "win32":
        return None
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_uint32),
            ("load", ctypes.c_uint32),
            ("total", ctypes.c_uint64),
            ("available", ctypes.c_uint64),
            ("limit", ctypes.c_uint64),
            ("commit", ctypes.c_uint64),
            ("virtual", ctypes.c_uint64),
            ("free_virtual", ctypes.c_uint64),
            ("reserved", ctypes.c_uint64),
        ]

    status = Status()
    status.length = ctypes.sizeof(status)
    try:
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return {"physical": status.available >> 20, "commit": status.commit >> 20}
    except (OSError, AttributeError):
        pass
    return None


def pressure(stage, sample):
    physical, commit = MINIMUM[stage]
    return sample is not None and (
        sample["physical"] < physical or sample["commit"] < commit
    )


def defer(root, stage, progress, *, timeout=WAIT_SECONDS):
    """After detecting pressure, require two consecutive good samples."""
    start = time.monotonic()
    first = current = headroom()
    if current is None:
        return
    ready = not pressure(stage, current)
    samples = []
    streak = 0
    while not ready:
        remaining = start + timeout - time.monotonic()
        if remaining <= 0:
            break
        if not samples or len(samples) % 6 == 0:
            progress(
                {
                    "state": "building",
                    "stage": "verify" if stage == "close" else stage,
                    "message": (
                        "正在等待内存释放，以核对并关闭本次绘图会话。"
                        if stage == "close"
                        else "系统可用内存较少，正在等待资源释放。"
                    )
                    + f"最多再等 {round(remaining)} 秒，恢复后会自动继续，无需重复点击。",
                }
            )
        time.sleep(min(INTERVAL, remaining))
        current = headroom()
        samples.append(current)
        streak = 0 if current is None or pressure(stage, current) else streak + 1
        ready = streak >= 2
    entry = {
        "stage": stage,
        "before_mib": first,
        "after_mib": current,
        "wait_ms": round((time.monotonic() - start) * 1000),
        "samples": samples,
        "ready": ready,
    }
    with (root / "memory.jsonl").open("a", encoding="utf-8") as f:
        print(json.dumps(entry), file=f)
    if not ready:
        detail = {
            "design": "尚未开始正式绘图",
            "route": "未启动布线",
            "close": "尚未确认绘图会话归属",
            "verify": "未启动独立重开",
            "export": "未启动制造资料导出",
        }[stage]
        raise ResourceTimeout(
            f"系统可用内存持续不足，{detail}。已保留本次记录，未重复写入。"
        )


def before_close(root, progress):
    """Leave room for the CLI to start before reading ownership, even on failure."""
    try:
        defer(root, "close", progress, timeout=180)
    except ResourceTimeout:
        # Waiting cannot replace the actual inventory lookup. Even at the
        # deadline try to close once if the editor still proves ownership.
        pass
