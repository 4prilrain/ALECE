"""Explicit desktop preflight. No model requests, project access or raw tool output."""

import json
import os
import re
import subprocess
from importlib.util import find_spec
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import (
    assembly_review,
    audio_ac,
    local_tools,
    mechanical,
    pico_runtime,
    providers,
)
from .settings import ConfigError, Settings


def settings_root(runs):
    local = os.getenv("LOCALAPPDATA")
    return Path(local).resolve() / "ALECE" if local else runs.resolve() / ".settings"


def writable(directory):
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=directory, prefix=".alece-probe-") as probe:
            probe.write(b"ok")
            probe.flush()
    except OSError:
        return False
    return True


def cli_status(exe):
    # Never accept a command, options or executable path from the HTTP request.
    try:
        result = subprocess.run(
            [exe, "--help"],
            cwd=Path(exe).parent,
            timeout=8,
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={
                k: v
                for k, v in os.environ.items()
                if k.upper()
                in {
                    "SYSTEMROOT",
                    "WINDIR",
                    "TEMP",
                    "TMP",
                    "USERPROFILE",
                    "APPDATA",
                    "LOCALAPPDATA",
                    "PATH",
                }
            },
        )
    except subprocess.TimeoutExpired:
        return "timeout"
    except OSError:
        return "failed"
    text = result.stdout.decode("utf-8-sig", errors="replace")
    if result.returncode or not all(
        re.search(rf"(?m)^\s*{cmd}\b", text) for cmd in ("open", "session", "invoke")
    ):
        return "failed"
    return "ok"


def diagnose(projects, settings, *, provider=None, english=False, startup=False):
    checks = []

    def tr(zh, en):
        return en if english else zh

    def add(key, label, ok, good, bad, *, optional=False):
        state = "ok" if ok else "optional" if optional else "attention"
        checks.append(
            {"id": key, "label": label, "state": state, "message": good if ok else bad}
        )

    add(
        "workspace",
        tr("工程目录", "Workspace"),
        writable(projects),
        tr("可创建并删除临时文件。", "Write and cleanup succeeded."),
        tr(
            "请将工作台解压到可写目录，并检查磁盘空间。",
            "Extract to a writable folder and check disk space.",
        ),
    )
    try:
        prefs = settings.public()
    except (ConfigError, OSError):
        prefs = None
    add(
        "settings",
        tr("本机设置", "Settings"),
        prefs is not None and writable(settings.path.parent),
        tr("设置可读取，目录可写。", "Readable settings and writable folder."),
        tr(
            "备份 settings.json，检查格式和目录权限。",
            "Back up settings.json and check its format and permissions.",
        ),
    )
    if prefs is not None:
        if startup:
            provider = prefs["startup"]
        saved = {p["id"] for p in prefs["profiles"]}
        saved.update(
            k for k, v in providers.TARGETS.items() if os.getenv(v.env, "").strip()
        )
        add(
            "model",
            tr("模型配置", "Model"),
            isinstance(provider, str) and provider in saved,
            tr("已选择。未测试密钥与网络。", "Selected. Key and network not tested."),
            "请在「模型接入」中选择连接、勾选「下次启动沿用所选模型」并应用。"
            if startup and saved
            else tr(
                "请在「模型接入」中选择已有连接。",
                "Select a saved connection in Models.",
            )
            if saved
            else tr(
                "请在「模型接入」中添加连接。离线体验无需模型。",
                "Add a connection in Models. Offline PCB checks need none.",
            ),
        )
        tools = local_tools.discover(prefs["options"]["tools"])
        exe = tools["eda"]
        add(
            "eda",
            "LCEDA Pro",
            bool(exe),
            tr("已找到程序。", "Installation found."),
            tr(
                "请安装专业版或重新选择 lceda-pro.exe 并应用设置。",
                "Install Pro or select lceda-pro.exe and apply settings.",
            ),
        )
        if exe:
            status = cli_status(exe)
            add(
                "cli",
                "EDA CLI",
                status == "ok",
                tr(
                    "帮助命令正常。未检查登录或绘图。",
                    "Help responded. Sign-in and drawing not tested.",
                ),
                tr(
                    "等待超过 8 秒，请检查程序是否响应。",
                    "Timed out after 8 s. Check that Pro responds.",
                )
                if status == "timeout"
                else tr(
                    "未确认所需命令。请检查专业版版本及路径。",
                    "Required commands unavailable. Check the Pro version and path.",
                ),
            )
        for key, label, found, hint, english_hint in (
            (
                "cam",
                "Gerbonara",
                find_spec("gerbonara") is not None,
                "安装 delivery 依赖后可独立读取制造层。",
                "Install the delivery extra to inspect CAM layers.",
            ),
            (
                "render",
                "Blender",
                bool(assembly_review.blender()),
                "配置 ALECE_BLENDER 后可生成装配图。",
                "Set ALECE_BLENDER to render assembly views.",
            ),
            (
                "serial",
                "pySerial",
                find_spec("serial") is not None,
                "串口诊断为可选命令行工具。",
                "Serial diagnostics are optional CLI tools.",
            ),
            (
                "spice",
                "ngspice",
                bool(audio_ac.executable()),
                "仅高级分析需要。不会自动启动。",
                "Advanced analysis only. Never started automatically.",
            ),
        ):
            add(
                key,
                label,
                found,
                tr("已找到，未启动。", "Detected, not started."),
                tr(hint, english_hint),
                optional=True,
            )
        try:
            cached = bool(pico_runtime.load(pico_runtime.cache()))
        except (ValueError, OSError):
            cached = False
        add(
            "runtime",
            "CircuitPython · Pico",
            cached,
            tr("UF2 已校验，未烧录。", "UF2 validated, not flashed."),
            tr(
                "未找到有效缓存，可使用 pico-runtime 获取。",
                "No valid cache. Use pico-runtime to prepare it.",
            ),
            optional=True,
        )
        enabled = prefs["options"]["modes"][prefs["mode"]]["permissions"]["step"]
        add(
            "freecad",
            "FreeCAD",
            enabled
            and bool(tools["freecad"])
            and mechanical.SCRIPT.is_file()
            and mechanical.SCRIPT.with_name("case_step.py").is_file()
            and mechanical.SCRIPT.with_name("pcba_step.py").is_file(),
            tr(
                "已找到 FreeCAD。生成交互整机时自动检查壳体和键帽，本次诊断未运行检查。",
                "FreeCAD found. Case and keycap checks run during interactive builds, not diagnostics.",
            ),
            tr(
                "无法执行基本装配检查，请检查 FreeCAD 安装路径和 ALECE 文件。",
                "Assembly checks unavailable. Check the FreeCAD path and ALECE files.",
            )
            if enabled
            else tr("当前模式未启用 FreeCAD。", "FreeCAD is disabled in this mode."),
            optional=True,
        )
    return {
        "schema": "alece.health/1",
        "ok": all(c["state"] != "attention" for c in checks),
        "checks": checks,
    }


def run(runs, *, as_json=False):
    settings = Settings(settings_root(runs))
    report = diagnose(runs / "workbench", settings, startup=True)
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for row in report["checks"]:
            print(f"[{row['state']}] {row['label']}：{row['message']}")
    return 0 if report["ok"] else 1
