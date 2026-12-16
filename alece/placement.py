"""Place only on a new copy; independently re-read the native layout and every pad."""

import itertools
from hashlib import sha256

from . import board_intent, board_review, pad_check, pcb_import
from .eda.client import LCEDA, event, write
from .sheet import require
from .workflow import fingerprint, read

SCHEMA = "alece.placement/1"


def proposal(path, card, review_id):
    plans = card.get("board_plans", {})
    sheet = card.get("active_sheet", {})
    require(
        sheet.get("state") == "review"
        and not sheet.get("errors")
        and not sheet.get("warnings")
        and "checks" in plans
        and path.name == card["id"],
        "原理图或焊盘未通过复核。",
    )
    review = next(
        (r for r in plans["checks"]["records"] if fingerprint(r) == review_id), None
    )
    require(
        review
        and review["draft_allowed"]
        and review["source"] == path.name
        and not review["conflicts"],
        "请先完成安装条件核对并解决冲突，保存后再生成布局。",
    )
    plan = next(p for p in plans["records"] if fingerprint(p) == review["plan_id"])
    require(
        board_intent.study(path, card, plan["choices"]) == plan
        and board_review.review(card, review["plan_id"], review["answers"]) == review,
        "预排或核对条件已变化。",
    )
    codes = {part["ref"]: part["code"] for part in card["pad_review"]["items"]}
    layout = {
        **plan["choices"],
        "boxes": [{**b, "code": codes[b["ref"]]} for b in plan["boxes"]],
        "holes": review["mechanical"]["holes"],
    }
    approval = fingerprint(
        SCHEMA, path.name, read(path / "core/receipt.json"), plan, review, layout
    )
    return {
        "source": path.name,
        "review_id": review_id,
        "approval": approval,
        "layout": layout,
        "plan": plan,
        "review": review,
    }


def snapshot(path, source, proposal):
    """Hold only the verified files and the selected study and review, never sibling drafts."""
    require(
        path.resolve() == path and not path.is_relative_to(source),
        "布局必须写入新目录。",
    )
    base = path / "basis" / source.name
    files = {}
    for group in ("core", "origin"):
        for k, v in read(source / group / "receipt.json")["files"].items():
            require(
                ".." not in k and not k.startswith(("/", "\\")) and ":" not in k,
                "依据路径异常。",
            )
            files[group + "/" + k] = v
    for k in (
        "decision.json",
        "brief.json",
        "core/receipt.json",
        "origin/receipt.json",
    ):
        files[k] = sha256((source / k).read_bytes()).hexdigest()
    pcb_import._copy(source, base, files)
    board_intent.store(base, proposal["plan"])
    board_intent.store_record(board_review.directory(base), proposal["review"])
    return base


def files(root, operation="place"):
    paths = [
        root / k
        for k in (operation + ".json", "observe.json", "sessions.json", "review.json")
    ]
    paths.extend(f for f in (root / "project").rglob("*") if not f.is_dir())
    if (root / "pcb.png").exists():
        paths.append(root / "pcb.png")
    require(
        all(p.resolve() == p and p.is_file() for p in paths), "布局依据缺失或路径变化。"
    )
    return {
        p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
        for p in paths
    }


def create(path, base, plan, progress):
    root = path / "core"
    source = base / "core"
    original = read(source / "receipt.json")["files"]
    require(original == pcb_import._files(source), "焊盘副本已变化。")
    pcb_import._copy(
        source, root, {k: v for k, v in original.items() if k.startswith("project/")}
    )
    index = pad_check.document(root / "project", ".eprj3")
    client = LCEDA(root, index)
    event(root, "approved", sha256=plan["approval"])
    progress("design", "正在独立副本写板框、所选安装孔与器件位置，不布线。")
    with client.session("placement") as writer:
        saved = client.invoke(
            "place",
            {
                "name": index.stem,
                "documents": read(source / "observe.json")["identity"],
                "layout": plan["layout"],
            },
        )
    progress("audit", "正在独立重开，检查坐标、孔位和逐脚网络。")
    with client.session("read") as reader:
        require(writer != reader, "回读会话不独立。")
        client.invoke(
            "observe",
            {
                "name": index.stem,
                "expected": saved["identity"],
                "pad_check": True,
                "placement": True,
                "preview": root.as_posix(),
            },
        )
    write(root / "sessions.json", pcb_import._proof(root, index, "place"))
    result = audit(root, base, plan)
    write(root / "review.json", result)
    write(root / "receipt.json", {"approval": plan["approval"], "files": files(root)})
    return result


def restore(path, base, plan):
    root = path / "core"
    require(
        read(root / "receipt.json")
        == {"approval": plan["approval"], "files": files(root)},
        "布局工程或证据已变化。",
    )
    report = audit(root, base, plan)
    require(
        report == read(root / "review.json") and report["state"] == "review",
        "布局复算与记录不符。",
    )
    return report


def _near(mil, um, tolerance=0.03):
    # Native file: 0.001 mil resolution. Some free-pad API fields have only 0.1 mil.
    return type(mil) in (int, float) and abs(mil * 25.4 - um) <= tolerance


def _rectangle(poly, w, h):
    require(len(poly) == 11 and poly[2] == "L", "板框不是闭合直线矩形。")
    coords = poly[:2] + poly[3:]
    points = []
    for x, y in zip(coords[::2], coords[1::2], strict=True):
        options = [
            (a, b) for a in (0, w) for b in (0, h) if _near(x, a) and _near(y, b)
        ]
        require(len(options) == 1, "板框顶点与批准尺寸不同。")
        points.append(options[0])
    require(
        points[0] == points[-1]
        and len(set(points)) == 4
        and all(a[0] == b[0] or a[1] == b[1] for a, b in itertools.pairwise(points)),
        "板框未闭合、重复或自交。",
    )


