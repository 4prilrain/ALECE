"""Narrow offline adapter for new LCEDA Pro 4.1.128 boards, between sessions."""

import json
from hashlib import sha256

from ..host_verify import check
from .client import event


def _dump(obj):
    return json.dumps(
        obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def _object(pairs):
    data = dict(pairs)
    check(len(data) == len(pairs), "PCB 层记录字段重复。")
    return data


def _load(value):
    return json.loads(value, object_pairs_hook=_object)


def rewrite(source, identity, proto, *, study_layers=None):
    # The existing station contract remains four layers only. For a new study
    # the caller must first obtain the active layer IDs from the empty board.
    if study_layers is not None:
        check(
            type(study_layers) is int and study_layers in (4, 6, 8),
            "不支持的物理叠层。",
        )
    count = study_layers or 4
    inner = list(range(15, 15 + count - 2))
    # Preserve all library documents and unrelated records byte for byte. The
    # last record has no trailing separator. Reject other dialects, never guess.
    check(b"\r" not in source and source.endswith(b"}"), "未知 PCB 记录分隔符。")
    lines = source.split(b"|\n")
    rows = {}
    active = False
    board_count = 0
    top_ticket = 0
    meta = []
    for index, line in enumerate(lines):
        head, sep, body = line.partition(b"||")
        check(sep, "不完整的 PCB 记录。")
        record = _load(head)
        kind = record["type"]
        if kind == "DOCHEAD":
            doc = _load(body)
            active = doc["docType"] == "PCB"
            if active:
                board_count += 1
                check(
                    doc["uuid"] == identity["pcb"] and doc["editVersion"] == "4.1.128",
                    "未验证的 PCB 文档身份或编辑器版本。",
                )
        if not active:
            continue
        check(type(record["ticket"]) is int, "未知 PCB 记录编号。")
        top_ticket = max(top_ticket, record["ticket"])
        if kind == "META":
            meta.append(_load(body)["board"])
        if study_layers and kind in {
            "COMPONENT",
            "LINE",
            "VIA",
            "PAD",
            "POUR",
            "POLY",
            "POLYLINE",
            "FILL",
            "REGION",
        }:
            raise ValueError("仅可在新建空板中准备叠层。")
        if kind not in ("LAYER", "LAYER_PHYS"):
            continue
        key = _load(record["id"])
        check(
            isinstance(key, list)
            and len(key) == 2
            and key[0] == kind
            and type(key[1]) is int,
            "未知 PCB 层编号。",
        )
        key = tuple(key)
        check(key not in rows, "重复 PCB 层记录。")
        rows[key] = (index, record, _load(body))
    check(
        active and board_count == 1 and meta == [identity["board"]],
        "PCB 文档不唯一、非末文档或板身份不一致。",
    )
    types = {1: "TOP", 2: "BOTTOM", 361: "SUBSTRATE", **dict.fromkeys(inner, "SIGNAL")}
    for n, t in types.items():
        layer = rows["LAYER", n][2]
        check(
            layer["layerId"] == n
            and layer["layerType"] == t
            and layer["use"] is (n != 361),
            "非预期的初始图层。",
        )
    check(
        {n for kind, n in rows if kind == "LAYER_PHYS"}
        == {1, 2, 3, 4, 5, 6, 7, 8, 361},
        "仅接受新建主板的初始物理层。",
    )
    # Despite the advertised format unit, this exact build stores mil. Guard
    # against an editor change with real disk values before modifying anything.
    for n, expected in ((1, 1.379), (361, 59.449), (2, 1.378), (5, 0.394), (6, 0.394)):
        check(
            rows["LAYER_PHYS", n][2]["thickness"] == expected,
            "默认厚度或单位变化，拒绝套用叠层。",
        )

    order = [1]
    for i, layer in enumerate([*inner, 2]):
        order.extend([361 + i, layer])
    check([row["layer"] for row in proto["layers"]] == order, "铜与介质顺序不符。")
    check(
        {
            n
            for (kind, n), (_, _, row) in rows.items()
            if kind == "LAYER" and row["layerType"] == "SIGNAL" and row.get("use")
        }
        == set(inner),
        "存在未批准的活动内层。",
    )

    def put(kind, num, template, **props):
        nonlocal top_ticket
        i, h, v = rows[kind, template]
        if num != template:
            check((kind, num) not in rows, "目标层已存在。")
            top_ticket += 1
            h = dict(h, id=_dump([kind, num]).decode(), ticket=top_ticket)
            i = len(lines)
            lines.append(b"")
        lines[i] = _dump(h) + b"||" + _dump({**v, **props})

    for n in range(362, 360 + count):
        put("LAYER", n, 361, layerId=n, layerName=f"Dielectric{n - 360}")
    for order, layer in enumerate(proto["layers"]):
        n = layer["layer"]
        t = n if n in (1, 2) else 361 if layer["material"] else 1
        put(
            "LAYER_PHYS",
            n,
            t,
            thickness=round(layer["um"] / 25.4, 5),
            material=layer["material"],
            permittivity=layer["dk_assumed"],
            zIndex=9000 if n == 2 else 1000 + order,
        )
    return b"|\n".join(lines)


def _board(run):
    directory = run / "project"
    paths = list(directory.rglob("*.epcb2"))
    check(
        len(paths) == 1
        and directory.resolve() == run.resolve() / "project"
        and paths[0].resolve().is_relative_to(directory.resolve())
        and not paths[0].is_symlink(),
        "PCB 文件不唯一或不在新工程内。",
    )
    return paths[0]


def apply_stack(run, identity, proto, *, study_layers=None):
    path = _board(run)
    original = path.read_bytes()
    updated = rewrite(original, identity, proto, study_layers=study_layers)
    with (run / "stack-before.bin").open("xb") as backup:
        backup.write(original)
    staging = run / "stack-prepared.bin"
    with staging.open("xb") as output:
        output.write(updated)
    check(path.read_bytes() == original, "关闭会话后工程有外部变更。")
    staging.replace(path)
    event(run, "stack_applied", pcb=identity["pcb"], sha256=sha256(updated).hexdigest())


def verify_edit(run, identity, proto, history):
    expected = rewrite((run / "stack-before.bin").read_bytes(), identity, proto)
    check(_board(run).read_bytes() == expected, "PCB 与受限叠层变更不一致。")
    steps = [
        e
        for e in history
        if e["event"] in ("open", "closed", "stack_applied", "invoke")
    ]
    check(
        [e["event"] for e in steps]
        == [
            "open",
            "invoke",
            "invoke",
            "closed",
            "stack_applied",
            "open",
            "invoke",
            "closed",
        ]
        and steps[4]["pcb"] == identity["pcb"]
        and steps[4]["sha256"] == sha256(expected).hexdigest(),
        "缺少写入关闭后、重开前的唯一叠层变更记录。",
    )
