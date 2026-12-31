"""Match LCEDA project index entries to the identities in the saved documents."""

from ..circuit import require
from ..pcb_review import parse

PANEL = "panel/Panel1.epan2"
SCHEMATIC = "sch/Schematic1/Schematic1.ecfg"
SHEET = "sch/Schematic1/P{}.esch2"
PCB = "pcb/PCB1.epcb2"


def records(data):
    lines = data.decode("utf-8-sig").rstrip().split("\n")
    for n, line in enumerate(lines, 1):
        line = line.rstrip()
        header, sep, body = line.partition("||")
        require(sep and (line.endswith("|") or n == len(lines)), "原生文档记录不完整")
        value = body.removesuffix("|")
        yield parse(header)["type"], parse(value) if value else None


def metadata(data, kind, title, **links):
    doc_id, meta, active = None, None, False
    for key, obj in records(data):
        if key == "DOCHEAD":
            active = obj["docType"] == kind
            if active:
                require(doc_id is None, "原生文档身份重复")
                doc_id = obj["uuid"]
        elif active and key == "META":
            require(meta is None, "原生文档索引重复")
            meta = obj
    require(
        doc_id
        and meta
        and meta["title"] == title
        and all(meta[k] == v for k, v in links.items()),
        "原生文档名称或所属工程不符",
    )
    return doc_id


def verify(index, read, pages, *, sheet_ids=None):
    """Verify a single board and schematic. PCB records are checked separately."""
    result, registered = _inspect(index, read, pages, sheet_ids=sheet_ids)
    require(registered, "工程索引缺少拼板登记")
    return result


def unregistered_panel(index, read, expected):
    """Classify a failed blank save only. Never return an approved identity."""
    ids, registered = _inspect(index, read, 1)
    require(all(expected[k] == v for k, v in ids.items()), "空白工程身份发生变化")
    return not registered


def _inspect(index, read, pages, *, sheet_ids=None):
    profile = parse(index.decode("utf-8-sig"))["profile"]

    def single(section, label=None, **fields):
        ((uid, row),) = profile[section].items()
        require(
            uid
            and uid == row["uuid"]
            and (not label or row["title"] == label)
            and all(row[k] == v for k, v in fields.items()),
            "工程索引的文档身份或所属板不一致",
        )
        return uid

    board = single("boards")
    pcb = single("pcbs", "PCB1", board=board)
    sch = single("schematics", name="Schematic1", board=board)
    panel = metadata(read(PANEL), "PANEL", "Panel1")
    registered = profile["panels"] != {}
    require(
        metadata(read(SCHEMATIC), "SCH", "Schematic1", board=board) == sch
        and (not registered or single("panels", "Panel1") == panel)
        and len(profile["sheets"]) == pages,
        "工程入口、原理图、拼板或图页数量不一致",
    )
    seen = {board, pcb, sch, panel}
    require(len(seen) == 4, "工程文档身份重复")
    for i in range(1, pages + 1):
        title = f"P{i}"
        uid = metadata(
            read(SHEET.format(i)), "SCH_PAGE", title, schematic=sch, zIndex=i
        )
        row = profile["sheets"][uid]
        require(
            uid not in seen
            and (
                sheet_ids is None
                or (len(sheet_ids) == pages and sheet_ids[i - 1] == uid)
            )
            and row["uuid"] == uid
            and row["title"] == title
            and row["zIndex"] == i
            and row["schematic_uuid"] == sch,
            "图页顺序、身份或所属原理图不符",
        )
        seen.add(uid)
        if i == 1:
            page = uid
    return {"board": board, "pcb": pcb, "sch": sch, "page": page}, registered
