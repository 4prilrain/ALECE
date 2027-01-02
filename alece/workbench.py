"""ALECE local workbench. Project roots and approval receipts stay on the Python side."""

import hashlib
import json
import os
import re
import secrets
import subprocess
import threading
import time
import webbrowser
from base64 import b64encode
from contextlib import contextmanager, nullcontext
from contextvars import Context, ContextVar, copy_context
from copy import deepcopy
from datetime import datetime
from functools import wraps
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from inspect import signature
from pathlib import Path
from queue import Empty, Full, Queue

from . import (
    active_sheet,
    architecture,
    board_edit,
    board_intent,
    board_layers,
    board_review,
    component_preferences,
    controllers,
    design_agent,
    design_intent,
    external_parts,
    fabrication,
    first_article,
    fragment,
    hardware_design,
    health,
    input_roles,
    intake,
    interaction,
    io_route,
    io_sheet,
    io_trial,
    knowledge,
    layout_rules,
    local_tools,
    measurement,
    mechanical,
    modes,
    modules,
    nominal,
    optional_outputs,
    part_selection,
    parts,
    pcb_changes,
    pcb_import,
    pcb_receiving,
    pcb_review,
    pcb_revision,
    placement,
    primary_sources,
    product,
    providers,
    review_readback,
    signal_bank,
    station,
    station_diff,
    system_design,
    system_firmware,
    system_preflight,
)
from . import board_study as native_design
from .board_stack import IncompleteTemplate
from .eda import live as collaboration
from .eda.client import interrupted_drawing, write
from .eda.memory import ResourceTimeout
from .eda.sheet_progress import counts as sheet_progress
from .intent import check_private_input, clean
from .operating_point import explain
from .settings import ConfigError, Settings, defaults
from .station_intent import local
from .workflow import WriterBusy, fingerprint, read

ASSETS = Path(__file__).with_name("desk")
DESK_SCRIPTS = (
    "board.js",
    "changes.js",
    "projects.js",
    "guide.js",
    "wiring.js",
    "pads.js",
    "receiving.js",
    "explorer.js",
    "settings.js",
    "modes.js",
    "live.js",
    "desk.js",
)
FILES = {
    **{file: (file, "text/javascript; charset=utf-8") for file in DESK_SCRIPTS},
    "": ("index.html", "text/html; charset=utf-8"),
    "desk.css": ("desk.css", "text/css; charset=utf-8"),
    "logo.svg": ("logo.svg", "image/svg+xml"),
    "wordmark.svg": ("wordmark.svg", "image/svg+xml"),
    "wordmark-light.svg": ("wordmark-light.svg", "image/svg+xml"),
    "avatar.webp": ("avatar.webp", "image/webp"),
    "favicon.ico": ("alece.ico", "image/x-icon"),
}
RUN = re.compile(
    r"(?:station|chain|bus|keys|circuit|interface|study|idea|sheet|pads|layout|route|fab|product)-\d{8}-\d{6}-[a-f0-9]{8}"
)


def require_design_source(card=None, path=None):
    if native_design.is_test_project(card, path, check_boards=True):
        raise Notice(native_design.TEST_NOTICE)


def saved_outline(name):
    return name.startswith(("idea-", "sheet-", "pads-")) and RUN.fullmatch(name)


PROVIDER_NOTICES = {
    "length": "模型用完输出额度，方案被截断。本机可在「模型接入」选择「本地模型 · 结构化输出」并关闭思考；也可拆分需求。",
    "schema": "已收到模型回复，但字段或条数未通过校验。你的原话没有改动。",
    "empty": "模型服务没有返回正文，请稍后再试。",
    "timeout": "等待模型回复超时，已保留输入。已发出的请求可能计费。",
    "auth": "渠道未授权，请检查所选模型的密钥和权限。",
    "limited": "渠道请求过于频繁，请稍后再试。",
    "balance": "渠道拒绝计费，请检查账户额度。",
    "structured": "模型服务未生成完整的结构化回复，请检查模型是否支持所选的 JSON 格式。",
    "gateway": "模型网关返回 HTTP 502，请检查推理引擎和服务日志。",
    "unavailable": "模型服务暂不可用（HTTP 503），请检查模型是否已加载或稍后再试。",
    "gateway_timeout": "模型网关等待上游超时（HTTP 504），请检查服务负载和网关时限。",
    "http": "渠道返回异常状态，请检查服务状态。",
    "network": "无法连接模型服务，请检查网络。",
    "model": "渠道返回的模型与所选型号不符。",
    "format": "已收到回复，但内容不完整或未通过格式校验。",
}


class Notice(Exception):
    """Only authored, actionable messages may be displayed to a user."""

    partial = None
    intake = None


class InvalidDesign(Notice):
    """A completed, unusable proposal. Not an EDA, permission or transport fault."""


class DuplicateSelection(Notice):
    """Do not repeat an identical catalogue query, even in a different order."""


class RequestLimit(Notice):
    """An internal correction may use only the remaining request allowance."""


def check_fixed_selection(queries):
    for query in queries:
        if model := component_preferences.disabled(query):
            raise Notice(f"此方案使用的 {model} 已停用。请在器件优选中启用或更换方案。")


def alignment(card):
    return architecture.review(card["description"], card["architecture"]["plan"])


def require_alignment(card):
    if alignment(card)["blocked"]:
        raise Notice("方案和原话还没对上。请先修正方案，再继续。")


SYSTEM_DRAWING_NOTICE = (
    "整机专用布局和原版改尺寸需要在后台核对地铜、丝印和原生工程，暂不支持实时接管。"
    "如需边画边改，请使用通用逐脚设计。"
)


def study_for(card):
    # Do not issue an ordinary placement/drawing ticket for an unbound assembly.
    if external_parts.requires_layout(card["description"]):
        return None
    if card.get("io_trial") or card.get("wiring") or card.get("parts", {}).get("path"):
        return None
    return native_design.descriptor(
        card["description"],
        card.get("parts", {}).get("results", ()),
        allow_fixed=(modes.active.get() or {}).get("base") != "pro",
    )


def delivery(card):
    """Derive options from user text only. Do not change durable, signed outlines."""
    text = card["description"]
    layers = board_layers.requested(text)
    spec = signal_bank.offer(text)
    return {
        "question_slots": architecture.question_slots(text, card["architecture"]),
        "copper_layers": layers,
        "layer_options": board_layers.options(text)
        if layers != board_layers.UNRESOLVED
        else [],
        "context": intake.context(text, card["architecture"]["plan"]),
        "signals": spec["signals"] if spec else [],
        "study": study_for(card),
        "input_option": None
        if external_parts.requires_layout(text) or board_layers.needs_multilayer(text)
        else input_roles.offer(text, card.get("parts", {}).get("results", [])),
        "budget": signal_bank.load_check(text),
        "hint": signal_bank.next_fact(text) if not spec else None,
        "partial_only": card.get("provider") is None and bool(spec),
    }


def has_eda():
    tools = local_tools.paths.get()
    return bool(tools["eda"] if tools is not None else local_tools.locate("eda"))


@contextmanager
def installed(options):
    token = local_tools.paths.set(local_tools.discover(options["tools"]))
    try:
        yield
    finally:
        local_tools.paths.reset(token)


# Snapshot the same non-secret preferences for selection, caching and permissions.
_active_preferences = ContextVar("active_preferences")


def design_action(fn):
    """Snapshot one policy and tool installation across all nested design steps."""
    params = signature(fn)

    @wraps(fn)
    def run(self, *args, **kwargs):
        if modes.active.get() is not None:
            return fn(self, *args, **kwargs)
        try:
            prefs = self.settings.public()
        except ConfigError as exc:
            raise Notice(str(exc)) from None
        bound = params.bind(self, *args, **kwargs)
        mode = modes.canonical(bound.arguments.get("work_mode", prefs["mode"]))
        if not isinstance(mode, str) or mode not in prefs["options"]["modes"]:
            raise Notice("请选择可用的工作模式。")
        if self.follow_settings and mode != prefs["mode"]:
            raise Notice("工作模式已变更，请刷新工作台后再试。")
        policy = prefs["options"]["modes"][mode]
        if "work_mode" in params.parameters:
            bound.arguments["work_mode"] = policy["base"]
        with (
            installed(prefs["options"]),
            controllers.use(prefs["options"]["controllers"]),
            component_preferences.use(
                prefs["options"]["components"], prefs.get("part_selections", ())
            ),
            knowledge.sources(prefs["options"]["general"]["third_party"]),
        ):
            token = modes.active.set(
                {
                    **policy,
                    "spacing": prefs["options"]["general"]["spacing"],
                    "design_preference": prefs["options"]["general"][
                        "design_preference"
                    ],
                }
            )
            snapshot = _active_preferences.set(
                (mode, prefs["options"], prefs.get("part_selections", ()))
            )
            try:
                return fn(*bound.args, **bound.kwargs)
            finally:
                _active_preferences.reset(snapshot)
                modes.active.reset(token)

    return run


def describe(prefs):
    prefs["controller_defaults"] = {
        m: [*d, *component_preferences.SUPPLIER[d[2]]]
        for m, d in controllers.BUILTINS.items()
    }
    prefs["part_aliases"] = controllers.ALIASES
    prefs["component_catalog"] = component_preferences.catalog()
    prefs["selected_parts"] = {
        r["model"]: {
            **part_selection.evidence(r["category"], r["model"]),
            "checked": r["checked"],
            "category": r["category"],
        }
        for r in prefs.pop("part_selections", [])
    }
    prefs["primary_sources"] = primary_sources.documents()
    prefs["output_defaults"] = {
        base: modes.default_outputs(base) for base in modes.CHOICES
    }
    # These are the actual per-stage instructions, not a second UI-only prompt.
    prefs["instructions"] = {
        base: {
            "planner": modes.planner("", base).strip(),
            "compiler": modes.compiler("", base).strip(),
        }
        for base in modes.CHOICES
    }
    with installed(prefs["options"]):
        prefs["detected"] = local_tools.paths.get()
        prefs["available"] = {
            "eda": has_eda(),
            "freecad": bool(mechanical.executable()),
            "platformio": bool(system_firmware.compiler()),
        }
    return prefs


@contextmanager
def writer(root):
    """An OS lock is released even if the local app exits unexpectedly."""
    root.mkdir(exist_ok=True, parents=True)
    with (root / ".writer").open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Notice("另一窗口正在绘制，请先到该窗口查看进度。") from None
        yield


def board_view(observed, report):
    """Bounded projection of the re-opened station. Coordinates stay in EDA mil."""
    layout, routing = report["layout"], report["routing"]
    copper = observed["copper"]
    return {
        "checks": {
            "drc": layout["drc_count"],
            "ratlines": layout["ratlines"],
            "nets": routing["nets"],
            "traces": layout["traces"],
            "vias": routing["vias"],
        },
        "parts": [
            {
                "ref": part["ref"],
                "at": part["at"][:2],
                "label": observed["designators"][part["ref"]][1:3],
                "pins": [center[1:3] for center in part["centers"]],
                "nets": sorted({net for _, net in part["pads"] if net}),
            }
            for part in observed["placed"]
        ],
        "holes": [[m["x"], m["y"], m["hole"][1]] for m in observed.get("mounts", [])],
        "lines": [
            [r[k] for k in ("layer", "startX", "startY", "endX", "endY", "lineWidth")]
            for r in copper["lines"]
        ],
        "vias": [
            [v[k] for k in ("x", "y", "diameter", "holeDiameter")]
            for v in copper["vias"]
        ],
    }


MANUAL_TTL = 1800
AUTO_TTL = 30


