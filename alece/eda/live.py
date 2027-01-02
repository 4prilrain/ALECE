"""Cooperative control of a single newly opened LCEDA drawing window.

A running editor requests permission at each write boundary. The short-lived
mailbox is local to a single invocation and contains no model or HTTP credentials.
Only readback from the editor can advance a handoff to the review state.
"""

import json
import math
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from ..layout_rules import same_rotation

active = ContextVar("active_live_drawing", default=None)
WRITE_STAGES = {"write", "import", "placement", "routing"}
WORKBENCH_TIMEOUT_SECONDS = 180
GROUPS = {
    "wires": ("导线或网络", "核对引脚、网络名与 ERC，再同步 PCB。"),
    "pins": ("焊盘网络", "核对原理图与 PCB 网络、未接脚和短路。"),
    "outline": ("板框", "重查器件、安装孔到板边的距离和外壳尺寸。"),
    "holes": ("焊盘或安装孔", "复查孔径、间距和接地。"),
    "arcs": ("圆弧", "检查圆弧所在网络、层和间距。"),
    "fills": ("填充", "检查铜区、间距和焊盘避让。"),
    "circles": ("圆形", "核对图形和符号边界。"),
    "polygons": ("多边形", "核对图形和符号边界。"),
    "tracks": ("走线", "重查间距、线宽、飞线和 DRC。"),
    "vias": ("过孔", "复查孔径、层间连接和回流路径。"),
    "pours": ("覆铜", "检查铜区连接、孤岛和回流路径。"),
    "stack": ("叠层", "核对层序、参考平面、铜厚和阻抗。"),
    "regions": ("禁布区", "核对限高和布线避让。"),
    "text": ("标注或丝印", "检查标注可读性和焊盘避让。"),
    "shapes": ("图形", "复核图形位置和边界。"),
    "flags": ("网络标识", "检查电源和地的连接。"),
}
PCB_GROUPS = {
    "outline",
    "holes",
    "tracks",
    "arcs",
    "fills",
    "vias",
    "pours",
    "text",
    "regions",
    "stack",
    "pins",
}
SHEET_GROUPS = {"wires", "flags", "shapes", "circles", "polygons", "text", "pins"}
NOTES = {
    "new": "新增器件，请核对封装、引脚和物料清单。",
    "removed": "器件已删除，请检查悬空网络和物料清单。",
    "part": "器件属性已变，请复核型号、封装、位号及网络。",
    "position": "摆位已变，继续前请核对重叠、间隙、方向和板边距离。",
    "sheet": "原理图位置已变，请检查相邻导线是否仍接到正确管脚。",
    "document": "原理图页、工程身份或文档结构变化，请重新预览。",
}


class Handoff(Exception):
    """The window has been left to the user. No subsequent writes are authorized."""


def _valid_at(at):
    return (
        isinstance(at, list)
        and len(at) == 3
        and all(type(v) in (int, float) and math.isfinite(v) for v in at)
    )


def _describe(at, pcb, other=None):
    x, y, r = at
    if pcb:
        scale = Decimal("0.0254")

        def coordinate(v, index):
            # The native writer uses thousandths of a mil. Hide only a binary
            # representation artefact of that grid, never a measured difference.
            nearest = round(v, 3)
            if abs(v - nearest) <= math.ulp(v) and (
                other is None or v == other[index] or nearest != round(other[index], 3)
            ):
                v = nearest
            return format((Decimal(str(v)) * scale).normalize(), "f")

        x, y = coordinate(x, 0), coordinate(y, 1)
    return f"({x}, {y}{' mm' if pcb else ''}) {r}°"


def _follows_part(a, b, start, end):
    """A rigidly attached label may translate or rotate with its component."""
    if {k: v for k, v in a.items() if k != "at"} != {
        k: v for k, v in b.items() if k != "at"
    }:
        return False
    if not all(_valid_at(row) for row in (a.get("at"), b.get("at"), start, end)):
        return False
    x, y, r = a["at"]
    u, v, t = b["at"]
    angle = math.radians(end[2] - start[2])
    dx, dy = x - start[0], y - start[1]
    return (
        abs(u - end[0] - dx * math.cos(angle) + dy * math.sin(angle)) < 0.12
        and abs(v - end[1] - dy * math.cos(angle) - dx * math.sin(angle)) < 0.12
        and same_rotation(r + end[2] - start[2], t)
    )


