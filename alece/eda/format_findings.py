"""Explain strict LCEDA failures without changing their count or severity."""

from collections import Counter

from .. import pcb_readback
from ..circuit import require
from ..intent import strict_json
from . import format_review
from .native_pcb import documents, rows

LABEL_FIELDS = {
    "keyVisible",
    "valueVisible",
    "rotation",
    "color",
    "fillColor",
    "fontFamily",
    "fontSize",
    "underline",
    "italic",
    "fontWeight",
    "align",
}


def _classify(issue, data):
    field = issue.get("field")
    if issue["code"] != "SCHEMA_REQUIRED" or not field or field in data:
        return "other"
    doc, kind = issue.get("docType"), issue.get("type")
    if doc == "SCH_PAGE":
        if kind == "TEXT" and field == "strikeout":
            return "strikeout"
        if kind == "ATTR" and data.get("key") == "NO_CONNECT" and field in LABEL_FIELDS:
            return "nc_style"
    if doc == "FOOTPRINT":
        if kind == "ATTR" and field in {"bold", "italic"}:
            return "footprint_style"
        if kind == "PAD" and field == "padLen":
            return "pad_length"
    if doc == "PCB" and (kind, field) in (
        ("PRIMITIVE", "display"),
        ("PREFERENCE", "preferenceConfig"),
    ):
        return "board_settings"
    return "other"


def _embedded(source, obs):
    """Bind each footprint via to its component, PAD_NET and live editor measurement."""
    docs, board = documents(source)
    require(docs.get(("PCB", obs["identity"]["pcb"])) is board, "过孔所属板图不符")
    pcb_readback.verify(docs, board, obs)
    props = {
        (item["parentId"], item["key"]): item["value"]
        for _, item in rows(board, "ATTR")
        if item["key"] in ("Designator", "Footprint")
    }
    measured = {v["primitiveId"]: v for v in obs["copper"]["vias"]}
    result = {}
    for owner, _ in rows(board, "COMPONENT"):
        fp = docs["FOOTPRINT", props[owner, "Footprint"]]
        for local, _ in rows(fp, "VIA"):
            uid = owner + local
            hit = measured[uid]
            result[owner, local, local] = {
                "ref": props[owner, "Designator"],
                "net": hit["net"],
                "id": uid,
                "x_mil": hit["x"],
                "y_mil": hit["y"],
            }
    return result, dict(rows(board, "PAD_NET"))


def _line(item, lines):
    n = item.get("fileLine")
    if type(n) is not int or not 1 <= n <= len(lines):
        return None
    descriptor, _, data = lines[n - 1].partition("||")
    header = strict_json(descriptor)
    if header.get("type") != item.get("type") or header.get("id") != item.get("id"):
        return None
    return strict_json(data.rstrip().removesuffix("|"))


def evidence(folder, project, report, obs):
    """Keep truncated or unclassified errors visible as unresolved."""
    from ..pcb_delivery import MAX_MEMBER

    counts, linked = Counter(), []
    seen = set()
    for key, summary in report["files"].items():
        if not summary.get("error"):
            continue
        path = project.parent / key
        data = format_review._read(
            folder / (path.name + ".json"), format_review.DETAIL_LIMIT
        )
        source = format_review._read(path, MAX_MEMBER)
        require(
            format_review._sha(source) == summary["sha256"]
            and format_review._sha(data) == summary["report_sha256"],
            "严格校验所用文档或报告已变化",
        )
        stream = source.decode("utf-8-sig")
        lines = stream.split("\n")
        issues = strict_json(data.decode("utf-8-sig"))["value"]["problems"]
        bindings = None
        for issue in issues:
            if issue["severity"] != "error":
                continue
            value = _line(issue, lines)
            if not isinstance(value, dict):
                continue
            if (
                key == "project/pcb/PCB1.epcb2"
                and issue["code"] == "REF_DANGLING"
                and issue.get("type") == "PAD_NET"
                and issue.get("field") == "id[3]"
                and issue.get("docType") == "PCB"
                and issue.get("docUuid") == obs["identity"]["pcb"]
            ):
                if bindings is None:
                    bindings, actual = _embedded(stream, obs)
                token = issue["id"]
                record = strict_json(token)
                if type(record) is list and len(record) == 4 and record[0] == "PAD_NET":
                    via = bindings.get(tuple(record[1:]))
                    if (
                        via
                        and via["id"] == issue.get("value")
                        and via["id"] not in seen
                        and value == actual.get(token)
                        and value.get("padNet") == via["net"]
                    ):
                        linked.append({**via, "line": issue["fileLine"]})
                        seen.add(via["id"])
                        counts["via_readback"] += 1
                        continue
            counts[_classify(issue, value)] += 1
    rest = report["error"] - sum(counts.values())
    require(rest >= 0, "严格校验错误数量异常")
    if rest:
        counts["other"] += rest
    return {"groups": dict(counts), "vias": linked}