class Desk:
    def __init__(self, runs, settings_root=None, *, follow_settings=False):
        # Programmatic callers may select a preset per request; browser tabs must
        # follow the persisted profile (including restrictions) across requests.
        self.follow_settings = follow_settings
        self.has_profile_root = settings_root is not None
        self.settings = Settings(settings_root or runs.resolve() / ".settings")
        self.tasks = {}
        self.projects = runs.resolve() / "workbench"
        self.receiver = pcb_receiving.Receiver(self.projects.parent)
        self.confirming_received = False
        self.lock = threading.Lock()
        self.drafts = {}
        self.job = None
        self.job_started = None
        self.live = None
        self.concepts = {}
        # Per-draft, session-only. Never part of the signed project.
        self.selection_history = {}
        self.part_offers = {}
        self.hardware_choices = hardware_design.ChoiceCache()
        self.choice_hints = {}
        self.system_records = {}

    def _store_preview(self, ticket, card, source=None):
        # A cancelled automatic countdown can still be confirmed manually.
        with self.lock:
            now = time.monotonic()
            expired = [
                key
                for key, (_, _, created) in self.drafts.items()
                if now - created > MANUAL_TTL
            ]
            for key in expired:
                del self.drafts[key]
            self.drafts[ticket] = (card, source, now)

    def resolve(self, name):
        if not isinstance(name, str) or not RUN.fullmatch(name):
            raise Notice("请从工程列表里选择一个版本。")
        path = self.projects / name
        if not path.is_dir() or path.resolve() != path:
            raise Notice("找不到这个版本，请返回工作台刷新工程列表。")
        return path

    def health(self, provider=None, english=False):
        return health.diagnose(
            self.projects, self.settings, provider=provider, english=english
        )

    def ping(self):
        return {"ok": True}

    def received_pcb_status(self, folder=None):
        try:
            return self.receiver.status(folder)
        except (OSError, ValueError):
            raise Notice("复验目录不可用，请查看当前的重开记录。") from None

    def discard_received_pcb(self, ticket):
        return self.receiver.discard(ticket)

    @design_action
    def reopen_received_pcb(self, stream, size, headers):
        if not has_eda():
            raise Notice("未找到嘉立创 EDA 专业版，请在设置中检查本机工具。")
        with self.lock:
            if self.confirming_received or (
                self.job and self.job["state"] == "building"
            ):
                raise Notice("请等待当前工程保存和检查完成。")
            self.confirming_received = True
        try:
            return self.receiver.start(stream, size, headers)
        finally:
            with self.lock:
                self.confirming_received = False

    def home(self):
        items = []
        if self.projects.is_dir():
            for path in sorted(
                self.projects.iterdir(),
                key=lambda p: p.name.partition("-")[2],
                reverse=True,
            ):
                if (
                    not RUN.fullmatch(path.name)
                    or not path.is_dir()
                    or path.resolve() != path
                ):
                    continue
                # Listing metadata is only a hint. Opening a version always re-audits it.
                item = {"id": path.name, "label": "待检查的版本"}
                try:
                    card = read(path / "decision.json")
                    test_only = native_design.is_test_project(card, path)
                    label = clean(
                        card["edit"]["request"]
                        if card.get("edit")
                        else card["description"]
                    )
                    item.update(
                        label=(
                            "测试工程 · "
                            if test_only and not label.startswith("测试工程")
                            else ""
                        )
                        + label,
                        **native_design.test_project_status({"test_only": test_only}),
                        revision=card.get("source") is not None,
                        kind=path.name.partition("-")[0]
                        if path.name.startswith(
                            ("sheet-", "pads-", "layout-", "route-", "fab-")
                        )
                        else card.get("kind", "station"),
                    )
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    if native_design.is_test_project(path=path):
                        item.update(
                            label="测试工程 · 待检查的版本",
                            **native_design.test_project_status(path=path),
                        )
                items.append(item)
        with self.lock:
            active = (
                self._job_view()
                if self.job and self.job["state"] == "building"
                else None
            )
        try:
            preferences = self.settings.public()
        except ConfigError as err:
            preferences = {
                "mode": modes.DEFAULT,
                "startup": None,
                "profiles": [],
                "warning": str(err),
                "options": defaults(),
            }
        describe(preferences)
        return {
            "settings": preferences,
            "first_run": self.has_profile_root and not self.settings.path.exists(),
            "freecad": preferences["available"]["freecad"],
            "thicknesses": mechanical.THICKNESSES,
            "eda": preferences["available"]["eda"],
            "execution_pattern": architecture.EXECUTION,
            "providers": {
                k: bool(os.getenv(v.env)) for k, v in providers.TARGETS.items()
            },
            "items": items,
            "active": active,
        }

    def configure(
        self,
        mode,
        provider,
        remember,
        form=None,
        remove=None,
        discard=None,
        options=None,
        selection_tickets=None,
    ):
        tickets = [] if selection_tickets is None else selection_tickets
        if (
            type(tickets) is not list
            or any(type(t) is not str for t in tickets)
            or len(set(tickets)) != len(tickets)
        ):
            raise Notice("选型凭据无效。")
        try:
            with self.lock:
                if any(t not in self.part_offers for t in tickets):
                    raise Notice("选型结果已过期，请重新选型。")
                prefs = self.settings.update(
                    mode,
                    provider,
                    remember,
                    form,
                    remove,
                    options,
                    adoptions=[self.part_offers[t] for t in tickets],
                )
                for t in tickets:
                    del self.part_offers[t]
        except ConfigError as err:
            raise Notice(str(err)) from None
        except OSError:
            raise Notice("未能保存设置，请检查本机设置目录的写入权限。") from None
        if isinstance(discard, str):
            with self.lock:
                self.drafts.pop(discard, None)
        return describe(prefs)

    def tool_path(self, kind, action, path=""):
        if kind not in local_tools.KINDS or action not in ("browse", "search", "check"):
            raise Notice("请选择本机工具。")
        if action == "browse":
            try:
                path = local_tools.browse(kind)
            except OSError:
                raise Notice("无法打开文件选择器，请直接粘贴路径。") from None
            if path is None:
                return {"cancelled": True}
        if action == "search":
            return {"path": local_tools.locate(kind)}
        found = local_tools.checked(kind, path)
        if not found:
            raise Notice(
                {
                    "eda": "请选择嘉立创 EDA 安装目录中的 lceda-pro.exe。",
                    "freecad": "请选择 FreeCAD 安装目录中的 FreeCAD.exe 或自带的 python.exe。",
                    "platformio": "请选择已安装 PlatformIO 的 Python 环境中 Scripts 目录下的 pio.exe。",
                }[kind]
            )
        return {"path": found}

    def _connection(self, provider, form=None):
        try:
            return providers.bind(*self.settings.connect(provider, form))
        except ConfigError as err:
            raise Notice(str(err)) from None

    def probe(self, provider, form=None):
        # One fixed outline, with the real planning schema and parser. Never
        # include the current draft, mode preferences or project data.
        with self._connection(provider, form) as name:
            try:
                prompt = architecture.PROMPT
                if providers.uses_grammar(name):
                    prompt += architecture.STRUCTURED_HINT
                _, meta = providers.request(
                    name,
                    {"description": "制作一盏桌面小夜灯，用一个按钮开关灯光。"},
                    providers.credential(name),
                    parse=architecture.parse_suggestion,
                    name="connection_check",
                    prompt=prompt,
                    schema=architecture.FORMAT,
                )
            except providers.ProviderError as err:
                raise Notice(
                    PROVIDER_NOTICES.get(
                        err.reason, "未取得有效的 JSON 回复，请检查 API 格式。"
                    )
                ) from None
        return {"model": meta["returned"], "elapsed_ms": meta["elapsed_ms"]}

    @design_action
    def board_step(self, name, expected_version, thickness, work_mode):
        if not isinstance(expected_version, str):
            raise Notice("请先打开已核对的 PCB 版本。")
        if not modes.permitted("step"):
            raise Notice("当前模式未启用 FreeCAD，可在设置的工作模式中开启。")
        board = self.result(name, expected_version)
        require_design_source(board)
        if (
            board.get("state") != "review"
            or not board.get("board")
            or board["version"] != expected_version
        ):
            raise Notice("请先打开已核对的 PCB 版本。")
        if not mechanical.executable():
            raise Notice("请在「设置 → 本机工具」中搜索或选择 FreeCAD。")
        try:
            return mechanical.export_step(board, thickness)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            raise Notice(
                "FreeCAD 执行或 STEP 回读失败。请检查板厚、安装孔和运行环境。未修改源工程。"
            ) from None

    @design_action
    def model_library(self, work_mode):
        if not modes.permitted("step"):
            raise Notice("请先启用 FreeCAD。")
        return {
            "items": [
                {k: e[k] for k in ("role", "id", "name")}
                for e in external_parts.library_entries(
                    self.settings.path.parent / "models"
                )
            ]
        }

    @design_action
    def forget_model(self, role, model_id, work_mode):
        if not modes.permitted("step"):
            raise Notice("请先启用 FreeCAD。")
        for entry in external_parts.library_entries(
            self.settings.path.parent / "models"
        ):
            if (role, model_id) == (entry["role"], entry["id"]):
                try:
                    path = entry["path"]
                    path.unlink()
                except OSError:
                    raise Notice("无法移除该库副本，请重新打开模型列表。") from None
                if path.parent.name == f"{role}-{model_id}":
                    try:
                        path.parent.rmdir()  # Only an empty, per-model directory.
                    except OSError:
                        pass
                return {"removed": True}
        raise Notice("未找到指定的本机模型副本。")

    @design_action
    def external_step(self, source, work_mode, selected=None, remember=False):
        if not modes.permitted("step"):
            raise Notice("当前模式未启用 FreeCAD，可在设置的工作模式中开启。")
        if not isinstance(source, str):
            raise Notice("请重新打开草案。")
        native = None
        if source.startswith("product-"):
            card = self.result(source)
            if (
                not card.get("mx_binding", {}).get("available")
                or not card["audit"]["solid"]
            ):
                raise Notice("请先完成原生工程检查与 FreeCAD 结构导出。")
            native = self.resolve(source)
        elif saved_outline(source):
            card = self.result(source)
        else:
            with self.lock:
                card = self.concepts.get(source)
                if not card and source in self.drafts:
                    card = self.drafts[source][0]
        require_design_source(card)
        if not card or not (
            card.get("architecture") or card.get("panel", {}).get("mx")
        ):
            raise Notice("请重新打开草案。")
        try:
            return external_parts.assemble(
                external_parts.plan(card["description"]),
                native=native,
                library=self.settings.path.parent / "models",
                selected=selected,
                remember=remember,
            )
        except ValueError as exc:
            raise Notice(str(exc)) from None
        except (OSError, KeyError, TypeError, subprocess.SubprocessError):
            raise Notice(
                "未通过 STEP 检查。请检查实体、装配基准、预留区边界和 FreeCAD 环境。未修改原文件。"
            ) from None

    def pilot(self, task, stop=False):
        if not isinstance(task, str) or type(stop) is not bool:
            raise Notice("无效的任务。")
        with self.lock:
            run = self.tasks.get(task)
            if not run:
                return {"state": "idle"}
            if stop:
                run["stop"] = True
            return {
                "state": "stopping" if run["stop"] else "running",
                "stages": list(run["stages"]),
            }

    @contextmanager
    def _track(self, task, work_mode, *, local=False):
        limit = modes.call_limit(work_mode, local)
        run = {"stop": False, "stages": []}
        if task is not None:
            if (
                work_mode != "super"
                or not isinstance(task, str)
                or not re.fullmatch(r"[a-f0-9-]{32,36}", task)
            ):
                raise Notice("无效的超能任务。")
            with self.lock:
                if task in self.tasks:
                    raise Notice("该任务正在执行，请勿重复发送。")
                self.tasks[task] = run

        def step(stage=None):
            with self.lock:
                if run["stop"]:
                    raise Notice("已停止，未发起绘图。已发送的模型请求可能计费。")
                if stage:
                    if len(run["stages"]) >= limit:
                        raise RequestLimit("已达到单次请求上限，未发起绘图。")
                    run["stages"].append(stage)

        handle = providers.on_request.set(step)
        budget = providers.available_calls.set(
            lambda: max(0, limit - len(run["stages"]))
        )
        try:
            yield
            step()
        finally:
            providers.available_calls.reset(budget)
            providers.on_request.reset(handle)
            if task is not None:
                with self.lock:
                    self.tasks.pop(task, None)

    @design_action
    def preview(
        self,
        text,
        base=None,
        answer=None,
        provider=None,
        expected_version=None,
        continuation=None,
        product_source=None,
        replies=None,
        recheck=False,
        work_mode=modes.DEFAULT,
        task=None,
        auto_draw=False,
    ):
        if auto_draw and not modes.permitted("auto"):
            raise Notice("当前模式未启用自动绘制。")
        if (
            type(auto_draw) is not bool
            or auto_draw
            and (
                work_mode != "super"
                or task is None
                or any(v is not None for v in (base, answer, continuation, replies))
                or recheck
            )
        ):
            raise Notice("自动绘制仅限超能模式下本次授权的独立新工程。")
        if not isinstance(provider, str) or not provider:
            raise Notice("请先在工作台设置中选择或添加模型。")
        if not isinstance(text, str):
            raise Notice("请检查需求文字。")
        prior = previous_hardware = None
        if product_source is not None:
            if (
                not isinstance(product_source, str)
                or auto_draw
                or recheck
                or any(v is not None for v in (base, answer, continuation, replies))
            ):
                raise Notice("不能同时修改两份方案。")
            if product_source.startswith("product-") and RUN.fullmatch(product_source):
                previous = self.result(product_source)
            else:
                with self.lock:
                    saved = self.drafts.get(product_source)
                    previous = (
                        saved[0]
                        if saved and time.monotonic() - saved[2] < MANUAL_TTL
                        else {}
                    )
            require_design_source(previous)
            if not previous.get("product") or not text.startswith(
                previous["description"] + "；补充："
            ):
                raise Notice("交互方案已变化或过期，请编辑完整需求后重新发送。")
            prior = previous["product"]
            previous_hardware = previous.get("initial_hardware") or previous.get(
                "hardware"
            )
        src = None if base is None else self.resolve(base)
        if src is not None:
            require_design_source(path=src)
        previous_questions = previous_blocks = None
        deferred = None
        revise = None
        if type(recheck) is not bool or (
            recheck and (not continuation or replies is not None)
        ):
            raise Notice("请在原方案中核对需求。")
        if replies is not None and continuation is None:
            raise Notice("请在原方案中逐项回答。")
        if continuation is not None:
            hint = None
            if not isinstance(continuation, str) or answer is not None:
                raise Notice("请重新打开方案再补充。")
            if saved_outline(continuation):
                earlier = self.result(continuation)
            else:
                with self.lock:
                    earlier = self.concepts.get(continuation)
                    hint = self.choice_hints.get(continuation)
            require_design_source(earlier)
            if not earlier or not earlier.get("architecture"):
                raise Notice("方案已变化或过期，请重新打开方案再补充。")
            previous_hardware = earlier.get("hardware") or hint
            questions = earlier["architecture"]["plan"]["questions"]
            previous_questions = architecture.question_texts(questions)
            if work_mode == modes.TUNE and not alignment(earlier)["blocked"]:
                previous_blocks = earlier["architecture"]["plan"]["blocks"]
            if recheck:
                issues = alignment(earlier)["issues"]
                if (
                    not issues
                    or text != earlier["description"]
                    or any(r["state"] == "unclear" for r in issues)
                ):
                    raise Notice("请检查原话，直接补充你希望的做法。")
                # Restart from the facts, not the model's erroneous proposal or options.
                revise = [r["label"] for r in issues]
                previous_questions = []
                if "；补充：" in text and questions:
                    deferred = questions
            elif replies is not None:
                if text != earlier["description"]:
                    raise Notice("需求已变化，请重新打开方案再回答。")
                try:
                    text, deferred = architecture.apply_replies(
                        text, questions, replies
                    )
                except ValueError as err:
                    raise Notice(str(err)) from None
            elif not text.startswith(earlier["description"] + "；补充："):
                raise Notice("方案已变化或过期，请重新打开方案再补充。")
            elif architecture.unsure(
                text[len(earlier["description"]) + len("；补充：") :]
            ):
                deferred = questions
        if isinstance(text, str) and architecture.is_execution(
            text.rsplit("；补充：", 1)[-1]
        ):
            raise Notice(
                "这是执行指令，不是新需求。请使用当前方案的预览或确认按钮。未请求模型。"
            )
        evidence, corrections, calls, reuse = [], [], [], []
        multilayer = board_layers.needs_multilayer(text)
        if multilayer:
            # A multilayer study always has an explicit stack review before generation.
            auto_draw = False
        selection = auto_proposal = design_note = None
        try:
            with (
                self._connection(provider),
                providers.time_budget(provider, 240 if auto_draw else 85),
                self._track(
                    task, work_mode, local=providers.target_for(provider).local
                ),
                providers.measure() as calls,
            ):
                try:
                    card = design_intent.route(
                        text,
                        base=src,
                        answer=answer,
                        provider=provider,
                        expected_version=expected_version,
                        previous_questions=previous_questions,
                        previous_blocks=previous_blocks,
                        deferred=deferred,
                        revise=revise,
                        evidence=evidence,
                        work_mode=work_mode,
                        corrections=corrections,
                    )
                except providers.ProviderError as exc:
                    # A rejected outline is not a circuit. For a one-shot blank
                    # project only, allow the independent parts designer to work
                    # from clean user text. Do not retry a failed transport,
                    # refusal, identity mismatch, prior edit or circuit review.
                    if not (
                        auto_draw
                        and has_eda()
                        and (
                            exc.reason == "schema"
                            or getattr(exc, "invalid_json", False)
                        )
                        and len(calls) == 1
                        and calls[0]["stage"] == "system_outline"
                        and calls[0]["status"] == exc.reason
                    ):
                        raise
                    card = self._word_card(text)
                    corrections.append("规划格式有误，已丢弃回复，改用原话单独设计")
                plan = card.get("architecture", {}).get("plan")
                interactive = plan and interaction.relevant(plan, text)
                reserved = plan and external_parts.requires_layout(card["description"])
                if (
                    src is None
                    and interactive
                    and not deferred
                    and interaction.can_delegate(text, plan["questions"])
                    and (not reserved or external_parts.native_mx(card["description"]))
                    and not alignment(card)["blocked"]
                ):
                    try:
                        mode, options, _ = _active_preferences.get()
                        hardware = product.decide(
                            card["description"],
                            plan,
                            provider,
                            previous_hardware,
                            cache=None if recheck or revise else self.hardware_choices,
                            scope=fingerprint(mode, options),
                            reuse=reuse,
                        )
                        card = {**card, "hardware": hardware}
                        if product.adapter(hardware) and not multilayer:
                            card = product.proposal(
                                card["description"],
                                plan,
                                provider,
                                modes.active.get()["spacing"],
                                hardware,
                                prior,
                            )
                        else:
                            design_note = f"已选 {hardware['mpn']}。可继续查库并设计整机接线、固件接口和装配约束，尚未写入工程。"
                            if auto_draw and has_eda() and modes.permitted("parts"):
                                selection = self._system_design(card, provider)
                                design_note = selection["message"]
                    except (ValueError, RequestLimit):
                        corrections.append("未采用没有通过功能核对的组合")
                        design_note = (
                            "已保留设计草案。当前组合还不能覆盖全部功能，未创建工程。"
                        )
                    except providers.ProviderError as exc:
                        if exc.reason not in (
                            "schema",
                            "format",
                            "length",
                            "empty",
                            "structured",
                            "timeout",
                            "network",
                            "gateway",
                            "unavailable",
                            "gateway_timeout",
                        ):
                            raise
                        design_note = "已保留功能方案。整机核对尚未完成，未写入工程。"
                # One explicit new-project grant covers the same lookup and netlist
                # steps as the manual button. Never issue a ticket for placement.
                if (
                    auto_draw
                    and card.get("architecture")
                    and card["state"] == "concept"
                    and not alignment(card)["blocked"]
                    and not interactive
                    and not reserved
                    and not study_for(card)
                    and not io_trial.offer(card)
                    and not measurement.options(card)
                    and has_eda()
                ):
                    try:
                        selection = self._plan_design(
                            self._remember(card),
                            provider,
                            reselect=not any(c["status"] != "ok" for c in calls),
                        )
                        auto_proposal = selection.pop("proposal", None)
                        design_note = selection.pop("design_note", None)
                    except Notice:
                        design_note = "已保留需求。自动核对已暂停，未提交绘图。"
        except providers.ProviderError as err:
            message = PROVIDER_NOTICES.get(
                err.reason, "模型未返回可用方案，请检查渠道配置。"
            )
            outline_only = bool(calls) and all(
                c["stage"] == "system_outline" for c in calls
            )
            repaired = outline_only and len(calls) > 1
            failure = Notice(
                message
                + (
                    " 自动核对已停止，未创建工程。"
                    if repaired
                    else " 未创建工程，未自动重发。"
                )
            )
            # Keep the last valid plan separate from the new user text. No stale CAD rights.
            if (
                continuation is not None
                and base is None
                and answer is None
                and not recheck
                and not auto_draw
                and not revise
                and err.reason
                in (
                    "format",
                    "schema",
                    "empty",
                    "length",
                    "structured",
                    "timeout",
                    "network",
                    "gateway",
                    "gateway_timeout",
                    "unavailable",
                )
                and outline_only
                and calls[-1]["status"] == err.reason
                and text.startswith(earlier["description"] + "；补充：")
            ):
                failure.intake = {
                    **intake.clarify(text, message),
                    "text": text,
                    "continued_intake": True,
                }
            if (
                auto_draw
                and err.reason in ("format", "schema", "empty", "length", "structured")
                and calls
                and calls[-1]["stage"] in ("system_outline", "circuit_plan")
            ):
                # A malformed reply consumes the original grant. Offer a new,
                # explicitly requested parts search without reusing its output.
                failure.intake = intake.clarify(text, message)
            # Keep the request failed. Only a fresh, manual outline may offer a
            # separate bench experiment directly from the user's own words.
            # Never reuse a rejected response, supersede a draft or retry a call.
            if (
                err.reason
                in (
                    "format",
                    "schema",
                    "empty",
                    "length",
                    "structured",
                    "network",
                    "timeout",
                )
                and outline_only
                and calls[-1]["status"] == err.reason
                and not auto_draw
                and base is continuation is answer is None
            ):
                if err.reason in ("format", "schema") and work_mode != "super":
                    failure.partial = self._partial_offer(text)
                if not failure.partial:
                    # The model call is still a failure. The desk can make useful
                    # progress from user facts without substituting a CAD plan.
                    failure.intake = intake.clarify(text, message)
            raise failure from None
        except ValueError as err:
            if str(err).startswith(
                ("当前工程已变化", "每轮请", "输入疑似", "这条需求", "请选择", "请回答")
            ):
                raise Notice(str(err)) from None
            raise Notice("无法核对原版或答复，请返回原版重新检查。") from None
        out = {
            k: card[k]
            for k in (
                "state",
                "message",
                "question",
                "proposal",
                "changes",
                "kind",
                "brief",
                "architecture",
                "provider",
                "advice",
                "product",
                "hardware",
                "initial_hardware",
                "panel",
                "case_mm",
                "outputs",
                "gap",
            )
            if k in card
        }
        if work_mode in ("pro", "super"):
            out["run"] = {
                "corrections": corrections,
                **({"hardware_reuse": reuse[0]} if reuse else {}),
                "calls": [
                    {
                        k: c[k]
                        for k in (
                            "stage",
                            "input_tokens",
                            "output_tokens",
                            "elapsed_ms",
                        )
                    }
                    for c in calls
                ],
            }
        if replies is not None:
            out["text"] = text
        if (card.get("architecture") or card.get("kind") == "product") and (
            external := external_parts.plan(card["description"])
        ):
            out["external"] = external
        if card.get("architecture"):
            # Do not mutate the signed message used to reopen older drafts.
            out["message"] = "已整理需求。可以从原话直接选型接线，或补充使用要求。"
            if interactive and design_note:
                out["message"] = design_note
            out["alignment"] = alignment(card)
            brief = intake.worksheet(text)
            if brief["supply_question"]:
                out["focus"] = brief
            if not out["alignment"]["blocked"]:
                out["delivery"] = delivery(card)
                if not external_parts.requires_layout(text) and (
                    candidate := io_trial.offer(card)
                ):
                    out["io_trial"] = candidate
                    out["message"] = (
                        "操作板的接法有条件需要核对。"
                        if candidate["problems"]
                        else "可以先核对按键、灯和控制板的接线，暂不绘图。"
                    )
                out["measurement"] = measurement.options(card)
                if out["measurement"]:
                    out["message"] = (
                        "可以先比较测量部分的接法。确认后，我会查库并试算，不会直接绘图。"
                        if out["measurement"]["paths"]
                        else "测量部分有条件需要核对，先看草案中的提示。"
                    )
            else:
                out["message"] = (
                    "前后提到的数量不同，请告诉我最后要多少。"
                    if any(r["state"] == "unclear" for r in out["alignment"]["issues"])
                    else "我发现方案和原话有出入，先停在这里。可以按原意重做，或直接告诉我哪里要改。"
                )
        if card.get("kind") == "circuit" and card["state"] == "confirm":
            out["analysis"] = explain(card["spec"])
            if evidence:
                out["analysis"]["tests"] = evidence
        if card.get("kind") == "idea" and card.get("candidate"):
            out["candidate"] = card["candidate"]
        if answer and card.get("model") and card["state"] == "clarify":
            out["answered_question"] = local(text, src is not None)["message"]
        if prior and card["state"] != "clarify":
            with self.lock:
                self.drafts.pop(product_source, None)
        if card.get("gap"):
            return out
        if card["state"] == "concept":
            if selection:
                out.update(selection)
            else:
                out["save_key"] = self._remember(
                    card, previous_hardware=previous_hardware if not recheck else None
                )
            if design_note and not interactive:
                out["design_note"] = design_note
            if (
                not card.get("architecture")
                and not card.get("candidate")
                and card.get("brief")
                and src is None
            ):
                out["message"] = "已保留需求和待核对项，可以直接按原话查库设计。"
            study = out.get("delivery", {}).get("study")
            if (
                auto_draw
                and not card.get("hardware")
                and study
                and study["type"] == "bridge"
                and has_eda()
                and not out.get("io_trial")
            ):
                auto_proposal = self.prepare_study(out["save_key"])
            if auto_proposal and auto_proposal.get("layers") in board_layers.MULTILAYER:
                out["layer_proposal"] = auto_proposal
                out["design_note"] = "模型建议多层板，请先核对层数与叠层假设。"
            elif auto_proposal:
                manual = auto_proposal["ticket"]
                out["auto_study"] = auto_proposal["type"]
                with self.lock:
                    self.drafts["auto." + manual] = self.drafts.pop(manual)
                out.update(ticket="auto." + manual, auto_draw=True)
        if card["state"] == "confirm":
            if src is not None and card.get("kind") in modules.TITLES:
                out["previous"] = card["source"]["functions"]
            elif src is not None:
                out["impact"] = station_diff.preview(card)
            if card.get("kind") == "product" and not has_eda():
                auto_draw = False
                out["message"] = (
                    "已保留交互方案。请在「设置 → 本机工具」配置嘉立创 EDA 专业版后生成。"
                )
            ticket = ("auto." if auto_draw else "") + secrets.token_urlsafe(24)
            if auto_draw:
                out["auto_draw"] = True
            # Advisory notes are neither design inputs nor durable approval fields.
            card.pop("advice", None)
            self._store_preview(ticket, card, src)
            out["ticket"] = ticket
        return out

    @design_action
    def revise_station(self, ticket, options):
        """Change only explicit toggles on an existing manual preview."""
        with self.lock:
            old = self.drafts.get(ticket) if isinstance(ticket, str) else None
        if (
            not old
            or ticket.startswith("auto.")
            or time.monotonic() - old[2] > MANUAL_TTL
            or old[0].get("schema") != "station.draft/1"
            or options is None
        ):
            raise Notice("未找到可调整的预览。")
        card, src, _ = old
        try:
            updated = station.revise(card, card["source"], options)
        except (ValueError, TypeError):
            raise Notice("未能核对勾选的功能，已保留原方案。") from None
        if updated["state"] != "confirm":
            raise Notice("所选功能与原版相同，无需创建新工程。")
        out = {
            k: updated[k]
            for k in ("state", "message", "proposal", "changes", "provider")
        }
        if src is not None:
            out["impact"] = station_diff.preview(updated)
        out["ticket"] = secrets.token_urlsafe(24)
        with self.lock:
            if self.drafts.get(ticket) is not old:
                raise Notice("此预览已失效。")
            self.drafts.pop(ticket)
            self.drafts[out["ticket"]] = (updated, src, time.monotonic())
        return out

    def outline_from_words(self, text):
        card = self._word_card(text)
        info = delivery(card)
        return {
            **card,
            "text": card["description"],
            "alignment": alignment(card),
            "delivery": info,
            "external": external_parts.plan(card["description"]),
            "save_key": self._remember(card),
        }

    @staticmethod
    def _word_card(text):
        """Explicit recovery after a malformed outline. No rejected answer or stale parts."""
        try:
            text = clean(text)
            if architecture.is_execution(text.rsplit("；补充：", 1)[-1]):
                raise ValueError
            chunks = re.split(r"(?<=[。！？；;!?])", text)
            # Keep literal excerpts, not invented user choices or a reused model plan.
            # Naming quoted controllers lets alignment distinguish a missing part
            # from a requirement that was carried through to the parts search.
            controllers = list(architecture.requirements.controller_specs(text))
            card = architecture.outline(
                text,
                None,
                {
                    "blocks": [
                        {
                            "name": ("原话 · " + " / ".join(controllers))
                            if i == 0 and controllers
                            else f"原话 · 第 {i + 1} 段",
                            "kind": "other",
                            "incoming": chunk,
                            "outgoing": "按此要求选型和设计接线",
                        }
                        for i, chunk in enumerate(chunks)
                        if chunk
                    ],
                    "questions": [],
                    "checks": ["核对每项要求与实际元件、接口及网络的对应关系。"],
                },
            )
        except (ValueError, TypeError):
            raise Notice("请检查硬件需求文字。") from None
        require_alignment(card)
        return card

    def _partial_offer(self, text):
        spec = signal_bank.offer(text)
        if not spec:
            return None
        plan = {
            "blocks": [
                {
                    "name": "独立信号缓冲试验，不含整机设计",
                    "kind": "logic",
                    "incoming": "、".join(spec["signals"]),
                    "outgoing": "仅同相逻辑输出，不能驱动负载",
                }
            ],
            "questions": [],
            "checks": ["逐路核对输入与输出的对应关系。电平、极性和时序仍需实测。"],
        }
        card = architecture.outline(spec["description"], None, plan)
        if not card or alignment(card)["blocked"]:
            return None
        return {
            **card,
            "alignment": alignment(card),
            "delivery": delivery(card),
            "save_key": self._remember(card),
        }

    def _remember(self, card, *, attempts=(), system=None, previous_hardware=None):
        key = secrets.token_urlsafe(24)
        with self.lock:
            self.concepts[key] = card
            # A clarification between two viable plans must not erase the
            # tentative part. Do not expose it as a current design or save it.
            if (
                card.get("architecture")
                and not card.get("hardware")
                and (choice := hardware_design.previous_choice(previous_hardware))
            ):
                self.choice_hints[key] = choice
            if system and system.get("devices"):
                self.system_records[key] = deepcopy(system)
            if attempts:
                self.selection_history[key] = list(attempts)
        return key

    @design_action
    def check_io(self, source, peer=None):
        """First click queries the library. Later comparisons only replay that evidence."""
        if not isinstance(source, str):
            raise Notice("请重新打开系统方案。")
        if saved_outline(source):
            raw = self._read_idea(self.resolve(source))
        else:
            with self.lock:
                raw = self.concepts.get(source)
        if not raw or not raw.get("architecture") or "part_record" in raw:
            raise Notice("请先打开未查其他器件的操作板方案。")
        verified = self._verified_outline(raw)
        info = verified.get("io_trial")
        if not info or info["problems"]:
            raise Notice("请先核对板上按键、指示灯和外接控制板的条件。")
        card = dict(raw)
        assignments = card.pop("io_labels", None)
        prior = card.pop("io_record", None)
        try:
            if prior is None:
                if not modes.permitted("parts"):
                    raise Notice("当前模式未启用器件库查询，可在设置的工作模式中开启。")
                if peer is not None or not has_eda():
                    raise Notice("请先连接嘉立创 EDA，核对器件库。")
                check_fixed_selection(mpn for _, mpn, _ in io_trial.specs(info))
                with writer(self.projects):
                    record = io_trial.lookup(
                        self.projects.parent / "part-lookups", card, info
                    )
            else:
                record = {**prior, "peer": peer}
            result = io_trial.restore(card, record)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
            raise Notice(
                "未能核对器件、引脚或控制板资料。原方案未变，未自动重试。"
            ) from None
        if assignments is not None:
            result["assignments"] = list(assignments)
            card["io_labels"] = list(assignments)
        return {
            "io_trial": result,
            "save_key": self._remember({**card, "io_record": record}),
        }

    @design_action
    def select_parts(
        self, category, text, provider=None, expand=False, work_mode=None, refresh=False
    ):
        """Standalone selection. Offers can only add preferences, never authorize drawing."""
        if not modes.permitted("parts"):
            raise Notice("当前工作模式未允许查库。")
        if (
            category not in part_selection.CATEGORIES
            or type(expand) is not bool
            or type(refresh) is not bool
        ):
            raise Notice("请检查选型分类和查询方式。")
        try:
            text = part_selection.words(text)
            policy = modes.active.get()
            mode, options, records = _active_preferences.get()
            key = part_selection.query_key(category, text, policy)
            version = part_selection.version(mode, options)
            if (
                not expand
                and not refresh
                and (item := part_selection.reuse(records, category, key, text))
            ):
                return {"reused": True, "items": [item], "calls": []}
            if not provider:
                raise Notice("请先选择用于选型与复核的模型。")
            if not has_eda():
                raise Notice("未找到嘉立创 EDA 专业版 CLI。")

            def lookup(batch):
                with writer(self.projects):
                    return parts.lookup(
                        self.projects.parent / "part-lookups", batch, system=True
                    )

            with (
                self._connection(provider),
                providers.time_budget(provider, 100),
                self._track(
                    None, work_mode, local=providers.target_for(provider).local
                ),
                providers.measure() as calls,
            ):
                items = part_selection.select(provider, category, text, expand, lookup)
            with self.lock:
                for item in items:
                    if item["gaps"]:
                        continue
                    ticket = secrets.token_hex(16)
                    self.part_offers[ticket] = (
                        version,
                        part_selection.receipt(category, key, item),
                    )
                    item["selection_ticket"] = ticket
            return {"reused": False, "items": items, "calls": calls}
        except providers.ProviderError as exc:
            raise Notice(
                PROVIDER_NOTICES.get(exc.reason, "选型或复核未完成，未修改优选库。")
            ) from None
        except (ValueError, ConfigError) as exc:
            raise Notice(str(exc)) from None
        except (OSError, RuntimeError, KeyError, TypeError, AttributeError):
            raise Notice("器件回读未完成，未修改优选库。") from None

    @design_action
    def plan_design(self, source, provider):
        """One user grant: select, check, correct and return a manual preview only."""
        if (
            not isinstance(provider, str)
            or not provider
            or not modes.permitted("parts")
            or not modes.permitted("draw")
        ):
            raise Notice("请检查所选模型以及查库和绘图权限。")
        card = None
        if isinstance(source, str):
            if saved_outline(source):
                card = self.result(source)
            else:
                with self.lock:
                    card = self.concepts.get(source)
        system = card and card.get("hardware") and card.get("architecture")
        with (
            self._connection(provider),
            providers.time_budget(provider, 240 if system else 85),
            self._track(
                None,
                modes.active.get()["base"],
                local=providers.target_for(provider).local,
            ),
        ):
            if system:
                return self._system_design(card, provider)
            return self._plan_design(source, provider)

    def _system_design(self, card, provider):
        from . import pcb_request

        require_alignment(card)
        try:
            pcb_request.parse(card["description"])
        except ValueError as exc:
            raise Notice(str(exc)) from None
        if not has_eda():
            raise Notice("未找到嘉立创 EDA 专业版 CLI。")

        def lookup(batch):
            if step := providers.on_request.get():
                step()
            with writer(self.projects):
                return parts.lookup(
                    self.projects.parent / "part-lookups", batch, system=True
                )

        design = {"status": "incomplete", "order_ready": False, "diagnostics": []}
        try:
            with providers.measure() as system_calls:
                system_design.synthesize(card, provider, lookup, design)
        except providers.ProviderError as exc:
            design["diagnostics"].append("provider:" + exc.reason)
        except RequestLimit:
            design["diagnostics"].append("request_limit")
        except (
            OSError,
            RuntimeError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
        ) as exc:
            design["diagnostics"].append("inspection:" + type(exc).__name__)
        message = (
            f"已核对 {len(design['devices'])} 个器件、{design['nets']} 条网络的连接结构。"
            if design.get("devices")
            else "已保留整机方案，器件或接线仍待核实。"
        ) + "尚未绘制 PCB，不能下单。"
        # The read-only design is not an executable or signed drawing recipe.
        outline = architecture.outline(
            card["description"],
            card["provider"],
            card["architecture"]["plan"],
            direct=False,
        )
        return {
            "system_design": design,
            "design_calls": system_calls,
            "message": message,
            "save_key": self._remember(
                {**outline, "hardware": card["hardware"]}, system=design
            ),
        }

    def _plan_design(self, source, provider, *, reselect=True):
        # Share the caller's deadline, cancellation callback and request budget.
        # A completed read is safe to use as evidence; an uncertain native call is not.
        best = {}
        score = -1
        feedback = None
        for _ in range(2 if reselect else 1):
            try:
                selection = self._find_parts(
                    source, provider=provider, for_design=True, feedback=feedback
                )
                source = selection["save_key"]
                rows = selection["parts"]["results"]
                library = design_agent.inventory(rows)
                with self.lock:
                    text = self.concepts[source]["description"]
                required = design_agent.specified_parts(text, rows, library)
                if missing := [
                    name for name, choices in required.items() if not choices
                ]:
                    return {
                        **selection,
                        "design_note": "查库未能核实指定型号 "
                        + "、".join(missing)
                        + "，未自动换料或绘图。请核对料号或指定可用的替代料。",
                    }
                count = len(library)
                if count > score:
                    best, score = selection, count
                if not selection["delivery"]["study"] or count != len(rows):
                    feedback = (
                        "查库未确认全部型号或脚号，只替换未确认项，不要省略功能。"
                    )
                    continue
                proposal = self.prepare_study(source, provider=provider)
                if proposal["type"] == "graph" and not proposal["off_target"]:
                    return {**selection, "proposal": proposal}
                # A candidate outside the nominal tolerance must not carry a
                # live ticket into a correction, the UI or automatic dispatch.
                with self.lock:
                    self.drafts.pop(proposal["ticket"], None)
                feedback = "标称计算未达到需求，按原目标重新选择组合。"
            except InvalidDesign as exc:
                feedback = str(exc)
            except (DuplicateSelection, RequestLimit):
                break
            except Notice:
                # Busy/uncertain session, changed draft, cancellation, missing
                # permissions, model mismatch and network errors are not retries.
                if not best:
                    raise
                return {
                    **best,
                    "design_note": "已保留查库记录。后续核对已暂停，未提交绘图。",
                }
        return {
            **best,
            "design_note": "已保留需求和可用资料。暂时没有通过全部检查的接线方案，未提交绘图。",
        }

    @design_action
    def find_parts(
        self, source, query="", focus=0, provider=None, path=None, for_design=False
    ):
        return self._find_parts(source, query, focus, provider, path, for_design)

    def _find_parts(
        self,
        source,
        query="",
        focus=0,
        provider=None,
        path=None,
        for_design=False,
        *,
        feedback=None,
    ):
        if not modes.permitted("parts"):
            raise Notice("当前模式未启用器件库查询，可在设置的工作模式中开启。")
        if type(for_design) is not bool or (
            for_design and (query or focus or path is not None)
        ):
            raise Notice("整板选型请使用当前需求，手选型号时请单独查库。")
        if not isinstance(source, str):
            raise Notice("请重新打开系统方案。")
        if saved_outline(source):
            original = self.result(source)
        else:
            with self.lock:
                original = self.concepts.get(source)
        if not original or not original.get("architecture"):
            raise Notice("请先生成系统方案，或重新打开已保存的方案。")
        require_alignment(original)
        if not has_eda():
            raise Notice(
                "未找到嘉立创 EDA 专业版 CLI，未请求模型。请先安装并检查连接。"
            )
        if path is not None and (
            type(path) is not str
            or query != ""
            or type(focus) is not int
            or focus
            or provider is not None
        ):
            raise Notice("请单独确认测量方式。")
        if not isinstance(query, str) or (
            path is None and not query.strip() and not provider
        ):
            raise Notice("请先选择已配置的模型，或手动输入完整型号。")
        card = architecture.outline(
            original["description"],
            original["provider"],
            original["architecture"]["plan"],
            direct=False,
        )
        if card is None:
            raise Notice("请重新打开系统方案。")
        if "hardware" in original:
            try:
                card["hardware"] = hardware_design.validate(
                    card["description"], original["hardware"], policy=not query.strip()
                )
            except ValueError as exc:
                raise Notice(str(exc)) from None
        attempts = ()
        if for_design:
            with self.lock:
                attempts = self.selection_history.get(source, ())
            if attempts and attempts[-1]["provider"] != provider:
                attempts = ()
        try:
            if path is not None:
                if path == "onboard" and controllers.disabled(measurement.MCU[0]):
                    raise Notice(
                        "测量试算的板载主控已停用。请在器件优选中启用，或使用外接读数方案。"
                    )
                items = measurement.selected(card, path)
                check_fixed_selection(
                    sensor.mpn
                    for sensor in measurement.SENSORS
                    if any(item["mpn"] == sensor.code for item in items)
                )
                suggested = len(items)
            else:
                with nullcontext() if query.strip() else self._connection(provider):
                    items, suggested = parts.propose(
                        card,
                        query,
                        focus,
                        provider,
                        for_design=for_design,
                        attempts=[
                            {k: v for k, v in item.items() if k != "provider"}
                            for item in attempts
                        ]
                        + (
                            [{"failure": feedback}]
                            if feedback
                            and (not attempts or not attempts[-1].get("failure"))
                            else []
                        ),
                    )
        except parts.DisabledPart as exc:
            raise InvalidDesign(str(exc)) from None
        except providers.ProviderError as exc:
            if for_design and providers.recoverable_output(exc):
                raise InvalidDesign(
                    "请按指定格式给出完整订货型号和模块编号。"
                ) from None
            raise Notice(
                PROVIDER_NOTICES.get(exc.reason, "未取得有效的型号建议。")
                + " 尚未查库，未自动重发。"
            ) from None
        except ValueError:
            if path is not None:
                raise Notice("测量条件不符，请重新确认方案。") from None
            if for_design:
                raise InvalidDesign("零件清单缺少完整型号或模块编号。") from None
            raise Notice("请检查模块，输入不同的型号或立创编号，用空格隔开。") from None
        if not items:
            if for_design:
                raise InvalidDesign("选型清单为空，需要互补的实际器件。")
            raise Notice("暂时没有可信候选。请补充条件，或输入具体型号再查。")
        if for_design:
            selection = sorted(p["mpn"] for p in items)
            if any(row["models"] == selection for row in attempts):
                raise DuplicateSelection(
                    "模型重复推荐了相同型号，已跳过重复查库和接线。请查看零件，或补充供电方式、器件型号等条件。"
                )
        try:
            with writer(self.projects):
                snapshot = parts.lookup_design(
                    self.projects.parent / "part-lookups", items
                )
            record = {
                "owner": fingerprint(card),
                "provider": "measurement"
                if path is not None
                else "manual"
                if query.strip()
                else provider,
                **({"path": path} if path is not None else {}),
                "items": items,
                "suggested": suggested,
                "snapshot": snapshot,
            }
            report = parts.restore(card, record)
            raw = {**card, "part_record": record}
            update = {"parts": report}
            if path is not None:
                wiring, gaps = measurement.trial(card, report, path)
                report["gaps"] = gaps
                if wiring:
                    raw["wiring_recipe"] = {
                        "schema": fragment.SCHEMA,
                        "owner": fingerprint(record),
                        "settings": wiring["settings"],
                    }
                    update["wiring"] = wiring
                    if link := io_trial.bus_link(wiring):
                        update["bus_link"] = link
        except (
            OSError,
            RuntimeError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
        ):
            raise Notice(
                "未能核对器件库回读。请检查嘉立创 EDA 的登录、连接和独立会话状态。未自动重试。"
            ) from None
        update["delivery"] = delivery({**card, **update})
        # New unsaved draft. Never change a saved version or issue a drawing ticket.
        if for_design:
            unusable = [
                r["mpn"] for r in report["results"] if not design_agent.inventory([r])
            ]
            attempts = (
                *attempts,
                {"provider": provider, "models": selection, "unavailable": unusable},
            )
        return {**update, "save_key": self._remember(raw, attempts=attempts)}

    @staticmethod
    def _read_idea(path):
        card = read(path / "decision.json")
        require_design_source(card, path)
        if (
            fingerprint(card) != read(path / "brief.json")["digest"]
            or card["kind"] != "idea"
            or card["state"] != "concept"
        ):
            raise Notice("草案记录不完整，请检查原始文件。")
        return card

    @staticmethod
    def _verified_outline(raw):
        # Always check cached and saved versions before reusing a plan.
        require_design_source(raw)
        card = dict(raw)
        assignments = card.pop("io_labels", None)
        io_record = card.pop("io_record", None)
        if assignments is not None and not io_record:
            raise Notice("按键用途缺少接线依据。")
        record = card.pop("part_record", None)
        recipe = card.pop("wiring_recipe", None)
        if recipe is not None and record is None:
            raise Notice("接线缺少器件依据。")
        try:
            verified = architecture.outline(
                card["description"],
                card["provider"],
                card["architecture"]["plan"],
                direct=False,
            )
            if verified and "hardware" in card:
                verified["hardware"] = hardware_design.validate(
                    card["description"], card["hardware"], policy=False
                )
            # Old saved outlines used a six-name summary. Accept only an exact
            # legacy match, and retain its digest for attached lookup receipts.
            if verified and fingerprint(verified) != fingerprint(card):
                names = verified["brief"]["blocks"]
                if len(names) > 6 and len(names) <= 8:
                    verified["brief"]["blocks"] = names[:6]
            if not verified or fingerprint(verified) != fingerprint(card):
                raise Notice("系统方案记录不一致。")
            if io_record is not None:
                if record is not None:
                    raise ValueError("不能混用器件记录。")
                verified["io_trial"] = io_trial.restore(verified, io_record)
                if assignments is not None:
                    verified["io_trial"]["assignments"] = io_sheet.labels_for(
                        verified["io_trial"], assignments
                    )
            elif (
                record is None
                and not external_parts.requires_layout(card["description"])
                and (candidate := io_trial.offer(verified))
            ):
                verified["io_trial"] = candidate
            if record is not None:
                verified["parts"] = parts.restore(verified, record)
                if "path" in record:
                    w, gaps = measurement.trial(
                        verified, verified["parts"], record["path"]
                    )
                    verified["parts"]["gaps"] = gaps
                    if bool(w) != (recipe is not None):
                        raise ValueError("接线记录不完整。")
                if recipe is not None:
                    verified["wiring"] = fragment.restore(
                        verified["parts"], record, recipe
                    )
                    measurement.check_scope(verified, verified["wiring"])
                    if "path" in record and (
                        link := io_trial.bus_link(verified["wiring"])
                    ):
                        verified["bus_link"] = link
            verified["measurement"] = measurement.options(verified)
        except (ValueError, TypeError, KeyError, AttributeError):
            raise Notice("器件记录与系统方案不符，请重新查库。") from None
        return verified

    def plan_wiring(self, source, settings):
        if not isinstance(source, str):
            raise Notice("请重新打开带器件记录的方案。")
        if saved_outline(source):
            raw = self._read_idea(self.resolve(source))
        else:
            with self.lock:
                raw = self.concepts.get(source)
        if not raw or not raw.get("part_record") or not raw.get("architecture"):
            raise Notice("请先查库，再选择要接线的器件。")
        card = self._verified_outline(raw)
        require_alignment(card)
        report = card["parts"]
        recipe = {
            "schema": fragment.SCHEMA,
            "owner": fingerprint(raw["part_record"]),
            "settings": settings,
        }
        try:
            result = fragment.restore(report, raw["part_record"], recipe)
            measurement.check_scope(card, result)
        except (ValueError, TypeError, KeyError, AttributeError):
            raise Notice(
                "调整不能删改已选测量点、供电或读数方式。请重新比较接法，或另外手动查库。"
                if "path" in report
                else "无法匹配器件、脚名或试算条件。请核对数值和器件，旧记录需要重新查库。"
            ) from None
        key = self._remember({**raw, "wiring_recipe": recipe})
        update = {"wiring": result, "save_key": key}
        if "path" in report:
            update["bus_link"] = io_trial.bus_link(result)
        return update

    def _connection_issue(self, source, provider, reason):
        with self.lock:
            history = self.selection_history.get(source)
            if history and history[-1]["provider"] == provider:
                self.selection_history[source] = (
                    *history[:-1],
                    {**history[-1], "failure": reason},
                )
        return InvalidDesign(reason + "已保留需求，未创建工程。")

    @design_action
    def prepare_system(self, source):
        """The browser can only reference a server-produced design in this session."""
        if not isinstance(source, str):
            raise Notice("请先完成整机接线。")
        with self.lock:
            raw = self.concepts.get(source)
            design = self.system_records.get(source)
        if not raw or not design:
            raise Notice("没有可复核的整机接线，未创建工程。")
        verified = self._verified_outline(raw)
        require_alignment(verified)
        if design["description"] != verified["description"] or design[
            "hardware"
        ] != verified.get("hardware"):
            raise Notice("整机方案与已核对需求不一致。")
        try:
            result = self.prepare_system_study(design, context=raw)
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            RuntimeError,
            OSError,
        ) as exc:
            detail = str(exc) if type(exc) is ValueError else "原生工程或器件证据不足。"
            raise Notice("整机复核未通过，已保留底稿，未绘图。" + detail) from None
        result.pop("proposal")
        return result

    @design_action
    def prepare_system_study(self, design, *, context=None):
        """Internal compiler only. start(ticket) remains explicit."""
        from . import electrical, system_study, unused_pins

        if 2 not in board_layers.options(design["description"]):
            raise ValueError("整机专用布局只支持双层。请按指定层数使用通用逐脚设计。")
        if not modes.permitted("draw") or not modes.permitted("parts") or not has_eda():
            raise Notice("本机绘图不可用。")

        def lookup(model):
            with writer(self.projects):
                snapshot = parts.lookup(
                    self.projects.parent / "part-lookups", [{"mpn": model}], system=True
                )
            parts.validate_snapshot(snapshot, 1)
            return parts.inspect(snapshot["rows"][0], model, {}, system=True)

        spec = system_study.proposal(design, lookup)
        outputs = modes.outputs()
        if outputs["case"]:
            spec["case_guide_version"] = optional_outputs.case_guide.VERSION
        # The reviewed actions belong to the design. In particular, a lamp paired
        # to a button affects the PCB and lid even if no executable is requested.
        keep_intent = design.get("model_review_version", 1) >= 5
        if (keep_intent or outputs["firmware"]) and design.get("program"):
            spec["interaction"] = {
                "states": deepcopy(design["program"]),
                "description": design["description"],
                "timing_checks": 2,
                "event_checks": 1,
            }
        if (keep_intent or outputs["firmware"]) and design.get("voices"):
            spec["voices"] = deepcopy(design["voices"])
        if keep_intent and (design.get("review_inputs") or [{}])[-1].get(
            "event_checks"
        ):
            pairs = review_readback.lamp_assignment(design, spec)
            if pairs:
                spec["lamp_pairs"] = pairs
        firmware = system_firmware.preview(spec) if outputs["firmware"] else None
        if firmware:
            system_firmware.require_requested_actions(spec, firmware)
            if firmware.get("lamp_pairs"):
                spec["lamp_pairs"] = dict(firmware["lamp_pairs"])
        if firmware and firmware["scope"] in ("controls", "input_diagnostic", "sound"):
            idle = unused_pins.idle_inputs(spec["items"])
            if idle:
                spec["idle_inputs"] = True
                spec["open_rules"].update(idle)
        if keep_intent:
            review_readback.check_intent(design, spec)
        supply = electrical.supply_capacity(spec["items"])
        board = native_design.compose(spec)
        card = {
            "kind": "study",
            "spec": spec,
            "description": design["description"],
            "outputs": outputs,
            **({"context": context, "system_record": design} if context else {}),
        }
        return self._system_ticket(card, board, supply, firmware)

    def _system_ticket(self, card, board, supply, firmware=None):
        from . import pcb_request

        ticket = secrets.token_urlsafe(24)
        spec = card["spec"]

        self._store_preview(ticket, deepcopy(card))
        return {
            "ticket": ticket,
            "proposal": spec,
            "title": spec["title"],
            "type": spec["type"],
            "parts": len(board["parts"]),
            "pages": len(board["pages"]),
            "live_unavailable": SYSTEM_DRAWING_NOTICE,
            "notes": native_design.notes(spec),
            "connections": [
                f"{p['ref']} · {p['mpn']}："
                + "，".join(n + "→" + net for n, net in p["pins"].items() if net)
                for p in spec["items"]
            ],
            "outputs": card["outputs"],
            **({"firmware": firmware} if firmware else {}),
            "supply": supply,
            "implementation_gaps": spec["electrical_review"]["implementation_gaps"],
            "control_panel": spec.get("control_panel"),
            "corrected_notes": list(
                dict.fromkeys(
                    line
                    for row in spec["electrical_review"]["note_conflicts"]
                    for line in row["actual"]
                )
            ),
            "board_mm": board["board_mm"],
            **(
                {
                    "pcb_request": pcb_request.describe(spec["pcb_request"]),
                    "nominal_mm": board["nominal_mm"],
                }
                if "pcb_request" in spec
                else {}
            ),
            "pcb_files_available": bool(
                card.get("context")
                and card.get("system_record", {}).get("model_reviews")
            ),
            "order_ready": False,
        }

    @design_action
    def prepare_pcb_revision(self, name, expected_version, words):
        """Allow only a full dimensional change to a known, closed local board."""
        from . import electrical

        path = self.resolve(name)
        if not modes.permitted("draw") or not modes.permitted("parts") or not has_eda():
            raise Notice("请先启用查库和绘图，并检查本机嘉立创 EDA。")
        if any(modes.outputs().values()):
            raise Notice(
                "改板目前只生成 PCB 资料。请先在实验性功能中核对外壳和固件选项，原选项未改变。"
            )
        try:
            pcb_revision.edit(words)
            card, before, board = pcb_revision.branch(path, expected_version, words)
            verified = self._verified_outline(card["context"])
            require_alignment(verified)
            if (
                verified["description"] != card["description"]
                or verified.get("hardware") != card["system_record"]["hardware"]
            ):
                raise Notice("原始需求或硬件选择与所选版本不符。")
            result = self._system_ticket(
                card, board, electrical.supply_capacity(card["spec"]["items"])
            )
            result.pop("proposal")
            result["pcb_revision"] = {
                **pcb_revision.progress(card),
                "before_mm": before["board_mm"],
                "before_nominal_mm": before["nominal_mm"],
                "source": name,
                "version": expected_version,
                "text": words,
            }
            return result
        except optional_outputs.ERRORS as exc:
            detail = (
                str(exc)
                if isinstance(exc, ValueError)
                else "请先核对原版资料包和检查记录。"
            )
            raise Notice("改板预览未通过，未绘图。" + detail) from None

    @design_action
    def prepare_study(self, source, provider=None, controls=False):
        """One new editable project. Reconstruct all inputs from verified local evidence."""
        if not isinstance(source, str) or not has_eda():
            raise Notice("请先连接嘉立创 EDA 专业版。")
        if saved_outline(source) and source.startswith("idea-"):
            raw = self._read_idea(self.resolve(source))
        else:
            with self.lock:
                raw = self.concepts.get(source)
        if (
            not raw
            or not raw.get("architecture")
            or any(k in raw for k in ("io_record", "wiring_recipe"))
        ):
            raise Notice("请重新打开设计草案。")
        verified = self._verified_outline(raw)
        require_alignment(verified)
        layers = board_layers.requested(verified["description"])
        if layers == board_layers.UNRESOLVED:
            raise Notice("请先明确 PCB 铜层数，再重新预览。")
        if board_layers.needs_multilayer(verified["description"]) and (
            not provider or controls
        ):
            raise Notice("多层板需根据查库结果和实际接线生成。请先选型并核对整板连接。")
        spec = study_for(verified)
        if not spec:
            raise Notice("请确认原需求或查库结果后再生成。")
        if type(controls) is not bool or (controls and provider is not None):
            raise Notice("请单独确认输入电路预览。")
        if controls:
            if not modes.permitted("parts") or not modes.permitted("draw"):
                raise Notice("当前模式未启用查库或绘图。")
            option = input_roles.offer(
                verified["description"], verified.get("parts", {}).get("results", [])
            )
            if not option or spec["type"] != "placement":
                raise Notice("请先核对模组、按键和旋钮数量。")
            try:
                specs = input_roles.selection_specs(option)
                check_fixed_selection(mpn for _, mpn in specs)
                items = [{"mpn": code} for code, _ in specs]
                with writer(self.projects):
                    snapshot = parts.lookup(
                        self.projects.parent / "part-lookups", items
                    )
                spec = input_roles.compile_inputs(option, snapshot)
            except (
                OSError,
                RuntimeError,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
            ):
                raise Notice(
                    "未能核对实体输入器件的型号、封装、标称值或脚号。已停止，未创建工程。"
                ) from None
        if provider is not None:
            if (
                not isinstance(provider, str)
                or not provider
                or spec["type"] != "placement"
            ):
                raise Notice("请先确认候选器件并选择模型。")
            rows = verified["parts"]["results"]
            option = input_roles.offer(verified["description"], rows)
            if problem := input_roles.gap(option, rows):
                raise self._connection_issue(source, provider, problem)
            try:
                with self._connection(provider), providers.time_budget(provider, 80):
                    spec = design_agent.design(
                        verified["description"],
                        verified["parts"]["results"],
                        provider,
                        **(
                            {"hardware": verified["hardware"]}
                            if "hardware" in verified
                            else {}
                        ),
                    )
            except providers.ProviderError as exc:
                if providers.recoverable_output(exc):
                    raise self._connection_issue(
                        source, provider, "接线结构不完整，简化接口描述并保留真实脚号。"
                    ) from None
                raise Notice(
                    PROVIDER_NOTICES.get(exc.reason, "未取得接线建议。")
                    + " 已保留原方案和器件。"
                ) from None
            except input_roles.InputMismatch as exc:
                raise self._connection_issue(source, provider, str(exc)) from None
            except ValueError as exc:
                reason = design_agent.diagnosis(exc)
                missing = [
                    r["mpn"]
                    for r in verified["parts"]["results"]
                    if not design_agent.inventory([r])
                ]
                if missing:
                    reason += "查库未确认可用：" + "、".join(missing) + "。"
                raise self._connection_issue(source, provider, reason) from None
        choice = spec.get("layer_choice")
        if choice:
            if choice["count"] not in board_layers.options(verified["description"]):
                raise Notice("模型层数与需求冲突，未提交绘图。")
            layers = choice["count"]
        if layers in board_layers.MULTILAYER:
            if spec["type"] != "graph":
                raise Notice("当前电路不能按指定层数生成，未提交绘图。")
            spec = {**spec, "copper_layers": layers}
        try:
            proposal = native_design.compose(spec)
        except layout_rules.LayoutError as exc:
            if provider is not None:
                raise self._connection_issue(source, provider, str(exc)) from None
            raise Notice(str(exc)) from None
        card = {
            "kind": "study",
            "description": verified["description"],
            "spec": spec,
            "context": raw,
            **({"input_lookup": snapshot} if controls else {}),
        }
        return self._study_preview(card, proposal)

    @design_action
    def adjust_study(self, name, expected_version, text, work_mode=modes.TUNE):
        if work_mode != modes.TUNE or not modes.permitted("draw") or not has_eda():
            raise Notice("请在微调模式下启用绘图并连接嘉立创 EDA。")
        if not isinstance(name, str) or not name.startswith("study-"):
            raise Notice("请打开已核对的 PCB 初版。")
        path = self.resolve(name)
        try:
            card = board_edit.revision(path, expected_version, text)
            proposal = native_design.compose(card["spec"])
        except layout_rules.LayoutError as exc:
            raise Notice(str(exc)) from None
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            OverflowError,
        ):
            raise Notice(
                "原版、摆位或回读记录有变化，无法应用。请重新打开完整工程。"
            ) from None
        return self._study_preview(card, proposal, path)

    def _study_preview(self, card, proposal, source=None):
        spec = card["spec"]
        choice = spec.get("layer_choice")
        ticket = secrets.token_urlsafe(24)
        self._store_preview(ticket, card, source)
        return {
            "ticket": ticket,
            **native_design.test_project_status(card),
            **({"edit": card["edit"]} if card.get("edit") else {}),
            "title": spec["title"],
            "type": spec["type"],
            "pending_pins": native_design.open_pins(spec)
            if spec["type"] == "graph" and not proposal.get("declaredNC")
            else [],
            "connections": [
                f"{p['ref']} · {p['mpn']}："
                + "，".join(n + "→" + net for n, net in p["pins"].items() if net)
                for p in spec.get("items", [])
                if "pins" in p
            ],
            "parts": len(proposal["parts"]),
            "pages": len(proposal["pages"]),
            "board_mm": proposal["board_mm"],
            **(
                {
                    "layers": choice["count"],
                    "suggested_layers": choice["source"] == "model",
                    "layer_reason": choice["reason"],
                }
                if choice
                else {}
            ),
            "notes": native_design.notes(spec, include_layer_choice=False),
            "usage": design_agent.usage(spec),
            "off_target": any(
                nominal.outside_tolerance(x) for x in spec.get("calculations", [])
            ),
        }

    @design_action
    def prepare_interface(self, source):
        """Prepare a manually approved standalone stage; never approve the system."""
        if not isinstance(source, str) or not has_eda():
            raise Notice("请打开设计草案并检查嘉立创 EDA 专业版 CLI。")
        if saved_outline(source) and source.startswith("idea-"):
            raw = self._read_idea(self.resolve(source))
        else:
            with self.lock:
                raw = self.concepts.get(source)
        if (
            not raw
            or not raw.get("architecture")
            or any(k in raw for k in ("wiring_recipe", "io_record"))
            or (
                "part_record" in raw
                and (
                    not isinstance(raw["part_record"], dict)
                    or "path" in raw["part_record"]
                )
            )
        ):
            raise Notice("请打开未改动的需求草案，当前接线不会被替换。")
        # A plain candidate lookup is evidence for the parent, not a competing
        # design. Validate and retain it in the signed context, never as a BOM.
        verified = self._verified_outline(raw)
        require_alignment(verified)
        text = verified["description"]
        spec = signal_bank.offer(text)
        if not spec:
            raise Notice("没有明确的独立输入信号，未创建工程。")
        card = modules.card_for(text, "interface", spec, context=raw)
        ticket = secrets.token_urlsafe(24)
        self._store_preview(ticket, card)
        return {"ticket": ticket, "proposal": card["proposal"]}

    def resume_idea(self, name, expected_version):
        """Resume the reviewed system independently of its partial board, with no LLM."""
        if isinstance(name, str) and name.startswith("study-"):
            path = self.resolve(name)
            if not expected_version:
                raise Notice("请先重开 PCB 初版。")
            result = self.result(name, expected_version)
            require_design_source(result, path)
            if not result.get("study"):
                raise Notice("请先重开 PCB 初版。")
            decision = read(path / "decision.json")
            raw = decision["context"]
            verified = self._verified_outline(raw)
            require_alignment(verified)
            # Reuse the original library evidence, never a drawing authorization.
            # prepare_system recompiles and checks it under the current settings.
            system = decision.get("system_record")
            if system and (
                system.get("description") != verified["description"]
                or system.get("hardware") != verified.get("hardware")
                or not system.get("devices")
            ):
                raise Notice("保存的整机底稿与原始需求不一致。")
            return {
                **verified,
                "alignment": alignment(verified),
                "delivery": delivery(verified),
                "save_key": self._remember(raw, system=system),
                **(
                    {
                        "system_design": system,
                        "message": "已恢复整机接线底稿。绘制新工程前会重新核对。",
                    }
                    if system
                    else {}
                ),
            }
        if not isinstance(name, str) or not name.startswith("interface-"):
            raise Notice("请从已核对的信号子板恢复整机草案。")
        path = self.resolve(name)
        require_design_source(path=path)
        status = modules.status(path)
        saved = read(path / "decision.json")
        require_design_source(saved)
        if (
            status["state"] != "review"
            or status["version"] != expected_version
            or not saved.get("context")
        ):
            raise Notice("工程或原始草案已变化，请先重新打开。")
        modules.validate(saved)
        raw = saved["context"]
        verified = self._verified_outline(raw)
        require_alignment(verified)
        return {
            **verified,
            "alignment": alignment(verified),
            "delivery": delivery(verified),
            "save_key": self._remember(raw),
        }

    @design_action
    def prepare_sheet(self, source, assignments=None):
        """No EDA action until a separate, expiring approval is consumed by start()."""
        if not isinstance(source, str) or not has_eda():
            raise Notice("请先安装嘉立创 EDA 专业版并选择已试算的草案。")
        if saved_outline(source):
            if source.startswith("sheet-") and not self.result(source).get(
                "active_sheet"
            ):
                raise Notice("原图已变化，请先核对已保存的版本。")
            raw = self._read_idea(self.resolve(source))
            if not source.startswith("idea-") and not (
                source.startswith("sheet-") and raw.get("io_record")
            ):
                raise Notice("请从已试算的草案开始。")
        else:
            with self.lock:
                raw = self.concepts.get(source)
        if not raw or not (raw.get("wiring_recipe") or raw.get("io_record")):
            raise Notice("请先试算接线。")
        card = self._verified_outline(raw)
        if any(isinstance(q, dict) for q in card["architecture"]["plan"]["questions"]):
            raise Notice("还有使用细节没定，请先逐项回答并重新核对接线。")
        require_alignment(card)
        io = card.get("io_trial") if raw.get("io_record") else None
        if not io and (assignments is not None or card["wiring"]["state"] != "review"):
            raise Notice("接线仍有冲突，请先调整。")
        try:
            if io:
                labels = io_sheet.labels_for(io, assignments)
                raw = {**raw, "io_labels": labels}
                io["assignments"] = labels
            design = active_sheet.compile_card(card)
        except ValueError as exc:
            raise Notice(
                str(exc)
                if io
                else "当前组合超出单页原理图的能力，请减少器件或分开绘制。"
            ) from None
        ticket = secrets.token_urlsafe(24)
        proposal = {
            "description": card["description"],
            "kind": "sheet",
            "approval": fingerprint(design),
            "original": raw,
        }
        self._store_preview(ticket, proposal)
        return {**active_sheet.summary(design), "ticket": ticket}

    @design_action
    def prepare_pads(self, source):
        if (
            not isinstance(source, str)
            or not source.startswith("sheet-")
            or not RUN.fullmatch(source)
        ):
            raise Notice("请从已重开核对的局部原理图开始。")
        if not has_eda():
            raise Notice("请先配置嘉立创 EDA 专业版 CLI。")
        path = self.resolve(source)
        try:
            raw = self._read_idea(path)
            outline = self._verified_outline(raw)
            require_alignment(outline)
            brief = {
                "digest": fingerprint(raw),
                "source": source,
                "approval": read(path / "brief.json")["approval"],
            }
            plan = pcb_import.proposal(path / "core", outline, brief)
        except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError):
            raise Notice(
                "原版已变化、存在警告或封装暂不支持。请核对原始版本，未开始导入。"
            ) from None
        ticket = secrets.token_urlsafe(24)
        brief["pad_approval"] = plan.pop("approval")
        card = {"kind": "pads", "description": raw["description"], "brief": brief}
        self._store_preview(ticket, card)
        return {**plan, "ticket": ticket}

    def board_study(self, source, options, approval=None):
        """Preview a footprint-based study or save the exact preview, never the board."""
        if not isinstance(source, str) or not source.startswith("pads-"):
            raise Notice("请先打开已核对的 PCB 副本。")
        path = self.resolve(source)
        require_design_source(path=path)
        try:
            with writer(self.projects) if approval is not None else nullcontext():
                card = self._sheet_result(path, source)
                if not card.get("pad_review") or not card.get("io_trial"):
                    raise Notice("原版未通过复核或不支持此预排，未保存。")
                record = board_intent.study(path, card, options)
                digest = fingerprint(record)
                if approval is not None:
                    if approval != digest:
                        raise Notice("尺寸、选项或原件已改变，请重新预览。")
                    board_intent.store(path, record)
                return {
                    "study": record,
                    "approval": digest,
                    "saved": approval is not None,
                }
        except ValueError as exc:
            raise Notice(str(exc)) from None
        except (OSError, TypeError, KeyError, IndexError, AttributeError):
            raise Notice("无法读取封装或保存预排记录，请核对路径和源工程。") from None

    def review_board(self, source, plan_id, answers, approval=None):
        """Recheck the source on preview and on explicit confirmation."""
        if not isinstance(source, str) or not source.startswith("pads-"):
            raise Notice("请从已保存的 PCB 预排开始。")
        path = self.resolve(source)
        require_design_source(path=path)
        try:
            with writer(self.projects) if approval is not None else nullcontext():
                card = self._sheet_result(path, source)
                sheet = card.get("active_sheet", {})
                if (
                    not card.get("board_plans")
                    or sheet.get("state") != "review"
                    or sheet.get("errors")
                ):
                    raise Notice("原工程未通过复核，请重新检查图纸与焊盘。")
                record = board_review.review(card, plan_id, answers)
                digest = fingerprint(record)
                if approval is not None:
                    if approval != digest:
                        raise Notice("原工程、预排或条件已变化，请重新核对。")
                    board_intent.store_record(board_review.directory(path), record)
                return {
                    "review": record,
                    "approval": digest,
                    "saved": approval is not None,
                }
        except ValueError as exc:
            raise Notice(str(exc)) from None
        except (OSError, KeyError, TypeError, IndexError, AttributeError):
            raise Notice("无法核对，请检查预排和控制板资料。") from None

    @design_action
    def prepare_layout(self, source, review_id):
        if (
            not isinstance(source, str)
            or not source.startswith("pads-")
            or not RUN.fullmatch(source)
        ):
            raise Notice("请从已核对安装条件的焊盘副本开始。")
        if not has_eda():
            raise Notice("请先配置嘉立创 EDA 专业版 CLI。")
        path = self.resolve(source)
        require_design_source(path=path)
        try:
            original = self._sheet_result(path, source)
            plan = placement.proposal(path, original, review_id)
        except ValueError as exc:
            raise Notice(str(exc)) from None
        except (
            OSError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
            StopIteration,
        ):
            raise Notice("无法复核预排和图纸。") from None
        ticket = secrets.token_urlsafe(24)
        record = {
            "kind": "layout",
            "description": original["description"],
            "source": source,
            "review_id": review_id,
            "approval": plan["approval"],
        }
        self._store_preview(ticket, record)
        return {
            "ticket": ticket,
            "choices": plan["plan"]["choices"],
            "holes": plan["layout"]["holes"],
            "order": plan["review"]["mechanical"]["order"],
            "missing": plan["review"]["missing"],
            "parts": len(plan["layout"]["boxes"]),
        }

    def _layout_plan(self, path, record):
        require_design_source(record, path)
        if (
            path.resolve() != path
            or record.get("kind") != "layout"
            or path.name != record["source"]
            or not path.name.startswith("pads-")
            or not RUN.fullmatch(path.name)
        ):
            raise Notice("布局依据异常。")
        source = self._sheet_result(path, path.name)
        plan = placement.proposal(path, source, record["review_id"])
        if (
            plan["approval"] != record["approval"]
            or source["description"] != record["description"]
        ):
            raise Notice("布局确认已失效，原版或安装条件已变化。")
        return plan, source

    def _place(self, path, record, update):
        source = self.resolve(record["source"])
        try:
            plan, _ = self._layout_plan(source, record)
            path.mkdir(exist_ok=False)
            write(path / "decision.json", record)
            base = placement.snapshot(path, source, plan)
            plan, _ = self._layout_plan(base, record)
        except (
            OSError,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            StopIteration,
            AttributeError,
        ):
            raise Notice("原版或预排已变化，已停止，未写入 EDA。") from None
        placement.create(
            path,
            base,
            plan,
            lambda stage, message: update(
                {"state": "building", "stage": stage, "message": message}
            ),
        )
        return {"state": "review", "message": "布局已重开核对，尚未布线，不能下单。"}

    def _route_plan(self, parent):
        if (
            not parent.name.startswith("layout-")
            or not RUN.fullmatch(parent.name)
            or parent.resolve() != parent
        ):
            raise Notice("请指定已核对的独立布局。")
        record = read(parent / "decision.json")
        require_design_source(record, parent)
        if not isinstance(record["source"], str) or not RUN.fullmatch(record["source"]):
            raise Notice("布局依据无效。")
        base = parent / "basis" / record["source"]
        layout, card = self._layout_plan(base, record)
        return base, card, io_route.proposal(parent, base, layout)

    @design_action
    def prepare_route(self, source):
        if (
            not isinstance(source, str)
            or not source.startswith("layout-")
            or not RUN.fullmatch(source)
        ):
            raise Notice("请从已核对的布局副本开始。")
        if not has_eda():
            raise Notice("请先配置嘉立创 EDA 专业版 CLI。")
        try:
            _, card, plan = self._route_plan(self.resolve(source))
        except ValueError as exc:
            raise Notice(str(exc)) from None
        except (
            OSError,
            KeyError,
            TypeError,
            IndexError,
            AttributeError,
            StopIteration,
        ):
            raise Notice("无法回读布局，请检查原件。") from None
        record = {
            "kind": "route",
            "description": card["description"],
            "source": source,
            "approval": plan["approval"],
        }
        ticket = secrets.token_urlsafe(24)
        self._store_preview(ticket, record)
        return {
            "ticket": ticket,
            "segments": len(plan["paths"]["lines"]),
            "ratlines": plan["before"]["ratlines"],
            "missing": plan["before"]["missing"],
            "choices": plan["before"]["choices"],
        }

    def _route(self, path, record, update):
        try:
            source = self.resolve(record["source"])
            base, _, plan = self._route_plan(source)
            if plan["approval"] != record["approval"]:
                raise Notice("布线确认已过期。")
            path.mkdir(exist_ok=False)
            write(path / "decision.json", record)
            parent = io_route.snapshot(path, source, base, plan)
            base, _, plan = self._route_plan(parent)
            if plan["approval"] != record["approval"]:
                raise Notice("复制过程中布局发生变化。")
        except (
            ValueError,
            OSError,
            KeyError,
            TypeError,
            IndexError,
            AttributeError,
            StopIteration,
        ):
            raise Notice("布局或方案已变化，未启动布线。") from None
        try:
            io_route.create(path, parent, base, plan, update)
        except ValueError as exc:
            raise Notice("布线副本未通过核对：" + str(exc)) from None
        return {"state": "review", "message": "布线副本重开核对通过，仍需制造检查。"}

    def _verified_route(self, path, record):
        require_design_source(record, path)
        source = record["source"]
        if not isinstance(source, str) or not RUN.fullmatch(source):
            raise Notice("布线依据异常。")
        base, card, plan = self._route_plan(path / "layout" / source)
        if (
            record.get("kind") != "route"
            or plan["approval"] != record["approval"]
            or card["description"] != record["description"]
        ):
            raise Notice("布线依据变化。")
        return base, card, plan, io_route.restore(path, base, plan)

    @design_action
    def prepare_fab(self, source):
        path = self.resolve(source)
        if not source.startswith("route-") or not has_eda():
            raise Notice("请从已核对的布线副本开始，并配置嘉立创 EDA 专业版 CLI。")
        try:
            decision = read(path / "decision.json")
            _, _, _, report = self._verified_route(path, decision)
            record = fabrication.proposal(path, source, decision, report)
        except (
            ValueError,
            OSError,
            KeyError,
            IndexError,
            TypeError,
            StopIteration,
            AttributeError,
        ):
            raise Notice("原工程或布线记录未通过复核，不能导出。") from None
        ticket = secrets.token_urlsafe(24)
        self._store_preview(ticket, record)
        return {
            "ticket": ticket,
            "choices": report["choices"],
            "mounts": len(report["holes"]),
            "parts": report["parts"],
            "missing": report["missing"],
        }

    def _fab_basis(self, path, record):
        source = record["source"]
        if not source.startswith("route-") or not RUN.fullmatch(source):
            raise Notice("制造来源不符。")
        decision = read(path / "route-decision.json")
        base, card, _, report = self._verified_route(path, decision)
        if record != fabrication.proposal(path, source, decision, report):
            raise Notice("制造确认与当前布线不匹配。")
        return base, card, report

    def _fab(self, path, record, update):
        try:
            source = self.resolve(record["source"])
            decision = read(source / "decision.json")
            base, _, plan, report = self._verified_route(source, decision)
            if record != fabrication.proposal(source, source.name, decision, report):
                raise Notice("确认后布线或安装条件已变化，未启动导出。")
            path.mkdir(exist_ok=False)
            write(path / "decision.json", record)
            fabrication.snapshot(path, source, decision, base, plan)
            base, _, report = self._fab_basis(path, record)
        except (
            ValueError,
            OSError,
            KeyError,
            IndexError,
            TypeError,
            StopIteration,
            AttributeError,
        ):
            raise Notice("布线副本或确认条件发生变化，未启动制造导出。") from None
        try:
            fabrication.create(path, base, report, record, update)
            if not self._layout_result(path, path.name).get("fabrication"):
                raise Notice("制造记录未通过保存后复核，不能使用。")
        except ValueError as exc:
            raise Notice("制造文件未通过复核：" + str(exc)) from None
        except (
            OSError,
            KeyError,
            IndexError,
            TypeError,
            StopIteration,
            AttributeError,
            RuntimeError,
        ):
            raise Notice(
                "未能确认导出完成。请检查独立副本和嘉立创会话，勿重复提交。"
            ) from None
        return {
            "state": "review",
            "message": "制造文件一致，仍需确认安装、装配和板厂工艺。",
        }

    def _layout_result(self, path, name):
        try:
            record = read(path / "decision.json")
            if not isinstance(record["source"], str) or not RUN.fullmatch(
                record["source"]
            ):
                raise Notice("来源异常。")
            if name.startswith("fab-"):
                base, card, report = self._fab_basis(path, record)
                card["fabrication"] = fabrication.restore(path, base, report, record)
                try:
                    card["first_article"] = first_article.screen(path, card, report)
                except (
                    OSError,
                    ValueError,
                    KeyError,
                    IndexError,
                    TypeError,
                    AttributeError,
                    OverflowError,
                ):
                    card["first_article"] = {
                        "unavailable": True,
                        "production_ready": False,
                    }
            elif name.startswith("route-"):
                _, card, _, report = self._verified_route(path, record)
            else:
                base = path / "basis" / record["source"]
                plan, card = self._layout_plan(base, record)
                report = placement.restore(path, base, plan)
            png = path / "core/pcb.png"
            if png.is_file():
                data = png.read_bytes()
                if data.startswith(b"\x89PNG\r\n\x1a\n"):
                    report["image"] = "data:image/png;base64," + b64encode(data).decode(
                        "ascii"
                    )
            card.pop("board_plans", None)
            card.pop("pad_review", None)
            return {
                **card,
                "id": name,
                "placement": report,
                "message": "制造文件与布线一致，尚未通过板厂审核，不能下单。"
                if "fabrication" in card
                else "布线已核对，尚未完成制造检查，不能下单。"
                if report["routed"]
                else "布局已核对，尚未布线，不能下单。",
            }
        except (
            Notice,
            ValueError,
            OSError,
            KeyError,
            IndexError,
            TypeError,
            StopIteration,
            AttributeError,
        ):
            return {
                "id": name,
                "state": "failed",
                "kind": name.partition("-")[0],
                "message": (
                    "制造预检未通过或文件已变化，不能下单。请检查此版本目录，勿重复提交。"
                    if name.startswith("fab-")
                    else "PCB 副本或回读记录不完整，不能沿用。请检查目录，勿重复提交。"
                ),
            }

    def _import_pads(self, path, card, update):
        brief = card["brief"]
        src = self.resolve(brief["source"])
        raw = self._read_idea(src)
        if (
            fingerprint(raw) != brief["digest"]
            or read(src / "brief.json")["approval"] != brief["approval"]
        ):
            raise Notice("原版在确认后已变化，未执行导入。")
        outline = self._verified_outline(raw)
        try:
            plan = pcb_import.proposal(src / "core", outline, brief)
        except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError):
            raise Notice("无法复核原理图，已停止，未导入 PCB。") from None
        if plan["approval"] != brief["pad_approval"]:
            raise Notice("原版在确认后已变化，未执行导入。")
        path.mkdir(exist_ok=False)
        write(path / "decision.json", raw)
        write(path / "brief.json", brief)
        report = pcb_import.create(
            path,
            src / "core",
            outline,
            brief,
            lambda stage, message: update(
                {"state": "building", "stage": stage, "message": message}
            ),
        )
        return {
            "state": report["state"],
            "message": "焊盘和网络已核对，尚未布局。"
            if not report["errors"]
            else "导入核对不符，请检查副本。",
        }

    def _draw_sheet(self, path, card, update):
        raw = card["original"]
        outline = self._verified_outline(raw)
        path.mkdir(exist_ok=False)
        write(path / "decision.json", raw)
        write(
            path / "brief.json",
            {"digest": fingerprint(raw), "approval": card["approval"]},
        )
        report = active_sheet.create(
            path / "core",
            outline,
            card["approval"],
            lambda message: update(
                {"stage": "design", "state": "building", "message": message}
            ),
        )
        if report["errors"]:
            return {
                "state": "failed",
                "message": "回读不一致，请检查原理图和验收记录。",
            }
        return {"state": "review", "message": "原理图已重开核对，未生成 PCB。"}

    def _sheet_result(self, path, name):
        imported = name.startswith("pads-")
        extra = {}
        try:
            card = self._verified_outline(self._read_idea(path))
            brief = read(path / "brief.json")
            root = path / ("origin" if imported else "core")
            if imported:
                pads = pcb_import.restore(path, card, brief)
                if pads["errors"]:
                    ep = "、".join(
                        dict.fromkeys(str(e["object"]) for e in pads["errors"])
                    )
                    return {
                        "id": name,
                        "state": "failed",
                        "kind": "pads",
                        "message": f"焊盘核对不符：{ep}。请检查该版本的 core/review.json。",
                    }
                extra["pad_review"] = pads
                if card.get("io_trial"):
                    context = {**card, "pad_review": pads, "alignment": alignment(card)}
                    try:
                        extra["board_plans"] = board_intent.saved(path, context)
                    except (OSError, ValueError):
                        extra["board_plans"] = {"records": [], "rejected": 1}
                report = read(root / "review.json")
                if (
                    "board_plans" in extra
                    and report.get("state") == "review"
                    and not report["errors"]
                ):
                    board_review.attach(
                        path, {**context, "board_plans": extra["board_plans"]}
                    )
            else:
                report = active_sheet.restore(root, card, brief["approval"])
            png = (root / "schematic.png").read_bytes()
            if not png.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Invalid preview")
        except (
            OSError,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            AttributeError,
            Notice,
        ):
            return {
                "id": name,
                "state": "failed",
                "kind": "pads" if imported else "sheet",
                "message": "工程已变化、保存中断或回读不符。请打开目录检查工程与验收记录，勿重复提交。",
            }
        return {
            **card,
            "id": name,
            "alignment": alignment(card),
            "message": "副本焊盘与原理图已核对，尚未布局布线。"
            if imported
            else "原理图已重开核对，未导入 PCB。",
            **extra,
            "active_sheet": {
                **report,
                "image": "data:image/png;base64," + b64encode(png).decode("ascii"),
            },
        }

    def save_note(self, text):
        try:
            card = design_intent.note(text)
        except ValueError as err:
            raise Notice(str(err)) from None
        return self.save_brief(self._remember(card))

    def save_brief(self, save_key):
        with self.lock:
            card = (
                self.concepts.pop(save_key, None) if isinstance(save_key, str) else None
            )
            if card:
                self.selection_history.pop(save_key, None)
                self.choice_hints.pop(save_key, None)
            if not card or self.projects.resolve() != self.projects:
                raise Notice("请重新整理草案后保存。")
            name = datetime.now().strftime("idea-%Y%m%d-%H%M%S-") + secrets.token_hex(4)
            dest = self.projects / name
            dest.mkdir(exist_ok=False, parents=True)
            write(dest / "decision.json", card)
            write(dest / "brief.json", {"digest": fingerprint(card)})
            return {"id": name}

    def cancel_draw(self, ticket):
        # Preserve the preview but retire its single-use automatic authorization.
        with self.lock:
            if (
                not isinstance(ticket, str)
                or not ticket.startswith("auto.")
                or ticket not in self.drafts
            ):
                raise Notice("本次授权已失效，请重新预览。")
            replacement = secrets.token_urlsafe(24)
            self.drafts[replacement] = self.drafts.pop(ticket)
        return {"ticket": replacement}

    @design_action
    def start(self, ticket, automatic=False, live=False, *, pcb_files=False):
        if type(live) is not bool:
            raise Notice("请选择绘图窗口。")
        if not modes.permitted("draw"):
            raise Notice("当前模式未启用工程绘制，可在设置的工作模式中开启。")
        if (
            automatic
            and (self.follow_settings or modes.active.get()["base"] == "super")
            and not modes.permitted("auto")
        ):
            raise Notice("当前模式未启用自动绘制。")
        if type(automatic) is not bool or (
            automatic and not (isinstance(ticket, str) and ticket.startswith("auto."))
        ):
            raise Notice("这份方案没有本次自动绘图授权。")
        with self.lock:
            if self.job and self.job["state"] == "building":
                raise Notice("已有工程正在绘制，请等待检查完成。")
            if (
                self.confirming_received
                or (self.receiver.status()["last"] or {}).get("state") == "running"
            ):
                raise Notice("收到的 PCB 资料正在独立复验，请等待本次只读会话结束。")
            if not has_eda():
                raise Notice("请在「设置 → 本机工具」中搜索或选择嘉立创 EDA 专业版。")
            record = self.drafts.get(ticket) if isinstance(ticket, str) else None
            if not record or time.monotonic() - record[2] > (
                AUTO_TTL if automatic else MANUAL_TTL
            ):
                if record:
                    del self.drafts[ticket]
                raise Notice("这次确认已使用或过期，请在工程列表中检查，或重新预览。")
            if live and (
                record[0].get("spec", {}).get("connection_source") == "system"
                or "pcb_revision" in record[0]
            ):
                raise Notice(SYSTEM_DRAWING_NOTICE)
            del self.drafts[ticket]
            if record[0].get("edit") and (
                modes.active.get()["base"] != modes.TUNE or automatic
            ):
                raise Notice("请在微调模式下人工确认此改版。")
            if "pcb_revision" in record[0] and (automatic or pcb_files is not True):
                raise Notice("改板须明确确认重新生成工程和 PCB 评审资料。")
            if type(pcb_files) is not bool or (
                pcb_files
                and (
                    automatic
                    or record[0].get("kind") != "study"
                    or "outputs" not in record[0]
                    or not record[0].get("system_record", {}).get("model_reviews")
                    or record[0]["spec"].get("connection_source") != "system"
                )
            ):
                raise Notice("本次绘图确认不包含 PCB 资料导出。")
            if pcb_files:
                record[0]["pcb_files"] = True
            if "outputs" in record[0] and (
                record[0]["outputs"] != modes.outputs() or not modes.permitted("parts")
            ):
                raise Notice("生成选项或查库权限已变更，未绘图。请核对当前设置和预览。")
            if record[0].get("kind") == "product" and not product.adapter(
                record[0].get("hardware")
            ):
                raise Notice("此方案没有可用的整机执行器，未创建工程。")
            if self.projects.resolve() != self.projects:
                raise Notice("工程目录已更改，请检查原来的保存位置。")
            name = datetime.now().strftime(
                record[0].get("kind", "station") + "-%Y%m%d-%H%M%S-"
            ) + secrets.token_hex(4)
            self.job_started = time.monotonic()
            self.job = {
                "state": "building",
                "id": name,
                "stage": "validate",
                **native_design.test_project_status(record[0]),
                "description": record[0]["description"],
                **({"outputs": record[0]["outputs"]} if "outputs" in record[0] else {}),
                **({"pcb_files": True} if pcb_files else {}),
                **pcb_revision.progress(record[0]),
                "message": "正在核对确认的方案和原版。",
            }
            self.live = (
                collaboration.LiveDrawing(name)
                if live and record[0].get("kind") != "fab"
                else None
            )
            result = self._job_view()
            threading.Thread(
                target=copy_context().run,
                args=(self._generate, name, *record[:2]),
                daemon=False,
            ).start()
            return result

    def _generate(self, name, card, src):
        stage = None

        def update(data):
            nonlocal stage
            stage = data.get("stage", stage)
            with self.lock:
                self.job = {
                    "id": name,
                    "state": data["state"],
                    "stage": stage,
                    **native_design.test_project_status(card),
                    "description": card["description"],
                    **({"outputs": card["outputs"]} if "outputs" in card else {}),
                    **({"pcb_files": True} if card.get("pcb_files") else {}),
                    **pcb_revision.progress(card),
                    **{
                        key: data[key]
                        for key in (
                            "expected_sheets",
                            "expected_pads",
                            "expected_parts",
                        )
                        if data.get(key)
                    },
                    "message": data["message"],
                    **(
                        {"recovery_folder": True}
                        if live
                        and data["state"] in ("interrupted", "failed")
                        and (self.projects / name).is_dir()
                        and (self.projects / name).resolve() == self.projects / name
                        else {}
                    ),
                }

        live = self.live
        try:
            with writer(self.projects), live.bind() if live else nullcontext():
                if src is not None:
                    require_design_source(path=src)
                if card.get("kind") == "product":
                    try:
                        data = product.build(
                            self.projects / name, card, update, modes.permitted("step")
                        )
                    except ValueError:
                        # Neither raw model/CAD errors nor an uncertain write are
                        # actionable prompts. Retain the original request instead.
                        label = {
                            "lookup": "器件核对",
                            "design": "原生绘图",
                            "route": "布线",
                            "verify": "独立重开",
                            "audit": "整机装配核对",
                            "export": "制造文件核对",
                        }.get(stage, "整机方案核对")
                        data = {
                            "state": "interrupted" if stage else "failed",
                            "message": f"{label}未完成，已保留需求。本次未签发交付结果，也未重复提交。",
                        }
                elif card.get("kind") == "study":
                    if card.get("edit"):
                        try:
                            verified = board_edit.revision(
                                self.resolve(card["source"]["id"]),
                                card["source"]["version"],
                                card["edit"]["request"],
                            )
                            if src != self.resolve(card["source"]["id"]) or fingerprint(
                                verified
                            ) != fingerprint(card):
                                raise ValueError
                        except (
                            OSError,
                            ValueError,
                            KeyError,
                            TypeError,
                            AttributeError,
                            OverflowError,
                        ):
                            raise Notice(
                                "确认后原版或摆位记录已变化，已停止，未绘制副本。"
                            ) from None
                    path = self.projects / name
                    if revision := card.get("pcb_revision"):
                        original = self.resolve(revision["steps"][-1]["source"])
                        try:
                            pcb_revision.verify_parent(original, card)
                        except optional_outputs.ERRORS:
                            raise Notice(
                                "原版或回执已变化，未创建新工程。请核对原始文件。"
                            ) from None
                    try:
                        data = native_design.build(path, card, update)
                    except optional_outputs.ERRORS:
                        if not (path / "pending-review.json").is_file():
                            raise
                        data = {
                            "state": "interrupted",
                            "message": "工程已保存并独立重开，本地复核未完成。保留了原始记录，打开工程时可继续核对，无需重新绘图。",
                        }
                    if data["state"] == "review" and "outputs" in card:
                        try:
                            optional_outputs.generate(path, card, update)
                        except optional_outputs.ERRORS:
                            data["message"] = (
                                "PCB 已重开。附加文件未完成，请查看工程核对结果。"
                            )
                        if card.get("pcb_files"):
                            update(
                                {
                                    "state": "building",
                                    "stage": "export",
                                    "message": "正在独立副本中核对制造资料，并与原生工程一起打包。",
                                }
                            )
                            try:
                                version = read(path / "study.json")["version"]
                                checked = system_preflight.run(
                                    path, version, progress=update
                                )
                                if (checked.get("package") or {}).get(
                                    "status"
                                ) == "verified":
                                    data["message"] += (
                                        " PCB 评审资料包已核对，暂勿下单。"
                                    )
                                else:
                                    data["message"] += " 未签发资料包，请查看预审记录。"
                            except ResourceTimeout as exc:
                                data["message"] += " " + str(exc)
                            except (WriterBusy, *optional_outputs.ERRORS):
                                data["message"] += (
                                    " PCB 资料导出未完成，保留原版与过程记录。"
                                )
                elif card.get("kind") == "fab":
                    data = self._fab(self.projects / name, card, update)
                elif card.get("kind") == "route":
                    data = self._route(self.projects / name, card, update)
                elif card.get("kind") == "layout":
                    data = self._place(self.projects / name, card, update)
                elif card.get("kind") == "pads":
                    data = self._import_pads(self.projects / name, card, update)
                elif card.get("kind") == "sheet":
                    data = self._draw_sheet(self.projects / name, card, update)
                else:
                    generate = (
                        modules.create
                        if card.get("kind") in modules.TITLES
                        else station.create
                    )
                    data = generate(
                        self.projects / name,
                        card,
                        approval=card["approval"],
                        base=src,
                        progress=update,
                    )
        except (ResourceTimeout, IncompleteTemplate) as e:
            data = {"state": "interrupted", "message": str(e)}
        except collaboration.Handoff:
            data = {
                "state": "interrupted",
                "message": (live.reason if live and live.disconnected else "")
                + (
                    "已停止绘图，LCEDA 窗口交给你。请自行保存需要的编辑。本次未签发复核结果。"
                    if live and live.opened
                    else "已停止，未继续绘图。"
                ),
            }
        except (Notice, layout_rules.LayoutError, WriterBusy) as e:
            data = {"state": "failed", "message": str(e)}
        except Exception:  # noqa: BLE001 - a native save can still be pending
            data = {
                "state": "interrupted",
                "message": (
                    interrupted_drawing(self.projects / name)
                    if card.get("kind") == "study" and stage in ("design", "route")
                    else None
                )
                or "无法确认是否保存。请检查原版和工程目录，不要重复提交。",
            }
        if live:
            live.finish(data["state"] == "review")
        update(data)

    def _job_view(self):
        return (
            {**self.job, "live": self.live.status(touch=True)}
            if self.live
            else self.job
        )

    def drawing_control(self, name, revision, action):
        with self.lock:
            if (
                not self.live
                or self.live.job != name
                or self.job["state"] != "building"
            ):
                raise Notice("当前没有可接管的绘图窗口。")
            try:
                return self.live.command(revision, action)
            except ValueError as exc:
                raise Notice(str(exc)) from None

    @design_action
    def drawing_question(self, name, text, provider):
        """Advisory only. No tickets, project records, files or tool calls."""
        with self.lock:
            if (
                not self.live
                or self.live.job != name
                or self.job["state"] != "building"
            ):
                raise Notice("本次绘图已经结束。")
            live = self.live
            stage = self.job["stage"]
        if (
            not isinstance(text, str)
            or not text.strip()
            or not isinstance(provider, str)
            or not provider
        ):
            raise Notice("请选择模型并填写问题。")
        try:
            check_private_input(text)
        except ValueError as exc:
            raise Notice(str(exc)) from None

        def parse(data):
            if (
                not isinstance(data, dict)
                or set(data) != {"answer"}
                or not isinstance(data["answer"], str)
                or not data["answer"].strip()
            ):
                raise ValueError("无效回答。")
            return data["answer"].strip()

        if not live.asking.acquire(blocking=False):
            raise Notice("请等待上一条回答。")
        try:
            with self._connection(provider), providers.time_budget(provider, 45):
                answer, _ = providers.request(
                    provider,
                    {
                        "question": text.strip(),
                        "stage": stage,
                        "phase": live.status()["phase"],
                    },
                    providers.credential(provider),
                    prompt=(
                        "你是 ALECE 的绘图问答助手。只能解释和建议，无权操作 LCEDA、批准或修改设计。"
                        "你只看到问题和当前绘图阶段，不能假装已读工程、做了修改或通过了复核。"
                        "drawing 时提示先点接管，等待暂停。paused 时用户已接管，不必再点接管，完成后点读取改动。"
                        "review 时提示核对改动，只有界面提供继续按钮时才可确认继续。ready 时可选择关闭窗口并复核或保留窗口。"
                        '用提问者的语言简短回答，输出 JSON 对象 {"answer":"回答"}。'
                    ),
                    parse=parse,
                    schema={
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["answer"],
                        "properties": {"answer": {"type": "string"}},
                    },
                    name="drawing_question",
                )
        except providers.ProviderError as exc:
            raise Notice(
                PROVIDER_NOTICES.get(exc.reason, "未取得回答，绘图状态不变。")
            ) from None
        finally:
            live.asking.release()
        return {"answer": answer}

    def progress(self, name):
        with self.lock:
            # A completed fabrication job may have been edited between polls.
            if (
                self.job
                and self.job["id"] == name
                and (
                    self.job["state"] != "review"
                    or not name.startswith(("fab-", "product-"))
                )
            ):
                if self.job["state"] != "building" or self.job_started is None:
                    return self._job_view()
                current = dict(self._job_view())
                current["elapsed_seconds"] = max(
                    0, int(time.monotonic() - self.job_started)
                )
                if current.get("expected_sheets") and current["stage"] == "design":
                    current.update(
                        sheet_progress(
                            self.projects / name / "core",
                            current["expected_sheets"],
                            current.get("expected_parts"),
                        )
                    )
                return current
        path = self.resolve(name)
        if name.startswith("product-"):
            result = self.result(name)
            return {
                "id": name,
                **native_design.test_project_status(result),
                "state": "review" if result.get("audit") else "failed",
                "message": result["message"],
            }
        if name.startswith("study-"):
            result = self.result(name)
            return {
                "id": name,
                **native_design.test_project_status(result),
                "state": "review" if result.get("study") else "failed",
                "message": result.get("message", "已重开 PCB 初版。"),
            }
        if name.startswith(("sheet-", "pads-", "layout-", "route-", "fab-")):
            result = (
                self._layout_result(path, name)
                if name.startswith(("layout-", "route-", "fab-"))
                else self._sheet_result(path, name)
            )
            return {
                "id": name,
                "state": "review" if result.get("active_sheet") else "failed",
                "message": result.get(
                    "message",
                    "焊盘已重开核对。"
                    if result.get("pad_review")
                    else "原理图已重开核对。",
                ),
            }
        data = (
            modules.status(path)
            if name.partition("-")[0] in modules.TITLES
            else station.status(path)
        )
        return {"id": name, "state": data["state"], "message": data["message"]}

    def _origin(self, name, source):
        # Timestamps and labels are not lineage. A receipt is a cheap filter only.
        if not self.projects.is_dir():
            return None, None
        for entry in self.projects.iterdir():
            candidate = entry.name
            if not RUN.fullmatch(candidate):
                continue
            if candidate == name:
                continue
            try:
                path = self.resolve(candidate)
                if native_design.is_test_project(path=path):
                    continue
                if read(path / "complete.json")["core"] != source["manifest"]:
                    continue
                prior = station.status(path)
                if (
                    prior["state"] == "review"
                    and prior["version"] == source["manifest"]
                    and prior["proposal"]["features"] == source["features"]
                ):
                    return candidate, path
            except (Notice, OSError, ValueError, KeyError, TypeError):
                continue
        return None, None

    def inspect_pcb(self, name=None, raw=None, custom=None, candidate=False):
        # No arbitrary filesystem paths. Imports are in-memory text, existing
        # versions must pass their normal integrity gate before board inspection.
        if type(candidate) is not bool or (name is None) == (raw is None):
            raise Notice("请指定一个 PCB 版本或文件。")
        if custom is not None and (
            not isinstance(custom, str) or len(custom.encode()) > pcb_review.MAX_RULES
        ):
            raise Notice("规则文件超过 512 KB。")
        if raw is not None and not isinstance(raw, str):
            raise Notice("请选择文本格式的板文件。")
        try:
            rules = pcb_review.parse(custom) if custom else {}
            if name is not None:
                card = self.result(name)
                if card.get("state") not in ("review", "concept") or not (
                    card.get("board")
                    or card.get("pad_review")
                    or card.get("placement")
                    or "proposal" in card
                ):
                    raise Notice("此版本暂无可核对的 PCB，请选择已回读的工程。")
                return pcb_review.review_project(
                    self.resolve(name) / "core", rules, candidate=candidate, name=name
                )
            return pcb_review.review(raw.encode(), rules, candidate=candidate)
        except (
            UnicodeError,
            json.JSONDecodeError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
            RecursionError,
            OSError,
            OverflowError,
        ):
            raise Notice(
                "无法读取该 PCB 或规则。请核对格式、文件完整性及 UTF-8 编码。"
            ) from None
        except ValueError as exc:
            raise Notice(str(exc)) from None

    @design_action
    def recover_case(self, name, expected_version):
        path = self.resolve(name)
        if (
            not name.startswith("study-")
            or not isinstance(expected_version, str)
            or not modes.permitted("draw")
            or not has_eda()
            or not modes.outputs()["case"]
        ):
            raise Notice("请核对实验性功能中的外壳选项和嘉立创 EDA 设置。")
        with self.lock:
            if self.job and self.job["state"] == "building":
                raise Notice("请等待当前工程保存和检查完成。")
        with writer(self.projects):
            try:
                optional_outputs.recover_case(path, expected_version)
            except optional_outputs.ERRORS:
                raise Notice(
                    "未能补齐外壳。请核对版本和原有设置。PCB 和原始附加文件已保留。"
                ) from None
        return self.result(name, expected_version)

    @design_action
    def preflight_system(self, name, expected_version):
        """One approved export, independent of model calls and drawing tickets."""
        path = self.resolve(name)
        if (
            not name.startswith("study-")
            or not modes.permitted("draw")
            or not has_eda()
        ):
            raise Notice("当前版本或本机工具无法执行制造预审。")
        with self.lock:
            if self.job and self.job["state"] == "building":
                raise Notice("请等待当前工程保存和检查完成。")
        with writer(self.projects):
            try:
                return system_preflight.run(path, expected_version)
            except WriterBusy:
                raise Notice("等待嘉立创 EDA 空闲超时，本次预审未启动。") from None
            except optional_outputs.ERRORS:
                raise Notice(
                    "制造预审未完成。已保留原版与已有记录，暂勿下单。"
                ) from None

    @design_action
    def rebuild_pcb_package(self, name, expected_version):
        """Reassemble known local files without opening an editor or a model."""
        path = self.resolve(name)
        if (
            not name.startswith("study-")
            or not isinstance(expected_version, str)
            or not modes.permitted("draw")
        ):
            raise Notice("请选择已通过制造预审的工程。")
        with self.lock:
            if self.job and self.job["state"] == "building":
                raise Notice("请等待当前工程保存和检查完成。")
        with writer(self.projects):
            try:
                return system_preflight.rebuild_package(path, expected_version)
            except optional_outputs.ERRORS:
                raise Notice("原工程或预审资料未通过核对。旧文件均已保留。") from None

    def pcb_explorer(self, name, expected_version, sha256):
        """Recheck the local board, never accept a path or HTML from the browser."""
        from . import pcb_atlas, pcb_delivery

        path = self.resolve(name)
        if not name.startswith("study-") or not all(
            isinstance(key, str) and pcb_delivery.HASH.fullmatch(key)
            for key in (expected_version, sha256)
        ):
            raise Notice("请从已核对的电路板打开逐脚对照。")
        try:
            native_design.result(path, expected_version)
            view = {}
            report = system_preflight.status(path, expected_version, explorer=view)
            if (
                report["status"] == "review"
                and report["package"]["status"] == "verified"
                and view["sha256"] == sha256
                and view["version"] == expected_version
            ):
                view["page"] = pcb_atlas.desk_body(view["page"])
                return view
        except optional_outputs.ERRORS:
            pass
        raise Notice("图纸或资料包已变化，无法打开与当前工程一致的逐脚对照。")

    def copy_pcb_project(self, name, expected_version, sha256):
        """Allow edits outside the immutable study, from the exact reviewed ZIP."""
        from . import pcb_delivery, pcb_edit

        path = self.resolve(name)
        if not name.startswith("study-") or not all(
            isinstance(k, str) and pcb_delivery.HASH.fullmatch(k)
            for k in (expected_version, sha256)
        ):
            raise Notice("请选择已核对的 PCB 版本。")
        try:
            native_design.result(path, expected_version)
            report = system_preflight.status(path, expected_version)
            pack = report["package"]
            if (
                report["status"] == "review"
                and pack["status"] == "verified"
                and pack["sha256"] == sha256
                and pack.get("format") in pcb_delivery.WITH_USB
            ):
                folder = pcb_delivery.location(system_preflight.location(path))
                raw = pcb_delivery._bytes(
                    folder / pack["filename"], pcb_delivery.MAX_BYTES
                )
                return pcb_edit.local(
                    self.projects.parent, raw, sha256, version=expected_version
                )
        except OSError:
            raise Notice("未能写入编辑副本，请检查本机目录与磁盘空间。") from None
        except optional_outputs.ERRORS:
            pass
        raise Notice("原工程或 PCB 资料包已变化，无法创建与此版本一致的编辑副本。")

    def pcb_edit_folder(self, folder):
        if not isinstance(folder, str) or not pcb_receiving.SESSION.fullmatch(folder):
            raise Notice("请选择已创建的编辑副本。")
        root = self.projects.parent / "pcb-edits" / folder / "project"
        if os.name != "nt" or root.resolve() != root or not root.is_dir():
            raise Notice("找不到编辑副本，请检查本机目录。")
        os.startfile(root)
        return {"ok": True}

    def preflight_folder(self, name, expected_version, *, package=False):
        path = self.resolve(name)
        if not name.startswith("study-") or not isinstance(expected_version, str):
            raise Notice("请选择已预审的整机版本。")
        report = self.result(name, expected_version).get("preflight") or {}
        if report.get("status") != "review" or os.name != "nt":
            raise Notice("制造文件未完成预审或已经变化，不能沿用原记录。")
        if type(package) is not bool or (
            package and (report.get("package") or {}).get("status") != "verified"
        ):
            raise Notice("PCB 资料包缺失或校验不符，无法打开。")
        root = system_preflight.location(path)
        if package:
            from . import pcb_delivery

            root = pcb_delivery.location(root)
            pack = report["package"]
            pcb_delivery.inspect_file(root / pack["filename"], pack["sha256"])
        else:
            root = root / "files"
        os.startfile(root)
        return {"ok": True}

    def compare_pcb_revision(self, name, expected_version):
        """Build an offline comparison from the two receipts, without accepting a path."""
        path = self.resolve(name)
        if not name.startswith("study-") or not isinstance(expected_version, str):
            raise Notice("请从已核对的 PCB 改版中查看变化。")
        try:
            with writer(self.projects):
                original = read(path / "decision.json")["pcb_revision"]["steps"][-1]
                parent = self.resolve(original["source"])
                report = pcb_revision.compare(parent, path, expected_version)
                root = path / "comparisons"
                if root.resolve() != root:
                    raise Notice("改板对照目录已变化。")
                folder = root / secrets.token_hex(8)
                pcb_changes.save(report, folder)
                if os.name == "nt":
                    os.startfile(folder / "index.html")
            return {
                "status": "review",
                "id": folder.name,
                "materials": len(report["materials"]),
                "placements": len(report["placements"]),
                "routing": len(report["routing"]),
                "schematics_identical": report["schematics_identical"],
                "panel_identical": report["panel_identical"],
                "mounts": len(report["mounts"]),
                "ground_identical": report["ground"]["identical"],
                "lettering": len(report["lettering"])
                if report["lettering"] is not None
                else None,
                "order_ready": False,
            }
        except optional_outputs.ERRORS:
            raise Notice(
                "无法核对两份原生工程和资料包，请保留改版和对应原版。"
            ) from None

    def result(self, name, expected_version=None):
        path = self.resolve(name)
        data = self._result(path, name, expected_version)
        flags = native_design.test_project_status(data, path)
        if flags:
            data = {**data, **flags}
            if data.get("state") == "failed":
                data["message"] = native_design.TEST_NOTICE + data.get("message", "")
        return data

    def _result(self, path, name, expected_version):
        with self.lock:
            if self.job and self.job["id"] == name and self.job["state"] == "building":
                return self._job_view()
        kind = name.partition("-")[0]
        if kind == "product":
            try:
                result = product.result(path, expected_version)
                if external := external_parts.plan(result["description"]):
                    result["external"] = external
                return result
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                RuntimeError,
            ):
                return {
                    "id": name,
                    "state": "failed",
                    "message": "整机文件已修改或缺失，不能沿用原检查结果。",
                }
        if kind == "study":
            try:
                if (
                    expected_version is None
                    and not (path / "study.json").exists()
                    and (path / "pending-review.json").is_file()
                ):
                    # Re-evaluate sealed local evidence only. No model, EDA call,
                    # external program, or replay of the user's consumed ticket.
                    with writer(self.projects):
                        if not (path / "study.json").exists():
                            native_design.record(path, resume=True)
                result = native_design.result(path, expected_version)
                decision = read(path / "decision.json")
                spec = decision["spec"]
                if spec.get("connection_source") == "system":
                    result["can_resume"] = "context" in decision
                    result["system_review"] = optional_outputs.review(
                        path, spec, result["version"], decision.get("outputs")
                    )
                    record = decision.get("system_record")
                    if record and record.get("model_reviews"):
                        result["system_review"]["model_readback"] = (
                            review_readback.study(
                                path, record, spec, result["system_review"]
                            )
                        )
                        result["system_review"]["model_reviews"] = record[
                            "model_reviews"
                        ]
                        if record.get("bill_reviews"):
                            result["system_review"]["bill_reviews"] = record[
                                "bill_reviews"
                            ]
                        if record.get("model_review_version") in (2, 3, 4, 5):
                            result["system_review"]["local_adjustments"] = {
                                key: len(value)
                                for key, value in spec["electrical_review"].items()
                                if key
                                in (
                                    "indicator_repairs",
                                    "power_repairs",
                                    "contact_repairs",
                                    "download_repairs",
                                    "data_repairs",
                                )
                                and value
                            }
                    report = system_preflight.status(path, result["version"])
                    if (
                        decision.get("pcb_files") is True
                        and report
                        and (
                            report["status"] == "incomplete"
                            or system_preflight.can_recheck_ground(report)
                            or (report.get("can_package") and "package" not in report)
                        )
                    ):
                        try:
                            with writer(self.projects):
                                report = system_preflight.resume(
                                    path, result["version"]
                                )
                        except (Notice, IndexError, *optional_outputs.ERRORS):
                            # Keep the independent board visible even when a sealed
                            # export is incomplete, changed or being verified elsewhere.
                            report = system_preflight.status(path, result["version"])
                    result["preflight"] = report
                    if pcb_revision.allowed(decision, report):
                        result["can_revise_pcb"] = True
                        if history := decision.get("pcb_revision"):
                            result["pcb_revision"] = history["steps"][-1]
                    pins = result["system_review"]["pins"]
                    result["can_preflight"] = (
                        not pins.get("required_bias")
                        and pins.get("status") != "failed"
                        and system_preflight.eligible(
                            result["study"], result.get("layout_check")
                        )
                    )
                return result
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                RuntimeError,
                Notice,
            ):
                return {
                    "id": name,
                    "kind": "study",
                    "state": "failed",
                    "message": (
                        "工程已有独立回读记录，但复核未通过或文件已变化。已保留原版，未重复绘图。"
                        if (path / "pending-review.json").is_file()
                        else (
                            interrupted_drawing(path)
                            or "未找到完整的绘图回执。请检查嘉立创 EDA 和工程目录。保存状态未确认，请勿重复提交。"
                        )
                        if not (path / "study.json").exists()
                        else "工程已修改或回读中断，请打开工程目录检查已保存的原生文件。"
                    ),
                }
        if kind in ("layout", "route", "fab"):
            return self._layout_result(path, name)
        if kind in ("sheet", "pads"):
            return self._sheet_result(path, name)
        if kind == "idea":
            card = self._read_idea(path)
            if "architecture" in card:
                verified = self._verified_outline(card)
                result = {**verified, "id": name, "alignment": alignment(verified)}
                if external := external_parts.plan(verified["description"]):
                    result["external"] = external
                if not result["alignment"]["blocked"]:
                    result["delivery"] = delivery(verified)
                return result
            if "brief" not in card:
                note = design_intent.note(card["description"])
                if card != note:
                    raise Notice("需求记录不完整，请检查原始文件。")
                return {**note, "id": name}
            # Preserve older brief records without re-running their planner.
            return {
                "state": "concept",
                "kind": "idea",
                "description": clean(card["description"]),
                "provider": card["provider"],
                "brief": design_intent.parse_brief(card["brief"]),
                "candidate": design_intent.candidate(card.get("candidate", "")),
                "id": name,
            }
        module = kind in modules.TITLES
        data = modules.status(path) if module else station.status(path)
        out = {"id": name, "state": data["state"], "message": data["message"]}
        if data["state"] != "review":
            return out
        if expected_version is not None and data["version"] != expected_version:
            raise Notice("对应的工程已发生变化，请从工程列表重新核对。")
        if module:
            out.update(data)
            if kind == "circuit":
                out["analysis"] = explain(read(path / "core/request.json"))
            out["materials"] = modules.materials(read(path / "core/proposal.json"))
            observed = read(path / "core/execution/observe.json")
            out["board"] = board_view(
                observed,
                {
                    "layout": {
                        "drc_count": observed["drc"]["totalCount"],
                        "ratlines": observed["rat"]["total"],
                        "traces": observed["traces"],
                    },
                    "routing": {
                        "nets": read(path / "core/report.json")["expected_nets"],
                        "vias": len(observed["copper"]["vias"]),
                    },
                },
            )
            return self._images(path, out)
        out.update(
            {
                k: data[k]
                for k in ("description", "proposal", "changes", "pending", "version")
            }
        )
        out["revision"] = data["source"] is not None
        if out["revision"]:
            origin, previous = self._origin(name, data["source"])
            if previous is not None:
                out["impact"] = station_diff.review(
                    previous, path, data["source"], data["version"]
                )
                out["origin"] = {"id": origin, "version": data["source"]["manifest"]}
        out["materials"] = read(path / "assembly/result.json")["materials"]
        out["board"] = board_view(
            read(path / "core/execution/observe.json"), read(path / "core/report.json")
        )
        return self._images(path, out)

    @staticmethod
    def _images(path, out):
        for image in ("layout", "schematic"):
            raw = (path / "core/execution" / (image + ".png")).read_bytes()
            out[image] = "data:image/png;base64," + b64encode(raw).decode("ascii")
        return out

    def folder(self, name):
        root = self.resolve(name)
        if name.startswith("fab-"):
            # Never direct a user to unverified exports, even if the view was previously open.
            if not self.result(name).get("fabrication", {}).get("files_verified"):
                raise Notice("制造文件未通过复核，请检查该版本的原始目录。")
            root = root / "files"
        elif name.startswith("interface-"):
            project = root / "core/execution/project"
            if project.is_dir() and project.resolve() == project:
                root = project
        elif name.startswith(
            ("study-", "sheet-", "pads-", "layout-", "route-")
        ) and not (name.startswith("study-") and (root / "outputs").is_dir()):
            project = root / "core/project"
            if project.is_dir() and project.resolve() == project:
                root = project
        if os.name != "nt":
            raise Notice("请在 Windows 中打开工程目录。")
        os.startfile(root)
        return {"ok": True}


