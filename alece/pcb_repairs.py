"""Join the original reviewer's edits to the *delivered* LCEDA terminals."""

import re

from . import model_review
from .circuit import require

TITLE = "原模型复核与绘图回读"
COUNT = "已独立重开原理图与 PCB，核对 "
OPEN = "专用开路脚复核 · "
UNWIRED = "无外接网络"


def observed(record, proof):
    """Copy only the last accepted pin changes. No prompt, reasoning or free text."""
    model_review.verify_record(record)
    last = record["model_reviews"][-1]
    draft = model_review.pins(record["wiring_inputs"][-1])
    ends = proof["endpoints"]
    require(
        last["status"] in ("applied", "reviewed")
        and len(last["compiled"]) == len(ends)
        and not proof["changed_after_review"],
        "缺少已接受的原模型修订或重开结果已变化",
    )
    result = []
    for change, end in zip(last["response"]["changes"], ends, strict=True):
        pin = change["pin"]
        require(
            pin == end["pin"]
            and change["before"] == draft[pin]
            and end["matches"] is True
            and end["expected"] == last["compiled"][pin] == end["actual"],
            "原模型的接线初稿、修订或重开回读不符",
        )
        result.append(
            {
                "pin": pin,
                "before": draft[pin],
                "net": end["actual"],
                "part": end["code"],
                "pads": end["pads"],
            }
        )
    return result


def _terminal(parts, pin):
    ref, _, number = pin.partition(".")
    part = parts.get(ref)
    require(part and number in part["pins"], "原模型复核引用的物理脚不存在")
    return part, number, part["pins"][number]


def reopened(changes, obs):
    """Report just the newly measured pins. The draft cannot be read from a PCB."""
    placed = {row["ref"]: row for row in obs["placed"]}
    measured = []
    for change in changes:
        pin = change["pin"]
        ref, number = pin.split(".", 1)
        device = placed[ref]
        pads = [net or None for n, net in device["pads"] if n == number]
        require(
            device["code"] == change["part"]
            and type(change["pads"]) is int
            and len(pads) == change["pads"] > 0
            and all(net == change["net"] for net in pads),
            "独立重开的焊盘与原模型修订记录不一致",
        )
        measured.append(
            {"pin": pin, "part": device["code"], "net": pads[0], "pads": len(pads)}
        )
    return measured


def _open_checks(lines, index, parts, floating):
    """A reviewed pin can subsequently be connected, marked NC, or still floating."""
    rows = [
        line
        for line in lines
        if line.partition("）· ")[2].startswith(
            ("ERC 浮脚 · ", "不连接标记 · ", "已接 ")
        )
    ]
    if not rows and not floating and not any(s.startswith(OPEN) for s in lines):
        return
    heading = (
        f"{OPEN}原模型逐脚判断 {len(rows)} 项。"
        f"实测 ERC 浮脚 {floating} 个，保留全部告警。"
    )
    require(
        [s for s in lines if s.startswith(OPEN)] == [heading]
        and lines[index : index + 1 + len(rows)] == [heading, *rows],
        "制造说明中原模型的逐脚复核数量或 ERC 浮脚统计不符",
    )
    seen = set()
    count = 0
    for line in rows:
        pin, _, tail = line.partition("（")
        label, _, detail = tail.partition("）· ")
        state, action, source = detail.split(" · ", 2)
        part, number, net = _terminal(parts, pin)
        require(
            pin not in seen and label and action.strip() and source.strip(),
            "制造说明的专用脚重复或缺少复核依据",
        )
        seen.add(pin)
        if "sheet_pins" in part:
            _, name, marked = part["sheet_pins"][number]
            expected = "已接 " + net if net else "不连接标记" if marked else "ERC 浮脚"
            require(
                label == name and state == expected,
                "原模型复核的脚名、开路状态或实接与原生图页不符",
            )
        else:
            require(
                state == "已接 " + net if net else state in ("不连接标记", "ERC 浮脚"),
                "原模型复核的开路状态与 PCB 不符",
            )
        count += state == "ERC 浮脚"
    require(count == floating, "逐脚复核的浮脚与 ERC 数量不符")


def verify(manifest, lines, parts):
    """Older receipts only contain the final terminals in the manufacturing note."""
    require(lines.count(TITLE) == 1, "原模型复核说明重复或缺失")
    start = lines.index(TITLE) + 1
    rows = [s for s in lines if s.endswith(" 个焊盘") and " · " in s]
    heading = f"{COUNT}{len(rows)} 处模型修订的端点。"
    require(
        [s for s in lines if s.startswith(COUNT)] == [heading]
        and lines[start : start + 1 + len(rows)] == [heading, *rows],
        "制造说明中的原模型修订端点数量或位置不符",
    )
    _open_checks(lines, start + 1 + len(rows), parts, manifest["erc"]["floating"])
    changes = manifest.get("repairs")
    if "repairs" in manifest:
        require(
            type(changes) is list and len(changes) == len(rows),
            "原模型修订清单与制造说明的端点数量不符",
        )
    seen = set()
    for i, line in enumerate(rows):
        pin = line.partition(" · ")[0]
        part, number, net = _terminal(parts, pin)
        code, pads = part["code"], part["pad_counts"][number]
        require(
            pin not in seen
            and pads > 0
            and line == f"{pin} · {code} · {net or UNWIRED} · {pads} 个焊盘",
            "原模型修订的端点重复，或料号、网络、焊盘数与原生文件不符",
        )
        seen.add(pin)
        if changes is not None:
            item = changes[i]
            require(
                type(item) is dict
                and set(item) == {"pin", "before", "net", "part", "pads"}
                and type(item["pads"]) is int
                and (item["pin"], item["part"], item["net"], item["pads"])
                == (pin, code, net, pads)
                and type(item["before"]) is str
                and re.fullmatch(r"[A-Za-z0-9_+./ -]{1,48}", item["before"])
                and re.search("[A-Za-z0-9]", item["before"]),
                "原模型修订清单与制造说明、立创料号或原生焊盘不一致",
            )
