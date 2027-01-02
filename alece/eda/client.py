"""Control only sessions opened on a fresh, local project by this process."""

import json
import os
import re
import shutil
import subprocess
import time
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

from .. import local_tools, project_use
from . import live, memory

# lceda-pro invoke --help specifies a maximum of 86,400,000 ms. A timeout
# abandons the result without interrupting a writer. Let native jobs finish
# or be cancelled through the live guard, without a shorter per-script cutoff.
CLI_INVOKE_MAX_MS = 86_400_000


COMPOSE_STEPS = {
    "library": "核对系统库器件",
    "geometry": "核对符号和焊盘",
    "sheet": "打开原理图页",
    "symbol": "放置原理图器件",
    "identify": "核对位号和物料",
    "wire": "绘制原理图接线",
    "wire_id": "核对原理图导线归属",
    "label_read": "查找原理图标注",
    "label_style": "核对原理图标注内容和可见性",
    "label_place": "设置原理图标注位置",
    "label_missing": "核对原理图标注数量",
    "save_sheet": "保存原理图",
    "source_nets": "核对导入前的原理图网表",
    "existing": "复核原板器件身份、焊盘与接线",
    "import": "导入 PCB",
    "import_check": "核对导入后的器件及焊盘网络",
    "saved_nets": "核对保存后的 PCB 网表",
    "place": "摆放 PCB 器件",
    "board": "绘制并保存 PCB",
}


def compose_fault(message):
    """Keep only known stages and numeric ordinals, never raw CLI output or paths."""
    found = re.search(r"ALECE_COMPOSE\[([a-z_]+),([0-9]+)\]", message)
    if not found or found[1] not in COMPOSE_STEPS:
        return {}
    try:
        index = int(found[2])
    except ValueError:
        return {}
    return {"compose_step": found[1], "part_index": index}


CORNER_STEPS = {
    "open": "打开 PCB",
    "read": "读取布线",
    "lines": "核对走线",
    "vias": "核对过孔",
    "borders": "核对覆铜边界",
    "scope": "核对修订范围",
    "modify": "调整走线端点",
    "get": "重新读取走线",
    "check": "核对调整后的端点",
    "pour": "重建地铜",
    "save": "保存走线",
    "readback": "回读保存结果",
}


def corner_fault(message):
    """Keep only bounded, non-identifying diagnostics for a rejected edit."""
    found = re.findall(
        r"ALECE_CORNERS\[([a-z]{1,10}),"
        r"(host|timeout|count|geometry|identity|properties|start[XY]|end[XY]|result),"
        r"([0-9]{1,3})\]",
        message,
    )
    if len(set(found)) != 1 or found[0][0] not in CORNER_STEPS:
        return {}
    step, kind, number = found[0]
    return {"corner_step": step, "corner_kind": kind, "edit_index": int(number)}


EXPORT_STEPS = {
    "identity": "核对工程身份",
    "open": "打开导出副本",
    "ready": "确认导出画布",
    "step": "导出三维模型",
    "bom": "读取物料表",
    "pnp": "读取贴装坐标",
    "gerber": "读取制板文件",
    "bom_save": "保存物料表",
    "pnp_save": "保存贴装坐标",
    "gerber_save": "保存制板文件",
}


def export_fault(message):
    found = re.findall(
        r"ALECE_EXPORT\[([a-z_]{1,12}),(check|host|timeout),"
        r"(none|(?:bom|pnp|gerber)_(?:rejected|empty))\]",
        message,
    )
    if len(set(found)) != 1 or found[0][0] not in EXPORT_STEPS:
        return {}
    step, kind, first = found[0]
    return {"export_step": step, "export_kind": kind, "first_failure": first}


class RejectedObservation(RuntimeError):
    """The host rejected a known read operation without an ambiguous timeout."""


OBSERVE_STEPS = {
    "project": "核对重开工程及图页身份",
    "page": "打开原理图",
    "schematic": "读取原理图网表",
    "erc": "读取 ERC",
    "markers": "逐页核对空脚",
    "board": "打开 PCB",
    "netlist": "读取 PCB 网表",
    "layers": "核对叠层",
    "parts": "读取器件和焊盘",
    "copper": "读取走线和覆铜",
    "drc": "读取 DRC",
    "ratlines": "核对飞线和板框",
}