def _detail(key, x, y):
    if not isinstance(x, list) or not isinstance(y, list):
        return "已修改"
    text = f"{len(x)} → {len(y)}" if len(x) != len(y) else "已修改"
    if key in ("wires", "tracks", "vias", "arcs", "pours", "text", "flags"):

        def names(items):
            values = []
            for row in items:
                if not isinstance(row, str):
                    continue
                try:
                    obj = json.loads(row)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    name = obj.get("net") or obj.get("text") or obj.get("content")
                    if isinstance(name, str) and name.strip():
                        values.append(name)
            return set(values)

        old, new = names(x), names(y)
        if old != new:
            text += (
                " · "
                + "、".join(sorted(old - new) or ["—"])
                + " → "
                + "、".join(sorted(new - old) or ["—"])
            )
    return text


def _complete(documents):
    """A missing group on both sides must never look like an unchanged canvas."""
    if not isinstance(documents, dict):
        return False
    boards = 0
    for document in documents.values():
        if not isinstance(document, dict) or not isinstance(document.get("title"), str):
            return False
        pcb = document["title"] == "PCB"
        boards += int(pcb)
        if not pcb and not document["title"].startswith("原理图 "):
            return False
        groups = PCB_GROUPS if pcb else SHEET_GROUPS
        if not all(isinstance(document.get(group), list) for group in groups):
            return False
        if pcb and (
            len(document["stack"]) != 2
            or not all(isinstance(group, list) and group for group in document["stack"])
        ):
            return False
        parts, attrs = document.get("parts"), document.get("attributes")
        if not isinstance(parts, dict) or not isinstance(attrs, dict):
            return False
        if any(
            not isinstance(part, dict)
            or not isinstance(part.get("ref"), str)
            or not _valid_at(part.get("at"))
            for part in parts.values()
        ):
            return False
        if any(
            not isinstance(attr, dict)
            or not isinstance(attr.get("parent"), str)
            or attr["parent"] not in parts
            or not isinstance(attr.get("name"), str)
            for attr in attrs.values()
        ):
            return False
    return boards == 1 and len(documents) > 1


def compare(before, after, eligible):
    """Compare primitives by native ID, so a renamed part is not a deletion."""
    changes, notes, moves = [], [], {}
    safe = True

    def add(text, hint, allowed=False):
        nonlocal safe
        safe &= allowed
        changes.append(text)
        if hint not in notes:
            notes.append(hint)

    if not _complete(before) or not _complete(after):
        return {
            "count": 1,
            "changes": ["原理图或 PCB 回读不完整，无法确认全部改动。"],
            "advice": [NOTES["document"]],
            "resumable": False,
        }, {}
    if set(before) != set(after):
        add("文档已增加或移除", NOTES["document"])
    for doc_id in sorted(set(before) & set(after)):
        a, b = before[doc_id], after[doc_id]
        title = a["title"]
        pcb = title == "PCB"
        if title != b["title"] or set(a) != set(b):
            add("文档身份或读回信息不完整", NOTES["document"])
        left, right = a["parts"], b["parts"]
        for key in sorted(set(left) | set(right)):
            old, new = left.get(key), right.get(key)
            ref = (old or new)["ref"]
            tag = f"{title} · {ref}"
            if not old:
                add(f"{tag} 新增", NOTES["new"])
            elif not new:
                add(f"{tag} 删除", NOTES["removed"])
            else:
                differences = sorted(
                    k
                    for k in set(old) | set(new)
                    if k != "at" and (k not in old or k not in new or old[k] != new[k])
                )
                if differences:
                    fields = {
                        "ref": "位号",
                        "code": "料号",
                        "value": "参数",
                        "layer": "板面",
                        "footprint": "封装",
                        "locked": "锁定",
                        "mirror": "镜像",
                        "device": "器件",
                    }
                    for field in differences:
                        add(
                            f"{tag} {fields.get(field, '属性')} {old.get(field, '')!s} → {new.get(field, '')!s}",
                            NOTES["part"],
                        )
                if old["at"] != new["at"]:
                    start, end = old["at"], new["at"]
                    if not _valid_at(start) or not _valid_at(end):
                        add(f"{tag} 坐标无法核实", NOTES["position"])
                        continue
                    if start[:2] == end[:2] and same_rotation(start[2], end[2]):
                        continue
                    can_move = (
                        pcb and ref in eligible and ref not in moves and not differences
                    )
                    if can_move:
                        moves[ref] = end
                    add(
                        f"{tag} {_describe(start, pcb, end)} → {_describe(end, pcb, start)}",
                        NOTES["position" if pcb else "sheet"],
                        can_move,
                    )
        attrs, updates = a.get("attributes", {}), b.get("attributes", {})
        for key in sorted(set(attrs) | set(updates)):
            old_attr, new_attr = attrs.get(key), updates.get(key)
            if old_attr == new_attr:
                continue
            if (
                old_attr
                and new_attr
                and _valid_at(old_attr.get("at"))
                and _valid_at(new_attr.get("at"))
            ):
                a0, a1 = old_attr["at"], new_attr["at"]
                if (
                    a0[:2] == a1[:2]
                    and same_rotation(a0[2], a1[2])
                    and {**old_attr, "at": a1} == new_attr
                ):
                    continue
            row = old_attr or new_attr
            parent = row.get("parent")
            ref = (left.get(parent) or right.get(parent) or {}).get("ref", "")
            if (
                pcb
                and ref in moves
                and old_attr
                and new_attr
                and _follows_part(
                    old_attr, new_attr, left[parent]["at"], right[parent]["at"]
                )
            ):
                continue
            value = str((old_attr or {}).get("value", ""))
            updated = str((new_attr or {}).get("value", ""))
            detail = (
                f"{value} → {updated}" if value != updated else "位置或显示属性已修改"
            )
            name = {"Designator": "位号文字", "Name": "名称", "Value": "参数"}.get(
                row.get("name"), "属性"
            )
            add(
                f"{title} · {ref} {name} {detail}",
                GROUPS["text"][1] if value == updated else NOTES["part"],
            )
        for key in sorted((set(a) | set(b)) - {"parts", "title", "attributes"}):
            x, y = a.get(key), b.get(key)
            if x == y:
                continue
            label, hint = GROUPS.get(key, ("其他图元", NOTES["document"]))
            if key == "pins" and not pcb:
                label, hint = "引脚或未接标识", "检查未接引脚的用途并复查 ERC。"
            change = _detail(key, x, y)
            add(f"{title} · {label} {change}", hint)
    return {
        "count": len(changes),
        "changes": changes,
        "advice": notes,
        "resumable": safe,
    }, moves