ROUTES = {
    "/api/" + op: getattr(Desk, op)
    for op in (
        "ping",
        "health",
        "configure",
        "tool_path",
        "probe",
        "pilot",
        "board_step",
        "external_step",
        "model_library",
        "forget_model",
        "inspect_pcb",
        "received_pcb_status",
        "discard_received_pcb",
        "cancel_draw",
        "home",
        "preview",
        "revise_station",
        "save_note",
        "outline_from_words",
        "save_brief",
        "find_parts",
        "select_parts",
        "plan_design",
        "check_io",
        "plan_wiring",
        "prepare_interface",
        "prepare_system",
        "prepare_pcb_revision",
        "compare_pcb_revision",
        "pcb_explorer",
        "copy_pcb_project",
        "pcb_edit_folder",
        "recover_case",
        "preflight_system",
        "rebuild_pcb_package",
        "preflight_folder",
        "prepare_study",
        "adjust_study",
        "resume_idea",
        "prepare_sheet",
        "prepare_pads",
        "prepare_layout",
        "prepare_route",
        "prepare_fab",
        "board_study",
        "review_board",
        "start",
        "drawing_control",
        "drawing_question",
        "progress",
        "result",
        "folder",
    )
}


def desk_page():
    """Deliver startup dependencies in a single response, with hash-only CSP."""
    from . import pcb_atlas

    template = (ASSETS / "index.html").read_text(encoding="utf-8")
    style = (ASSETS / "desk.css").read_text(encoding="utf-8")
    explorer = pcb_atlas.desk_style()
    script = "\n;\n".join(
        (ASSETS / name).read_text(encoding="utf-8") for name in DESK_SCRIPTS
    )
    # Only fixed packaged assets can enter the template. Never embed settings,
    # the session key, a model result, or any project data.
    if (
        template.count("<!-- ALECE styles -->") != 1
        or template.count("<!-- ALECE scripts -->") != 1
        or "</script" in script.lower()
        or "</style" in style.lower()
        or "</style" in explorer.lower()
    ):
        raise ValueError("工作台启动资源不完整")
    page = template.replace(
        "<!-- ALECE styles -->",
        f'<style>{style}</style><template id="pinStyle"><style>{explorer}</style></template>',
    ).replace("<!-- ALECE scripts -->", f"<script>{script}</script>")

    def policy_hash(content):
        digest = hashlib.sha256(content.encode("utf-8")).digest()
        return "'sha256-" + b64encode(digest).decode("ascii") + "'"

    return (
        page.encode("utf-8"),
        f"style-src {policy_hash(style)} {policy_hash(explorer)}; script-src {policy_hash(script)}",
    )


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(
        self, status, obj, kind="application/json; charset=utf-8", *, assets=None
    ):
        raw = (
            obj
            if isinstance(obj, bytes)
            else json.dumps(obj, ensure_ascii=False).encode()
        )
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        sources = assets or "style-src 'self'; script-src 'self'"
        self.send_header(
            "Content-Security-Policy",
            f"default-src 'none'; img-src 'self' data:; {sources}; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            # A reload may abandon the response. Never repeat a completed action.
            self.close_connection = True

    def do_GET(self):
        item = FILES.get(self.path.removeprefix("/"))
        if not item or self.headers.get("Host") != self.server.host:
            return self.reply(404, {})
        if self.path == "/":
            page, policy = self.server.page
            return self.reply(200, page, item[1], assets=policy)
        self.reply(200, (ASSETS / item[0]).read_bytes(), item[1])

    def do_POST(self):
        action = ROUTES.get(self.path)
        receiving = self.path in (
            pcb_receiving.PATH,
            pcb_receiving.REOPEN,
            pcb_receiving.COPY,
        )
        if (
            not (action or receiving)
            or self.headers.get("Host") != self.server.host
            or self.headers.get("Origin") != "http://" + self.server.host
            or self.headers.get_content_type()
            != (pcb_receiving.MIME if receiving else "application/json")
            or not secrets.compare_digest(
                self.headers.get("X-ALECE", "").encode(), self.server.key.encode()
            )
        ):
            return self.reply(403, {"error": "窗口连接已失效，请重新打开工作台。"})
        try:
            size = int(self.headers.get("Content-Length", 0))
            if receiving:
                self.server.touch()
                if not self.server.pcb_inspection.acquire(blocking=False):
                    raise Notice("已有资料包正在核对，请等本次核对结束。")
                try:
                    if self.path == pcb_receiving.COPY:
                        data = self.server.desk.receiver.copy_project(
                            self.rfile, size, self.headers
                        )
                    elif self.path == pcb_receiving.REOPEN:
                        data = self.server.desk.reopen_received_pcb(
                            self.rfile, size, self.headers
                        )
                    else:
                        data = self.server.desk.receiver.inspect(
                            self.rfile, size, self.headers
                        )
                except ImportError as exc:
                    raise Notice(
                        "本机缺少制板资料核验组件。请使用含 Gerbonara 的完整版本。"
                    ) from exc
                except ValueError as exc:
                    raise Notice(str(exc)) from exc
                finally:
                    self.server.pcb_inspection.release()
                return self.reply(200, data)
            # Use the same bounded JSON budget as the model transport for text
            # and settings. PCB upload has a separate file and escaping budget.
            budget = 18_000_000 if self.path == "/api/inspect_pcb" else providers.LIMIT
            if size <= 0 or size > budget:
                raise Notice(
                    f"本地请求为空或超过 {budget:,} 字节的接收预算，请分批提交。"
                )
            params = json.loads(self.rfile.read(size))
            self.server.touch()
            data = action(self.server.desk, **params)
        except Notice as exc:
            if exc.intake and self.path == "/api/preview":
                return self.reply(200, exc.intake)
            error = {"error": str(exc)}
            if exc.partial:
                error["partial"] = exc.partial
            return self.reply(400, error)
        except Exception:  # noqa: BLE001 - never relay native diagnostics to the browser
            return self.reply(
                400,
                {"error": "无法核对这次操作。请检查工程是否完整，返回工作台查看版本。"},
            )
        self.reply(200, data)


class LocalApp(ThreadingHTTPServer):
    # Leave headroom for parallel image loads and long-running desktop sessions.
    request_queue_size = 128
    # Start before the editor consumes memory. Starting a new thread on every
    # progress poll can strand the accept loop waiting for Thread.start().
    request_workers = 8

    def __init__(self, runs, settings_root=None):
        self.page = desk_page()
        self.pcb_inspection = threading.Lock()
        self._pending = Queue(maxsize=self.request_queue_size)
        self._workers = []
        super().__init__(("127.0.0.1", 0), Handler)
        try:
            self.desk = Desk(runs, settings_root, follow_settings=True)
            self.host = f"127.0.0.1:{self.server_port}"
            self.key = secrets.token_urlsafe(32)
            self.timeout = 2
            self.touch()
            for _ in range(self.request_workers):
                worker = threading.Thread(target=self._serve_requests, daemon=True)
                worker.start()
                self._workers.append(worker)
        except BaseException:
            self.server_close()
            raise

    def process_request(self, request, client_address):
        # Only bound idle socket I/O. A long-running design keeps its own
        # budget. Never queue a duplicate action on behalf of a lost client.
        request.settimeout(60)
        try:
            self._pending.put_nowait((request, client_address))
        except Full:
            self.shutdown_request(request)

    def _serve_requests(self):
        while True:
            item = self._pending.get()
            try:
                if item is None:
                    return
                # Provider metrics, local tool paths and other per-request
                # ContextVars must not be inherited by the next request.
                Context().run(self.process_request_thread, *item)
            except MemoryError:
                self.shutdown_request(item[0])
            finally:
                self._pending.task_done()
                del item

    def server_close(self):
        super().server_close()
        if not self._workers:
            return
        while True:
            try:
                item = self._pending.get_nowait()
            except Empty:
                break
            if item is not None:
                self.shutdown_request(item[0])
            self._pending.task_done()
        for _ in self._workers:
            self._pending.put_nowait(None)
        self._workers.clear()

    def touch(self):
        self.last_visit = time.monotonic()

    @property
    def url(self):
        return f"http://{self.host}/#{self.key}"

    def run(self):
        while (
            time.monotonic() - self.last_visit < 240
            or (self.desk.job and self.desk.job["state"] == "building")
            or (self.desk.receiver.status()["last"] or {}).get("state") == "running"
        ):
            self.handle_request()


def launch(runs):
    root = health.settings_root(runs)
    with LocalApp(runs, root) as app:
        if os.name == "nt":
            try:
                import webview
            except ImportError:
                pass  # Source checkout without desktop dependencies.
            else:
                _desktop(app, webview)
                return
        if not webbrowser.open(app.url):
            raise RuntimeError("Browser unavailable")
        app.run()


def _desktop(app, webview):
    from ctypes import c_void_p, windll

    # Give source launches their own taskbar group instead of pythonw.exe's.
    windll.shell32.SetCurrentProcessExplicitAppUserModelID("ALECE.Workbench.Desktop")
    webview.settings["ALLOW_DOWNLOADS"] = True
    window = webview.create_window(
        "ALECE",
        app.url,
        width=1320,
        height=870,
        min_size=(760, 520),
        frameless=True,
        easy_drag=False,
        background_color="#006833",
    )
    previous = None

    def frame(command):
        nonlocal previous
        hwnd = c_void_p(window.native.Handle.ToInt64())
        user = windll.user32
        maximized = bool(user.IsZoomed(hwnd))
        if command in ("compact", "workbench"):
            from System import Action
            from System.Drawing import Rectangle, Size
            from System.Windows.Forms import FormWindowState, Screen

            def resize():
                nonlocal previous
                form = window.native
                area = Screen.FromHandle(form.Handle).WorkingArea
                if command == "compact" and previous is None:
                    previous = (
                        form.RestoreBounds if maximized else form.Bounds,
                        form.MinimumSize,
                        form.TopMost,
                        maximized,
                    )
                    form.WindowState = FormWindowState.Normal
                    # Older WinForms builds can report 96 even on a scaled monitor.
                    dpi = getattr(user, "GetDpiForWindow", lambda _: 0)(hwnd)
                    scale = max(1, (dpi or getattr(form, "DeviceDpi", 96)) / 96)
                    form.MinimumSize = Size(round(350 * scale), round(430 * scale))
                    w = min(round(430 * scale), area.Width)
                    h = min(round(720 * scale), area.Height - 24)
                    form.Bounds = Rectangle(area.Right - w - 12, area.Top + 12, w, h)
                    form.TopMost = True
                elif command == "workbench" and previous is not None:
                    bounds, minimum, pinned, was_maximized = previous
                    form.WindowState = FormWindowState.Normal
                    form.TopMost = pinned
                    form.MinimumSize = minimum
                    form.Bounds = bounds
                    if was_maximized:
                        form.WindowState = FormWindowState.Maximized
                    previous = None

            window.native.Invoke(Action(resize))
            return previous is not None
        if command == "drag":
            from System import Action

            def start_drag():
                if user.GetAsyncKeyState(1) & 0x8000:
                    user.ReleaseCapture()
                    # WM_NCLBUTTONDOWN / HTCAPTION starts Windows' move loop.
                    user.PostMessageW(hwnd, 0x00A1, 2, user.GetMessagePos())

            window.native.Invoke(Action(start_drag))
        elif command == "toggle":
            if maximized:
                window.restore()
            else:
                from System.Windows.Forms import Screen

                form = window.native
                form.MaximizedBounds = Screen.FromHandle(form.Handle).WorkingArea
                window.maximize()
        elif command == "minimize":
            window.minimize()
        elif command == "close":
            window.destroy()
        elif isinstance(command, int) and 1 <= command <= 8 and not maximized:
            # WM_SYSCOMMAND / SC_SIZE with a WMSZ edge or corner.
            user.PostMessageW(hwnd, 0x0112, 0xF000 + command, 0)
        return maximized

    window.expose(frame)
    worker = threading.Thread(target=app.serve_forever, daemon=True)
    worker.start()
    try:
        webview.start(gui="edgechromium", icon=str(ASSETS / "alece.ico"))
    finally:
        if app.desk.live:
            app.desk.live.stop()
        app.shutdown()
        worker.join()