def observe_fault(message):
    found = re.findall(r"ALECE_OBSERVE\[([a-z]{1,12}),(host|check)\]", message)
    if len(found) == 1 and found[0][0] in OBSERVE_STEPS:
        return {"observe_step": found[0][0], "observe_kind": found[0][1]}
    return {}


def interrupted_drawing(path):
    """Report only a local diagnostic. A failed invoke never proves a saved board."""
    file = path / "core/events.jsonl"
    try:
        if file.resolve() != file or file.stat().st_size > 120_000:
            return None
        events = [json.loads(s) for s in file.read_text("utf8").splitlines()]
        if not all(type(e) is dict for e in events):
            return None
        if (
            events
            and events[-1].get("event") == "closed"
            and events[-1].get("stage") == "write"
            and (file.parent / "native-display").is_dir()
            and not (file.parent / "observe.json").exists()
        ):
            return "绘图会话已关闭。原生文件复核或独立重开尚未完成，已保留原稿与检查记录。请勿重复提交。"
        if (
            events
            and events[-1].get("operation") == "open"
            and events[-1].get("uncertain")
        ):
            return "打开嘉立创 EDA 工程时超时或未取得有效回执，无法确认会话状态。已保留现场，未重放操作。"
        for previous, error in reversed(list(pairwise(events))):
            if (
                previous.get("event") == "invoke"
                and previous.get("operation") == "observe"
                and error.get("event") == "cli_error"
                and error.get("operation") == "invoke"
                and not (file.parent / "observe.json").exists()
                and any(
                    e.get("event") == "closed" and e.get("stage") == "write"
                    for e in events
                )
            ):
                stage = OBSERVE_STEPS.get(error.get("observe_step"), "读取工程")
                return f"绘图会话已关闭，独立重开时未能完成{stage}。保留原生工程和失败记录，未通过交付核验，未重复绘图。"
        for previous, error in pairwise(events):
            if (
                previous.get("event") == "invoke"
                and previous.get("operation")
                in ("graph_route", "align_corners", "refine_ground")
                and error.get("event") == "cli_error"
                and error.get("operation") == "invoke"
            ):
                action = {
                    "graph_route": "自动布线",
                    "align_corners": "对齐走线端点",
                    "refine_ground": "调整地铜",
                }[previous["operation"]]
                if previous["operation"] == "align_corners":
                    action = CORNER_STEPS.get(error.get("corner_step"), action)
                return f"嘉立创 EDA 在{action}时未返回完整结果。已保留现场，未重复写入。请勿重复提交。"
            if (
                previous.get("event") != "invoke"
                or previous.get("operation") != "compose"
                or error.get("event") != "cli_error"
                or error.get("operation") != "invoke"
            ):
                continue
            stage = COMPOSE_STEPS.get(error.get("compose_step"), "绘制原理图或导入 PCB")
            number = error.get("part_index")
            part = (
                f"（清单第 {number} 项）" if type(number) is int and number > 0 else ""
            )
            from . import sheet_progress

            note = sheet_progress.interruption(file.parent)
            state = (
                "等待超时，编辑器仍可能在写入"
                if error.get("uncertain")
                and error.get("category") in ("TimeoutExpired", "request_timeout")
                else "未返回完整结果，编辑器仍可能在写入"
                if error.get("uncertain")
                else "中断"
            )
            return (
                f"嘉立创 EDA 在{stage}时{state}{part}。{note}"
                "未确认完整保存，已保留现场，未重复写入。请勿重复提交。"
            )
    except (OSError, RuntimeError, TypeError, ValueError):
        return None
    return None


def transport(script):
    """Keep JS strings intact across CLI pipe reads, including split UTF-8 sequences."""
    return (
        "const result = await (async () => {\n" + script + "\n})();\n"
        r"""const payload = JSON.stringify(result).replace(/[\u007f-\uffff]/g,
    c => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'));
return {encoding: 'ascii-json-v1', length: payload.length, payload};
"""
    )


