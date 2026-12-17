"""Control only sessions opened on a fresh, local project by this process."""

import json
import os
import shutil
import subprocess
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .. import local_tools


def write(path: Path, obj):
    with path.open("x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def event(root, kind, **data):
    with (root / "events.jsonl").open("a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {"time": datetime.now(UTC).isoformat(), "event": kind, **data},
                ensure_ascii=False,
            )
            + "\n"
        )


class LCEDA:
    def __init__(self, root, index):
        self.root, self.index = root, index
        tools = local_tools.paths.get()
        self.exe = (
            tools["eda"]
            if tools is not None
            else shutil.which("lceda-pro.exe") or shutil.which("lceda-pro")
        )
        if not self.exe:
            raise RuntimeError("未找到嘉立创 EDA 专业版 CLI，请检查 PATH。")
        self.sid = None
        self.uncertain = False

    def call(self, *args, timeout=30):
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
            raise RuntimeError(f"{args[0]} 状态未知，停止；不自动重试。") from exc
        if not isinstance(msg, dict) or res.returncode or msg.get("ok") is not True:
            err = str(msg)[:900]
            if args[0] == "invoke" and (
                not isinstance(msg, dict)
                or any(t in err.lower() for t in ("timeout", "timed out", "超时"))
            ):
                self.uncertain = True
            raise RuntimeError(f"{args[0]}: {err}")
        return msg.get("value")

    def owned(self):
        return any(
            s.get("sessionId") == self.sid
            and s.get("headless") is True
            and s.get("origin") == "cli"
            and s.get("path")
            and Path(s["path"]).resolve() == self.index
            for s in self.call("session", "list")
        )

    @contextmanager
    def session(self, stage):
        if self.sid or self.uncertain:
            raise RuntimeError("不得复用会话或重放未确认的操作。")
        before = {s["sessionId"] for s in self.call("session", "list")}
        info = self.call("open", "--path", self.index.as_posix(), "--headless", "true")
        sid = info.get("sessionId")
        if (
            not sid
            or sid in before
            or info.get("headless") is not True
            or not info.get("path")
            or Path(info["path"]).resolve() != self.index
        ):
            raise RuntimeError("不是本次新开的独立会话，拒绝继续。")
        self.sid = sid
        event(self.root, "open", stage=stage, session=sid, project=self.index.name)
        try:
            if not self.owned():
                raise RuntimeError("会话归属不符。")
            yield sid
        finally:
            if self.uncertain:
                event(self.root, "unknown", session=sid, action="manual_review")
            elif self.owned():
                result = self.call("session", "close", "--session", sid, "--destroy")
                if (
                    not result
                    or result.get("status") != "closed"
                    or result.get("sessionId") != sid
                ):
                    raise RuntimeError("无法确认会话关闭。")
                event(self.root, "closed", stage=stage, session=sid)
                self.sid = None
            else:
                raise RuntimeError("未确认归属，不关闭该会话。")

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
                "compose",
                "study_route",
                "graph_route",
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
        for name in ("common", step):
            js += (source / f"{name}.js").read_text(encoding="utf-8-sig") + "\n"
        file = self.root / (step + ".js")
        with file.open("x", encoding="utf-8") as f:
            f.write(js)
        event(self.root, "invoke", operation=step, session=self.sid)
        value = self.call(
            "invoke",
            "--session",
            self.sid,
            "--timeout",
            "300000" if step in ("compose", "study_route") else "120000",
            "--code-file",
            file.as_posix(),
            timeout=320 if step in ("compose", "study_route") else 140,
        )
        if not isinstance(value, dict) or not value.get("identity"):
            raise RuntimeError(f"{step} 没有工程回读结果。")
        write(self.root / f"{step}.json", value)
        return value