class LiveDrawing:
    """One job, one writer. Browser actions cannot provide or approve geometry."""

    def __init__(self, job):
        self.job = job
        self.lock = threading.RLock()
        self.asking = threading.Lock()
        self.phase = "starting"
        self.revision = 0
        self.label = "准备打开 LCEDA 绘图窗口"
        self.reason = ""
        self.report = self.checked = None
        self.accepted = {}
        self.baseline = {}
        self.bounds = None
        self.last_visit = time.monotonic()
        self.opened = False
        self.disconnected = False

    def _set(self, phase):
        self.phase = phase
        self.revision += 1

    @contextmanager
    def bind(self):
        token = active.set(self)
        try:
            yield
        finally:
            active.reset(token)

    def status(self, *, touch=False):
        with self.lock:
            if touch:
                self.last_visit = time.monotonic()
            return {
                "phase": self.phase,
                "revision": self.revision,
                "label": self.label,
                "reason": self.reason,
                "review": self.report,
                "accepted": list(self.accepted),
            }

    def command(self, revision, action):
        with self.lock:
            if not isinstance(action, str) or not action:
                raise ValueError("绘图操作无效。")
            if type(revision) is not int or revision != self.revision:
                raise ValueError("绘图状态已变化，请按当前提示操作。")
            if action == "pause" and self.phase in {"starting", "drawing", "ready"}:
                self.reason = "已请求接管，等待当前操作完成。"
                self._set("pausing")
            elif action == "scan" and self.phase in {"paused", "review"}:
                self.checked = self.report = None
                self.reason = ""
                self._set("reading")
            elif (
                action == "resume"
                and self.phase == "review"
                and self.report["resumable"]
            ):
                self._set("resuming")
            elif action == "close" and self.phase == "ready":
                self._set("closing")
            elif action == "stop" and self.phase in {
                "starting",
                "drawing",
                "pausing",
                "paused",
                "reading",
                "review",
                "resuming",
                "ready",
            }:
                self._set("stopping")
            else:
                raise ValueError("当前不能执行这项操作，请等待 LCEDA 确认。")
            return self.status(touch=True)

    def stop(self):
        with self.lock:
            if self.phase not in {"verifying", "finished", "stopped"}:
                self._set("stopping")

    def finish(self, ok):
        with self.lock:
            self.baseline = {}
            self.checked = None
            self._set("finished" if ok else "stopped")

    def detach(self):
        with self.lock:
            if self.phase != "approved":
                raise Handoff()
            self.label = "已结束绘图，正在独立重开工程"
            self.baseline = {}
            self._set("verifying")

    def _exchange(self, req, eligible):
        with self.lock:
            if self.phase in {"stopping", "stopped"}:
                return "stop"
            if time.monotonic() - self.last_visit > WORKBENCH_TIMEOUT_SECONDS:
                self.disconnected = True
                self.reason = "工作台连接超时，已停止后续写入。"
                self.stop()
                return "stop"
            kind = req["event"]
            if kind == "step":
                self.label = str(req["label"])
                if self.phase == "starting":
                    self._set("drawing")
                if req.get("reason") and self.phase == "drawing":
                    self.reason = str(req["reason"])
                    self._set("pausing")
                if self.phase == "pausing":
                    return "pause"
                if self.phase == "drawing":
                    return "go"
            if kind == "idle":
                if self.phase == "pausing":
                    if self.reason.startswith("已请求"):
                        self.reason = "当前写入已经结束，可在 LCEDA 编辑。"
                    self._set("paused")
                if self.phase in {"paused", "review"}:
                    return "wait"
                if self.phase in {"reading", "resuming"}:
                    return "scan"
            if kind == "ready":
                if self.phase == "drawing":
                    self.label = "等待你决定是否独立重开工程"
                    self._set("ready")
                if self.phase == "ready":
                    return "wait"
                if self.phase == "pausing":
                    return "pause"
                if self.phase == "closing":
                    return "scan"
            if kind == "report" and self.phase in {"reading", "resuming", "closing"}:
                before, after = req["before"], req["after"]
                allowed = eligible.intersection(req.get("placed", []))
                review, moves = compare(before, after, allowed)
                if moves and self.bounds:
                    width, height = self.bounds
                    if any(
                        not (0 < x * 0.0254 < width and 0 < y * 0.0254 < height)
                        for x, y, _ in moves.values()
                    ):
                        review["resumable"] = False
                        review["advice"].append("器件中心超出板框，请先调整。")
                if req.get("uncertain"):
                    review["resumable"] = False
                    review["advice"].append(
                        "编辑与绘图操作重叠或文档无法完整回读，请保留窗口并人工复核。"
                    )
                if self.phase == "closing":
                    if not review["count"] and review["resumable"]:
                        self._set("approved")
                        return "go"
                    self.reason = "关闭前检测到改动，已保留窗口。"
                    review["resumable"] = False
                if self.phase == "resuming":
                    if self.checked == (before, after, allowed) and review["resumable"]:
                        self.accepted.update(moves)
                        self.report = self.checked = None
                        self.reason = ""
                        self._set("drawing")
                        return "go"
                    self.reason = "确认前工程再次变化，请重新核对。"
                self.report = review
                self.checked = (before, after, allowed)
                self._set("review")
                return "wait"
            if kind == "complete" and self.phase == "drawing":
                self.baseline = req["documents"]
                return "go"
            if kind == "complete" and self.phase == "pausing":
                return "pause"
            raise ValueError("LCEDA 回读与当前绘图阶段不符。")

    @contextmanager
    def channel(self, step, data):
        """Exchange numbered JSON records. No callback ports or project-side commands."""
        design = data.get("design", {})
        eligible = set()
        if step == "compose" and not (
            design.get("panel")
            or design.get("measure_layout")
            or data.get("fixed_layout")
        ):
            eligible = {p["ref"] for p in design["parts"]}
            self.bounds = design["board_mm"]
        with TemporaryDirectory(
            prefix="alece-live-", ignore_cleanup_errors=True
        ) as folder:
            mailbox = Path(folder)
            request, reply = mailbox / "request.json", mailbox / "reply.json"
            reply.write_text("{}", encoding="utf-8")
            (mailbox / "initial.json").write_text(
                json.dumps(self.baseline, allow_nan=False), encoding="utf-8"
            )
            done = threading.Event()
            faults = []

            def monitor():
                seq = 0
                while not done.wait(0.025):
                    try:
                        if not request.is_file() or request.is_symlink():
                            continue
                        if request.stat().st_size > 16_000_000:
                            raise ValueError("回读数据过大，已暂停。")
                        req = json.loads(request.read_text(encoding="utf-8"))
                        if req.get("seq") != seq + 1:
                            continue
                    except (OSError, UnicodeError, json.JSONDecodeError):
                        continue  # The editor may still be writing the request.
                    except (ValueError, AttributeError) as exc:
                        faults.append(exc)
                        return
                    try:
                        decision = self._exchange(req, eligible)
                        seq += 1
                        path = mailbox / "reply.tmp"
                        with path.open("x", encoding="utf-8") as f:
                            json.dump({"seq": seq, "decision": decision}, f)
                        for i in range(30):
                            try:
                                path.replace(reply)
                                break
                            except PermissionError:
                                if i == 29:
                                    raise
                                time.sleep(0.01)
                    except (
                        ValueError,
                        TypeError,
                        KeyError,
                        OSError,
                        AttributeError,
                    ) as exc:
                        faults.append(exc)
                        return

            thread = threading.Thread(target=monitor, name="alece-live", daemon=True)
            thread.start()
            try:
                last = step != "frame" and (
                    step != "compose" or data.get("layout_only", False)
                )
                yield {"folder": mailbox.as_posix(), "final": last}
                if faults:
                    raise Handoff() from faults[0]
            finally:
                done.set()
                thread.join()