def decode_result(envelope):
    """Decode only the host's lossless reply. Never infer text from other evidence."""
    if (
        type(envelope) is not dict
        or set(envelope) != {"encoding", "length", "payload"}
        or envelope["encoding"] != "ascii-json-v1"
        or type(envelope["length"]) is not int
        or type(envelope["payload"]) is not str
        or not envelope["payload"].isascii()
        or len(envelope["payload"]) != envelope["length"]
    ):
        raise ValueError("EDA 回读的长度或字符编码不符")
    value = json.loads(envelope["payload"])
    # Check after unescaping, including object keys and surrogate pairs.
    decoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
    decoded.encode("utf-8")
    if "\ufffd" in decoded:
        raise ValueError("EDA 回读含有无法识别的字符")
    return value


def write(path: Path, obj):
    with path.open("x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def event(root, kind, **data):
    # Inventory has no project effects. Keep its complete failure history
    # separate from the exact open/invoke/close sequence used as evidence.
    inventory = (
        data.get("operation") == "session list"
        and kind in ("cli_error", "inventory_restored")
        and data.get("uncertain") is False
    )
    log = "inventory.jsonl" if inventory else "events.jsonl"
    with (root / log).open("a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {"time": datetime.now(UTC).isoformat(), "event": kind, **data},
                ensure_ascii=False,
            )
            + "\n"
        )


def invocation_seconds(step, data):
    """Budget once. CLI timeout abandons the result but does not stop the editor."""
    if step == "lookup" and data.get("queries"):
        # Each part can require separate system-library, symbol-unit and
        # footprint requests. The export reader also opens a saved sheet.
        # Allocate time once, before invoking. A timeout never permits replay.
        per_part = 15 if data.get("measure") is True else 10
        return min(900, 120 + per_part * len(set(data["queries"])))
    if step == "compose" and data.get("design", {}).get("system"):
        design = data["design"]
        # Placement can block even for a repeated part. Reserve one bounded
        # wait for all occurrences, cold device loads and the final import.
        parts = design["parts"]
        unique = len({p["code"] for p in parts if isinstance(p, dict) and "code" in p})
        return min(
            1800, 600 + 30 * len(design["pages"]) + 15 * len(parts) + 20 * unique
        )
    if step == "observe" and data.get("module_map"):
        return 180 + 15 * min(16, data.get("studyPages", 1))
    if step == "assembly" and data.get("gerber") is True:
        return 240
    return {"graph_route": 360, "compose": 300, "study_route": 300}.get(step, 120)


def session_identity(rows, sid, index, *, headless=True):
    """A missing, reused or ambiguous id never proves ownership or closure."""
    matches = [s for s in rows if s.get("sessionId") == sid]
    if len(matches) != 1 or not sid:
        return None
    row = matches[0]
    if (
        row.get("headless") is headless
        and row.get("origin") == "cli"
        and isinstance(row.get("path"), str)
        and Path(row["path"]).is_absolute()
        and Path(row["path"]).resolve() == index
    ):
        return row
    return None


def lookup_closed(root, sid):
    """Check the single lookup and the exact close evidence before using its data."""
    rows = [
        json.loads(line)
        for line in (root / "events.jsonl").read_text("utf8").splitlines()
    ]
    project = project_use.catalog_index(root).name
    if (
        not sid
        or len(rows) < 3
        or rows[0].get("event") != "open"
        or rows[0].get("project") != project
        or rows[0].get("stage") != "lookup"
        or rows[1].get("event") != "invoke"
        or rows[1].get("operation") != "lookup"
        or rows[-1].get("event") != "closed"
        or rows[-1].get("stage") != "lookup"
        or any(row.get("session") != sid for row in rows)
    ):
        raise RuntimeError("查库记录缺少唯一会话的打开、查询或关闭证据。")
    if len(rows) == 3 and "confirmation" not in rows[-1]:
        return
    error, *checks = rows[2:-1] or [{}]
    if not (
        error.get("event") == "cli_error"
        and error.get("operation") == "session close"
        and error.get("category") == "TimeoutExpired"
        and error.get("uncertain") is False
        and rows[-1].get("confirmation") == "session list"
        and 2 <= len(checks) <= 5
        and all(
            r.get("event") == "close_observation"
            and r.get("project") == project
            and r.get("origin") == "cli"
            and r.get("headless") is True
            and r.get("sample") == n
            and r.get("closed") is (n > len(checks) - 2)
            for n, r in enumerate(checks, 1)
        )
        and datetime.fromisoformat(checks[-1]["time"])
        > datetime.fromisoformat(checks[-2]["time"])
    ):
        raise RuntimeError("查库关闭超时后未连续确认同一独立会话已关闭。")


