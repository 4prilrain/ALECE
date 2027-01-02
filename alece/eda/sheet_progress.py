"""Read-only observations of a possibly unfinished local schematic.

A page can be auto-saved partway through component placement. Report file and
designator counts only. No observation here can authorize a write or a handoff.
"""

import json
import re
from functools import lru_cache

from .native_pcb import rows, sheet_documents


@lru_cache(maxsize=32)
def _references(path, size, modified):
    if size > 8_000_000 or path.resolve() != path:
        return None
    try:
        with path.open("rb") as f:
            raw = f.read(size + 1)
        if len(raw) != size or path.stat().st_mtime_ns != modified:
            return None
        _, _, page = sheet_documents(raw.decode("utf-8-sig"))
        parts = {uid for uid, _ in rows(page, "COMPONENT")}
        refs = [
            attr["value"]
            for _, attr in rows(page, "ATTR")
            if attr.get("key") == "Designator" and attr["parentId"] in parts
        ]
        if all(type(v) is str and v.strip() for v in refs):
            return tuple(refs)
    except (OSError, KeyError, TypeError, ValueError, AttributeError, RecursionError):
        pass
    return None


def counts(core, expected, parts=None):
    folder = core / "project/sch/Schematic1"
    if type(expected) is not int or expected <= 0:
        return {}
    try:
        if folder.resolve() != folder or not folder.is_dir():
            return {}
        pages, names = 0, []
        readable = type(parts) is int and parts > 0
        # Only visit actual files, even if an interrupted job claimed many pages.
        for sheet in folder.iterdir():
            match = re.fullmatch(r"P([1-9][0-9]*)\.esch2", sheet.name)
            if not match or int(match[1]) > expected:
                continue
            if not sheet.is_file() or sheet.resolve() != sheet:
                continue
            stat = sheet.stat()
            if not stat.st_size:
                continue
            pages += 1
            if readable:
                found = _references(sheet, stat.st_size, stat.st_mtime_ns)
                if found is None or len(names) + len(found) > parts:
                    readable = False
                else:
                    names.extend(found)
        info = {"written_sheets": pages}
        if readable and len(set(names)) == len(names) <= parts:
            info["written_parts"] = len(names)
        return info
    except (OSError, RuntimeError):
        return {}


def interruption(core):
    """Read only the static JSON input line, including on older failed jobs."""
    source = core / "compose.js"
    try:
        if source.resolve() != source:
            return ""
        with source.open("rb") as f:
            if f.readline(100).strip() != b"const result = await (async () => {":
                return ""
            line = f.readline(2_000_000).strip()
        if not line.startswith(b"const input = ") or not line.endswith(b";"):
            return ""
        request = json.loads(line[len(b"const input = ") : -1])
        if request.get("reuse"):
            return ""
        design = request["design"]
        expected, parts = len(design["pages"]), len(design["parts"])
        info = counts(core, expected, parts)
        if not info:
            return ""
        result = f"磁盘上可见 {info['written_sheets']} / {expected} 个图页文件"
        if "written_parts" in info:
            result += f"，读到 {info['written_parts']} / {parts} 个器件位号"
        return result + "，尚未完成核验。"
    except (OSError, RuntimeError, KeyError, ValueError, TypeError, AttributeError):
        return ""
