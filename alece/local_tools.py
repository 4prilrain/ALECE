"""Local desktop tools. Resolve only known executables, never run a discovery command."""

import os
import shutil
from contextvars import ContextVar
from pathlib import Path

# Each request (including a background drawing worker) gets its own paths.
paths = ContextVar("desktop_tool_paths", default=None)
KINDS = ("eda", "freecad", "platformio")


def checked(kind, value):
    """Normalize a manual selection. The GUI and Python belong to the same FreeCAD bin."""
    if (
        kind not in KINDS
        or not isinstance(value, str)
        or not value
        or not value.isprintable()
    ):
        return None
    candidate = Path(value)
    if not candidate.is_absolute() or value.startswith(("\\\\", "//")):
        return None
    try:
        if candidate.is_dir():
            if kind == "freecad" and (candidate / "bin").is_dir():
                candidate /= "bin"
            if kind == "platformio" and (candidate / "Scripts").is_dir():
                candidate /= "Scripts"
            candidate /= {
                "eda": "lceda-pro.exe",
                "freecad": "python.exe",
                "platformio": "pio.exe",
            }[kind]
        if not candidate.is_file():
            return None
        candidate = candidate.resolve(strict=True)
        name = candidate.name.lower()
        directory = candidate.parent
        if kind == "eda":
            if name != "lceda-pro.exe" or not (directory / "resources").is_dir():
                return None
        elif kind == "platformio":
            if name not in ("pio.exe", "platformio.exe", "pio", "platformio"):
                return None
            if os.name == "nt":
                if not name.endswith(".exe"):
                    return None
                root = directory.parent
                packages = [root / "Lib/site-packages", root / "site-packages"]
                if not any(
                    all(
                        (site / "platformio" / file).is_file()
                        for file in ("__main__.py", "cli.py")
                    )
                    for site in packages
                ):
                    return None
        else:
            if name not in ("freecad.exe", "freecadcmd.exe", "python.exe"):
                return None
            candidate = directory / "python.exe"
            if not all(
                (directory / f).is_file() for f in ("FreeCAD.pyd", "python.exe")
            ):
                return None
            if candidate.resolve().parent != directory:
                return None
        return str(candidate)
    except (OSError, RuntimeError, ValueError):
        return None


def _candidates(kind):
    if kind == "platformio":
        if override := os.getenv("ALECE_PLATFORMIO"):
            yield override
            return
        for name in ("pio", "platformio"):
            yield shutil.which(name)
        venv = Path.home() / ".platformio/penv"
        for binary in ("Scripts/pio.exe", "bin/pio"):
            yield str(venv / binary)
        return
    if kind == "eda":
        yield shutil.which("lceda-pro.exe") or shutil.which("lceda-pro")
    else:
        yield os.getenv("ALECE_FREECAD_PYTHON")
        yield os.getenv("CODEX_FREECAD_PYTHON")
        yield shutil.which("freecad.exe")
    for var in ("ProgramFiles", "LOCALAPPDATA", "ProgramFiles(x86)"):
        root = os.getenv(var)
        if not root:
            continue
        directory = Path(root) / "Programs" if var == "LOCALAPPDATA" else Path(root)
        if kind == "eda":
            yield str(directory / "LCEDA-Pro" / "lceda-pro.exe")
        else:
            for install in sorted(directory.glob("FreeCAD*"), reverse=True):
                yield str(install / "bin" / "python.exe")


def locate(kind, manual=""):
    # A missing manual choice must not silently run another installation.
    if manual:
        return checked(kind, manual)
    for item in _candidates(kind):
        if item and (found := checked(kind, item)):
            return found
    return None


def discover(overrides):
    return {kind: locate(kind, overrides.get(kind)) for kind in KINDS}


def browse(kind):
    """Use the native Windows common dialog; a web file input only returns a fake path."""
    if os.name != "nt":
        raise OSError
    import ctypes as c
    from ctypes import wintypes as w

    class OpenFile(c.Structure):
        _fields_ = [
            ("size", w.DWORD),
            ("owner", w.HWND),
            ("instance", w.HINSTANCE),
            ("filter", w.LPCWSTR),
            ("custom", w.LPWSTR),
            ("max_custom", w.DWORD),
            ("index", w.DWORD),
            ("file", w.LPWSTR),
            ("max_file", w.DWORD),
            ("filename", w.LPWSTR),
            ("max_name", w.DWORD),
            ("directory", w.LPCWSTR),
            ("title", w.LPCWSTR),
            ("flags", w.DWORD),
            ("offset", w.WORD),
            ("extension", w.WORD),
            ("default_ext", w.LPCWSTR),
            ("data", w.LPARAM),
            ("hook", c.c_void_p),
            ("template", w.LPCWSTR),
            ("reserved", c.c_void_p),
            ("unused", w.DWORD),
            ("extra", w.DWORD),
        ]

    # OPENFILENAMEW expresses the filename and extension offsets as WORDs.
    buf = c.create_unicode_buffer(1 << (c.sizeof(w.WORD) * 8))
    dialog = OpenFile()
    dialog.size = c.sizeof(dialog)
    dialog.title, pattern = {
        "eda": ("嘉立创 EDA 专业版", "lceda-pro.exe"),
        "freecad": ("FreeCAD", "freecad.exe;python.exe;freecadcmd.exe"),
        "platformio": ("PlatformIO", "pio.exe;platformio.exe"),
    }.get(kind, ("", ""))
    if kind in ("switch", "cap", "socket", "other"):
        label = {
            "switch": "轴体",
            "cap": "键帽",
            "socket": "热插拔轴座",
            "other": "自购件",
        }[kind]
        dialog.title, pattern = f"选择已按 PCB 顶面定位的{label} STEP", "*.step;*.stp"
    dialog.filter = f"{dialog.title}\0{pattern}\0\0"
    dialog.file, dialog.max_file = c.cast(buf, w.LPWSTR), len(buf)
    # Explorer / file must exist / path must exist / no change-dir / hide read-only
    dialog.flags = 0x80000 | 0x1000 | 0x800 | 0x8 | 0x4
    if c.windll.comdlg32.GetOpenFileNameW(c.byref(dialog)):
        return buf.value
    if c.windll.comdlg32.CommDlgExtendedError():
        raise OSError
    return None