def executable():
    tools = local_tools.paths.get()
    exe = (
        tools["eda"]
        if tools is not None
        else shutil.which("lceda-pro.exe") or shutil.which("lceda-pro")
    )
    if not exe:
        raise RuntimeError("未找到嘉立创 EDA 专业版 CLI，请检查 PATH。")
    return exe


class LCEDA:
    def __init__(self, root, index):
        self.root, self.index = root, index
        self.exe = executable()
        self.sid = None
        self.uncertain = False
        self.live = None

    def call(self, *args, timeout=30, encoded=False):
        operation = " ".join(args[:2]) if args[0] == "session" else args[0]
        try:
            res = subprocess.run(
                [self.exe, *args],
                capture_output=True,
                check=False,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
                cwd=self.root,
                env={
                    k: v
                    for k, v in os.environ.items()
                    if not k.upper().endswith("_API_KEY")
                },
            )
            msg = json.loads(res.stdout.decode("utf-8-sig"))
        except KeyboardInterrupt:
            if args[0] in ("open", "invoke"):
                self.uncertain = True
            raise
        except (subprocess.TimeoutExpired, UnicodeError, json.JSONDecodeError) as exc:
            if args[0] in ("open", "invoke"):
                self.uncertain = True
            event(
                self.root,
                "cli_error",
                operation=operation,
                category=type(exc).__name__,
                uncertain=self.uncertain,
                **({"session": self.sid} if operation == "session close" else {}),
            )
            raise RuntimeError(f"{args[0]} 状态未知，停止；不自动重试。") from exc
        if not isinstance(msg, dict) or res.returncode or msg.get("ok") is not True:
            detail_text = str(msg)
            err = None
            if args[0] in ("invoke", "open") and (
                not isinstance(msg, dict)
                or type(msg.get("ok")) is not bool
                or msg.get("ok") is True
                or any(
                    t in detail_text.lower()
                    for t in (
                        "timeout",
                        "timed out",
                        "超时",
                        "native router status uncertain",
                    )
                )
            ):
                self.uncertain = True
            detail = {}
            if operation == "invoke":
                if Path(args[-1]).name == "assembly.js":
                    detail = export_fault(detail_text)
                    err = (
                        EXPORT_STEPS.get(detail.get("export_step"), "导出工程资料")
                        + "失败"
                    )
                elif Path(args[-1]).name == "align_corners.js":
                    detail = corner_fault(detail_text)
                    err = (
                        CORNER_STEPS.get(detail.get("corner_step"), "对齐走线端点")
                        + "失败"
                    )
                else:
                    detail = compose_fault(detail_text) or observe_fault(detail_text)
            event(
                self.root,
                "cli_error",
                operation=operation,
                category="request_timeout"
                if self.uncertain and "REQUEST_TIMEOUT" in detail_text
                else "rejected",
                exit_code=res.returncode,
                uncertain=self.uncertain,
                **detail,
            )
            if (
                detail.get("observe_kind") == "host"
                and not self.uncertain
                and res.returncode == 1
                and Path(args[-1]).name == "observe.js"
            ):
                raise RejectedObservation("嘉立创 EDA 未完成独立回读。")
            if err and not self.uncertain:
                raise RuntimeError(err)
            # The CLI may echo code, paths, session arguments and user data.
            # Classify the complete receipt locally, never relay its raw body.
            if self.uncertain:
                raise RuntimeError(f"{args[0]} 状态未知，停止；不自动重试。")
            reason = next(
                (
                    note
                    for token, note in (
                        ("Sheet annotations differ", "图纸分区或标题与预览不符"),
                        ("Unconfirmed device identity", "未能核实器件身份"),
                        ("Library", "器件库身份或参数有变化"),
                        ("Copper stack", "叠层与计划不符"),
                        ("Live control ended", "实时绘图已停止"),
                    )
                    if token in detail_text
                ),
                "嘉立创 EDA 未确认操作成功",
            )
            raise RuntimeError(f"{args[0]} 失败，{reason}。")
        value = msg.get("value")
        if not encoded:
            return value
        try:
            return decode_result(value)
        except (ValueError, RecursionError) as exc:
            self.uncertain = True
            event(self.root, "cli_error", operation=operation, category="encoding")
            raise RuntimeError("EDA 回读不完整或字符受损，已停止核对。") from exc

    def sessions(self):
        """Absorb short CLI startup failures only for the read-only session list."""
        if self.uncertain:
            raise RuntimeError("上一次写入状态未知，不能继续操作。")
        # A busy Windows host can take longer than 30 s to start even this
        # read-only command. Give one invocation time to finish instead of
        # repeatedly interrupting the same cold start. Close and invoke are
        # never replayed, and a missing session never establishes ownership.
        deadline = time.monotonic() + 225
        for attempt, delay in enumerate((0, 1, 4, 12, 20)):
            remaining = deadline - time.monotonic() - delay
            if remaining <= 0:
                break
            if delay:
                time.sleep(delay)
            try:
                rows = self.call("session", "list", timeout=min(90, remaining))
            except OSError as exc:
                # Windows may refuse to start the CLI under temporary memory
                # pressure. Missing files or permissions will not heal here.
                if getattr(exc, "winerror", None) not in (8, 14, 1450, 1455):
                    raise
                event(
                    self.root,
                    "cli_error",
                    operation="session list",
                    category="resource",
                    uncertain=False,
                    exit_code=exc.winerror,
                )
                continue
            except RuntimeError:
                if self.uncertain:
                    raise
                continue
            if not isinstance(rows, list) or not all(
                isinstance(row, dict)
                and type(row.get("sessionId")) is str
                and row["sessionId"]
                for row in rows
            ):
                event(
                    self.root,
                    "cli_error",
                    operation="session list",
                    category="shape",
                    uncertain=False,
                )
                continue
            if attempt:
                event(
                    self.root,
                    "inventory_restored",
                    operation="session list",
                    attempts=attempt + 1,
                    uncertain=False,
                )
            return rows
        raise RuntimeError("暂时无法核对嘉立创 EDA 的会话列表，已停止后续操作。")

    def owned(self):
        row = session_identity(
            self.sessions(), self.sid, self.index, headless=self.live is None
        )
        return row is not None and row.get("status") != "closed"

    def confirm_lookup_close(self):
        """Only inspect a read-only lookup. Never reissue close, open or invoke."""
        previous = False
        for sample, delay in enumerate((0, 2, 4, 8, 12), 1):
            if delay:
                time.sleep(delay)
            row = session_identity(self.sessions(), self.sid, self.index)
            if row is None:
                break
            closed = row.get("status") == "closed"
            event(
                self.root,
                "close_observation",
                sample=sample,
                session=row["sessionId"],
                origin=row["origin"],
                headless=row["headless"],
                project=self.index.name,
                closed=closed,
            )
            if previous:
                if closed:
                    return
                break
            previous = closed
        raise RuntimeError("未确认本次查库会话已关闭，保留记录，不重复操作。")

    def _close(self, stage, *, destroy=True):
        sid = self.sid
        evidence = {}
        try:
            result = self.call(
                "session",
                "close",
                "--session",
                sid,
                *(("--destroy",) if destroy else ()),
                timeout=90,
            )
        except RuntimeError as exc:
            if (
                stage != "lookup"
                or self.uncertain
                or not isinstance(exc.__cause__, subprocess.TimeoutExpired)
            ):
                raise
            self.confirm_lookup_close()
            evidence["confirmation"] = "session list"
        else:
            if (
                not isinstance(result, dict)
                or result.get("status") != "closed"
                or result.get("sessionId") != sid
            ):
                raise RuntimeError("无法确认会话关闭。")
        event(self.root, "closed", stage=stage, session=sid, **evidence)
        self.sid = None
        self.live = None

    @contextmanager
    def session(self, stage, *, close_progress=None):
        if self.sid or self.uncertain:
            raise RuntimeError("不得复用会话或重放未确认的操作。")
        self.live = live.active.get() if stage in live.WRITE_STAGES else None
        if self.live and self.live.phase == "stopping":
            raise live.Handoff()
        before = {s["sessionId"] for s in self.sessions()}
        info = self.call(
            "open",
            "--path",
            self.index.as_posix(),
            "--headless",
            "false" if self.live else "true",
            timeout=90,
        )
        sid = info.get("sessionId") if isinstance(info, dict) else None
        if (
            not isinstance(sid, str)
            or not sid
            or sid in before
            or info.get("headless") is not (self.live is None)
            or not isinstance(info.get("path"), str)
            or not info["path"]
            or Path(info["path"]).resolve() != self.index
        ):
            self.uncertain = True
            raise RuntimeError("不是本次新开的独立会话，拒绝继续。")
        self.sid = sid
        event(self.root, "open", stage=stage, session=sid, project=self.index.name)
        release = False
        try:
            if not self.owned():
                raise RuntimeError("会话归属不符。")
            if self.live:
                self.live.opened = True
            yield sid
            if self.live:
                self.live.detach()
                release = True
        finally:
            if self.uncertain:
                event(self.root, "unknown", session=sid, action="manual_review")
            else:
                try:
                    if close_progress is not None:
                        memory.before_close(self.root, close_progress)
                finally:
                    if not self.owned():
                        raise RuntimeError("未确认归属，不关闭该会话。")
                    self._close(stage, destroy=not self.live or release)

    def invoke(self, step, data):
        if (
            not self.sid
            or self.uncertain
            or step
            not in (
                "frame",
                "active",
                "transfer",
                "place",
                "route",
                "draw",
                "blank_stack",
                "prepare_layers",
                "compose",
                "study_route",
                "graph_route",
                "align_corners",
                "refine_ground",
                "lettering",
                "observe",
                "rewire",
                "catalog",
                "assembly",
                "lookup",
            )
        ):
            raise RuntimeError("操作未授权。")
        # Only packaged source is executable. User requests never become code or file names.
        source = Path(__file__).parent
        js = (
            "const input = "
            + json.dumps(data, ensure_ascii=True, allow_nan=False)
            + ";\n"
        )
        if step == "observe":
            js += "const aleceReadingProject = true;\n"

        def script(name):
            return (source / f"{name}.js").read_text(encoding="utf-8-sig") + "\n"

        if step in {"draw", "graph_route"}:
            js += script("routing")
        if self.live:
            if step not in {
                "frame",
                "compose",
                "draw",
                "active",
                "graph_route",
                "study_route",
                "transfer",
                "place",
                "route",
            }:
                raise RuntimeError("未授权的实时绘图步骤。")
            js += (
                script("live")
                + "return withDrawing(eda, __CLI__.args, async (eda, guardDrawing) => {\n"
            )
            js += script("common") + "await guardDrawing.start(identity);\n"
            js += script(step) + "});\n"
        else:
            js += script("common") + script(step)
        file = self.root / (step + ".js")
        with file.open("x", encoding="utf-8") as f:
            f.write(transport(js))
        event(self.root, "invoke", operation=step, session=self.sid)
        # Dedicated system boards retain their own measured import budget and
        # timed routing passes. Generic boards wait for the native terminal state.
        system = (step == "compose" and data.get("design", {}).get("system")) or (
            step == "graph_route" and data.get("noPadDrills")
        )
        timeout = (
            CLI_INVOKE_MAX_MS // 1000
            if self.live
            or (
                not system and step in {"compose", "graph_route", "study_route", "draw"}
            )
            else invocation_seconds(step, data)
        )
        channel = self.live.channel(step, data) if self.live else nullcontext()
        with channel as options:
            try:
                value = self.call(
                    "invoke",
                    "--session",
                    self.sid,
                    "--timeout",
                    str(timeout * 1000),
                    *(("--args", json.dumps(options)) if options else ()),
                    "--code-file",
                    file.as_posix(),
                    timeout=timeout + 20,
                    encoded=True,
                )
            except RuntimeError:
                if self.live and self.live.phase == "stopping" and not self.uncertain:
                    raise live.Handoff() from None
                raise
        if not isinstance(value, dict) or not value.get("identity"):
            self.uncertain = True
            raise RuntimeError(f"{step} 没有工程回读结果。")
        if step == "compose" and self.live and self.live.accepted:
            value["accepted_positions_mil"] = dict(self.live.accepted)
        if step in ("observe", "graph_route", "compose", "assembly"):
            value.update(project_use.test_project_status(path=self.root))
        write(self.root / f"{step}.json", value)
        if step == "graph_route" and value.get("state") not in {
            "completed",
            "failed",
            "cancelled",
            "canceled",
            "unavailable",
        }:
            self.uncertain = True
            raise RuntimeError("尚未确认原生布线是否结束，保留会话，不重放写入。")
        return value