def geometry(layout, obs, board, count):
    w, h = layout["width"] * 1000, layout["height"] * 1000
    require(
        len(board.get("POLY", [])) == len(obs["outline"]) == obs["outlines"] == 1,
        "板框不唯一。",
    )
    uid, poly = board["POLY"][0]
    line = obs["outline"][0]
    require(
        uid == line["primitiveId"]
        and poly["layerId"] == line["layer"] == 11
        and poly["width"] == line["lineWidth"] == 6
        and not poly["netName"]
        and not line["net"]
        and poly["polyType"] == "NORMAL",
        "板框层、类型或线宽变化。",
    )
    _rectangle(poly["path"], w, h)
    _rectangle(line["polygon"]["polygon"], w, h)
    native = {i["num"]: i for _, i in board.get("PAD", [])}
    measured = {i["number"]: i for i in obs["mounts"]}
    holes = layout["holes"]
    require(
        len(native)
        == len(board.get("PAD", []))
        == len(measured)
        == len(obs["mounts"])
        == len(holes)
        and obs["pad_count"] == count + len(holes),
        "安装孔数量或编号不符。",
    )
    for hole in holes:
        ref = hole["ref"]
        x = hole["x"]
        y = h - hole["y"]
        d = hole["drill_um"]
        require(ref in native and ref in measured, f"{ref} 安装孔缺失。")
        a, b = native[ref], measured[ref]
        require(
            a["layerId"] == b["layer"] == 12
            and not a["netName"]
            and not b["net"]
            and a["plated"] is b["plated"] is False
            and not a["specialPad"]
            and a["padOffsetX"] == a["padOffsetY"] == b["dx"] == b["dy"] == 0
            and _near(a["centerX"], x)
            and _near(a["centerY"], y)
            and _near(b["x"], x, 1.3)
            and _near(b["y"], y, 1.3),
            f"{ref} 坐标、层、金属化或网络不符。",
        )
        require(
            a["hole"]["holeType"] == b["hole"][0] == "ROUND"
            and a["defaultPad"]["padType"] == b["pad"][0] == "ELLIPSE"
            and all(
                _near(a[k][axis], d)
                for k in ("hole", "defaultPad")
                for axis in ("width", "height")
            )
            and _near(b["hole"][1], d)
            and all(_near(b["pad"][axis], d, 1.3) for axis in (1, 2)),
            f"{ref} 孔径或焊盘外形不符。",
        )
    positions = {c["ref"]: c for c in obs["placed"]}
    require(
        len(positions) == len(obs["placed"]) == len(layout["boxes"]), "位号数量不符。"
    )
    verified = []
    for box in layout["boxes"]:
        ref = box["ref"]
        require(ref in positions, f"{ref} 缺失。")
        c = positions[ref]
        x, y, angle = c["at"]
        require(
            c["code"] == box["code"]
            and c["side"] == 1
            and angle == 0
            and _near(x, box["x"])
            and _near(y, h - box["y"]),
            f"{ref} 位置、朝向或型号不符。",
        )
        verified.append(
            {
                "ref": ref,
                "x": round(x * 25.4),
                "y": round(h - y * 25.4),
                "rotation": angle,
            }
        )
    return verified


def audit(root, base, plan, *, routed=False):
    origin = base / "origin"
    project = root / "project"
    proof = read(root / "sessions.json")
    saved = read(root / ("route.json" if routed else "place.json"))
    obs = read(root / "observe.json")
    require(
        proof["approval"] == plan["approval"]
        and len(set(proof["sessions"])) == len(proof["sessions"]) == 2
        and all(type(s) is str and len(s) == 64 for s in proof["sessions"]),
        "缺少独立重开依据。",
    )
    require(
        saved["identity"] == obs["identity"]
        and saved["parts"] == len(plan["layout"]["boxes"]),
        "写入和回读不一致。",
    )
    require(
        pad_check.document(project, ".eprj3").name
        == pad_check.document(base / "core/project", ".eprj3").name,
        "入口变化。",
    )
    for ext in (".esch2", ".ecfg", ".epan2"):
        require(
            pad_check.document(project, ext).read_bytes()
            == pad_check.document(origin / "project", ext).read_bytes(),
            "布局期间原理图或配套文档变化。",
        )
    design = read(origin / "design.json")
    source = read(origin / "observe.json")
    devices, fp = pad_check.reference(origin / "project", design, source)
    pads = pad_check.inspect(
        design, source, devices, fp, project, obs, placed_board=True, routed=routed
    )
    require(
        not pads["errors"]
        and pads["state"] == "review"
        and pads["pads"] == saved["initialPads"],
        f"回读焊盘或连接异常：{pads['errors'][:2]}",
    )
    _, board = pad_check.embedded(project, ".epcb2", obs["identity"]["pcb"])
    _, before = pad_check.embedded(
        base / "core/project", ".epcb2", obs["identity"]["pcb"]
    )
    allowed = {"POLY", "PAD"} | ({"LINE", "POUR", "POURED"} if routed else set())
    require(not set(board).difference(before, allowed), "布局包含非预期图元。")
    positions = geometry(plan["layout"], obs, board, pads["pads"])
    return {
        "state": "review",
        "schema": SCHEMA,
        "source": plan["source"],
        "review_id": plan["review_id"],
        "choices": plan["plan"]["choices"],
        "positions": positions,
        "holes": plan["layout"]["holes"],
        "order": plan["review"]["mechanical"]["order"],
        "missing": plan["review"]["missing"],
        "parts": pads["parts"],
        "nets": pads["nets"],
        "pads": pads["pads"],
        "ratlines": pads["ratlines"],
        "layout_done": True,
        "routed": False,
        "production_ready": False,
    }
