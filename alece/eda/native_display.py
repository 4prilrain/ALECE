"""Complete only display fields flagged by LCEDA on newly generated documents.

This is a byte-preserving transformation of the writer's closed files. Never
rewrite a library document, a design rule, a pin, text or a placement.
"""

import json
from collections import defaultdict

from ..circuit import require
from ..pcb_review import parse

NC_DISPLAY = {
    "keyVisible": False,
    "valueVisible": False,
    "rotation": 0,
    "color": None,
    "fillColor": None,
    "fontFamily": None,
    "fontSize": None,
    "underline": None,
    "italic": None,
    "fontWeight": None,
    "align": "LEFT_BOTTOM",
}
PRIMITIVES = ("DRC", "PROHIBITEDREGION", "BOARDSHAPE", "PARTITION")
SCOPES = {
    ("SCH_PAGE", "TEXT"): {"strikeout": False},
    ("SCH_PAGE", "ATTR"): NC_DISPLAY,
    ("PCB", "PRIMITIVE"): {"display": True},
    ("PCB", "PREFERENCE"): {"preferenceConfig": ""},
}


def _supported(kind, uid, data):
    if kind == "TEXT":
        return (
            isinstance(data.get("value"), str)
            and {"x", "y", "rotation", "fontSize", "underline", "align"} <= data.keys()
        )
    if kind == "ATTR":
        return (
            data.get("key") == "NO_CONNECT"
            and data.get("value") == "yes"
            and isinstance(data.get("parentId"), str)
            and data["parentId"]
            and {"x", "y"} <= data.keys()
        )
    if kind == "PRIMITIVE":
        return (
            set(data) == {"color"}
            and isinstance(data["color"], str)
            and uid in {f'["PRIMITIVE","{name}",0]' for name in PRIMITIVES}
        )
    return (
        kind == "PREFERENCE"
        and uid == "PREFERENCE"
        and {"routingMode", "routingCorner", "lastTrackWidth"} <= data.keys()
    )


def _missing(issues, doc_type, uuid):
    rows = defaultdict(list)
    for issue in issues:
        kind = issue.get("type")
        defaults = SCOPES.get((doc_type, kind), {})
        if (
            issue["severity"] == "error"
            and issue["code"] == "SCHEMA_REQUIRED"
            and issue.get("docType") == doc_type
            and issue.get("field") in defaults
        ):
            require(
                issue.get("docUuid") == uuid
                and type(issue.get("fileLine")) is int
                and issue["fileLine"] > 0
                and type(issue.get("id")) is str
                and issue["id"],
                "原生显示问题缺少已核实的文档、行号或图元身份",
            )
            rows[issue["fileLine"]].append(issue)
    return rows


def _append(line, data, add):
    end = line.rfind(b"}")
    require(end >= 0 and line[end + 1 :].strip() in (b"", b"|"), "原生图元记录不完整")
    extra = json.dumps(add, separators=(",", ":"), allow_nan=False).encode("ascii")
    result = line[:end] + b"," + extra[1:-1] + line[end:]
    body = result.partition(b"||")[2].strip().removesuffix(b"|")
    require(parse(body.decode()) == {**data, **add}, "补充显示字段后原生记录不符")
    return result


def render(source, doc_type, uuid, issues):
    """Return bytes and a per-record log. An existing value is never a default."""
    missing = _missing(issues, doc_type, uuid)
    if not missing:
        return source, []
    lines = source.split(b"\n")
    changes = []
    seen = set()
    active = found = False
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        header, sep, value = line.partition(b"||")
        require(sep, "原生图元记录没有分隔符")
        meta = parse(header.decode("utf-8-sig"))
        kind, uid = meta["type"], meta.get("id")
        body = value.strip().removesuffix(b"|")
        if kind == "DOCHEAD":
            doc = parse(body.decode())
            active = doc["docType"] == doc_type
            if active:
                require(not found and doc["uuid"] == uuid, "原生文件的主文档身份异常")
                found = True
            continue
        if not active or (doc_type, kind) not in SCOPES:
            continue
        if (kind, uid) in seen:
            raise ValueError("原生显示记录身份重复")
        seen.add((kind, uid))
        if n not in missing:
            continue
        matches = missing.pop(n)
        keys = {item["field"] for item in matches}
        require(
            len(keys) == len(matches)
            and all(item["id"] == uid and item["type"] == kind for item in matches)
            and body,
            "严格校验错误和原生图元不一致",
        )
        data = parse(body.decode())
        require(isinstance(data, dict) and keys.isdisjoint(data), "原生显示字段已有值")
        if not _supported(kind, uid, data):
            continue
        defaults = SCOPES[doc_type, kind]
        if keys != defaults.keys() - data.keys():
            continue
        add = {key: v for key, v in defaults.items() if key in keys}
        lines[n - 1] = _append(line, data, add)
        changes.append({"line": n, "type": kind, "id": uid, "fields": add})
    require(found and not missing, "无法定位报告所指的原生图元")
    return b"\n".join(lines), changes
