"""Read-only review of one or two received PCB bundles in a local workbench."""

import json
import os
import re
import secrets
import threading
from contextvars import copy_context
from datetime import UTC, datetime
from io import BytesIO
from urllib.parse import unquote
from zipfile import ZipFile

from . import (
    jlc_holes,
    pcb_atlas,
    pcb_changes,
    pcb_delivery,
    pcb_part_review,
    pcb_reopen,
)
from .circuit import require
from .eda.client import write

PATH = "/api/inspect_pcb_packages"
REOPEN = "/api/reopen_received_pcb"
COPY = "/api/copy_received_pcb"
MIME = "application/octet-stream"
SESSION = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{10}")
FAILED = "重开检查未完成，未自动重复操作。请查看本次复验目录和 EDA 会话状态。"


def _matches(receipt, encoded):
    """Hash-only entry is valid. A full receipt must match in every field."""
    if encoded is None:
        return True
    try:
        value = json.loads(
            unquote(encoded, errors="strict"), object_pairs_hook=pcb_reopen._unique
        )
        value["sha256"] = value["sha256"].strip().lower()
        return value == {"sha256": receipt["sha256"]} or (
            pcb_delivery.encode(value) == pcb_delivery.encode(receipt)
        )
    except (ValueError, RecursionError, AttributeError, KeyError, TypeError):
        return False


def _one(stream, size, sha, label, compare, encoded, previous=None):
    raw = stream.read(size)
    require(len(raw) == size, f"{label}未读取完整。请重新选择原文件。")
    try:
        verified = pcb_delivery._verified(raw, sha)
    except ValueError as exc:
        raise ValueError(f"{label}未通过核对。{str(exc)[:240]}") from exc
    receipt, manifest, parts, _ = verified
    require(
        _matches(receipt, encoded),
        f"{label}的原始回执信息不一致，请核对版本、文件数、字节数与状态。",
    )
    summary = {
        "receipt": receipt,
        "entry": manifest["entry"],
        "board": manifest["board"],
        "nominal_mm": manifest["process"]["nominal_mm"],
        "materials": manifest["materials"],
        "warnings": manifest["warnings"],
        "erc": manifest["erc"],
        "artwork": manifest.get("artwork"),
        "stock_verified": False,
        "physical_verified": False,
        "reopened": False,
    }
    if "repairs" in manifest:
        summary["repairs"] = manifest["repairs"]
    if "part_review" in manifest:
        summary["part_review"] = pcb_part_review.summary(manifest["part_review"], parts)
    if "usb_projection" in manifest:
        summary["usb_projection"] = manifest["usb_projection"]
    if "face_view" in manifest:
        summary["face_view"] = manifest["face_view"]
    if "silk" in manifest:
        summary["silk"] = manifest["silk"]
    if "assembly_plan" in manifest:
        summary["assembly_plan"] = manifest["assembly_plan"]
    if "smt_process" in manifest:
        summary["smt_process"] = manifest["smt_process"]
    if "hole_process" in manifest:
        summary["hole_process"] = jlc_holes.summary(manifest["hole_process"])
    if previous:
        try:
            summary["saved_report"] = pcb_reopen.audit_record(raw, verified, previous)
        except (ValueError, OSError, RuntimeError):
            # A damaged local copy must never invalidate the original ZIP or
            # turn a fresh offline check into an automatic EDA operation.
            summary["saved_record_invalid"] = True
    atlas = None
    if not compare and manifest["format"] in pcb_delivery.WITH_ATLAS:
        # _verified checked every byte against an independent native rebuild,
        # including older atlases. No scripts from the received bundle run here.
        with ZipFile(BytesIO(raw)) as bundle:
            atlas = bundle.read(pcb_atlas.FILE).decode("utf8")
    return summary, pcb_changes.from_verified(*verified) if compare else atlas


def inspect(stream, length, headers, *, previous=None):
    """Use only the bytes and independent checksums, never filenames or local paths."""
    size = int(headers.get("X-ALECE-First-Size", "0"))
    second = length - size
    limit = pcb_delivery.MAX_BYTES
    require(
        0 < size <= limit and 0 <= second <= limit,
        "每份资料包须在 128 MB 以内且不能为空。",
    )
    first_sha = headers.get("X-ALECE-First-SHA256", "")
    second_sha = headers.get("X-ALECE-Second-SHA256")
    second_receipt = headers.get("X-ALECE-Second-Receipt")
    require(
        pcb_delivery.HASH.fullmatch(first_sha)
        and (
            (second > 0 and second_sha and pcb_delivery.HASH.fullmatch(second_sha))
            or (second == 0 and second_sha is None and second_receipt is None)
        ),
        "请核对每份原始回执中的 64 位 SHA-256。",
    )
    a, before = _one(
        stream,
        size,
        first_sha,
        "第一份资料" if second else "资料包",
        bool(second),
        headers.get("X-ALECE-First-Receipt"),
        previous(first_sha) if previous and not second else None,
    )
    result = {"status": "verified", "order_ready": False, "packages": [a]}
    if not second and before is not None:
        result["atlas"] = before
    if second:
        b, after = _one(stream, second, second_sha, "第二份资料", True, second_receipt)
        result["packages"].append(b)
        report = pcb_changes.compare(before, after)
        result["difference"] = {
            "summary": {
                "schematics_identical": report["schematics_identical"],
                "panel_identical": report["panel_identical"],
                "ground_identical": report["ground"]["identical"],
                "lettering": len(report["lettering"])
                if report["lettering"] is not None
                else None,
                **{
                    k: len(report[k])
                    for k in (
                        "materials",
                        "placements",
                        "mounts",
                        "stencils",
                        "routing",
                    )
                },
                "connections": {k: len(v) for k, v in report["connections"].items()},
            },
            "html": pcb_changes.render(report),
            "json": report,
        }
    return result


class Receiver:
    """No ZIP is cached. Confirm a single previously verified file for one read session."""

    def __init__(self, parent):
        self.parent = parent / "pcb-reopens"
        self.lock = threading.Lock()
        self.pending = None
        self.last = self._recent()

    def _recent(self):
        """Until a matching ZIP is supplied, show a location, never a saved verdict."""
        try:
            if self.parent.resolve() != self.parent or not self.parent.is_dir():
                return None
            folder = max(
                (f for f in self.parent.iterdir() if SESSION.fullmatch(f.name)),
                default=None,
            )
            if folder is None or folder.resolve() != folder or not folder.is_dir():
                return None
            failed = (folder / "failed.json").exists()
            name = "failed.json" if failed else "receipt.json"
            saved = json.loads(
                pcb_delivery._bytes(folder / name, 64_000),
                object_pairs_hook=pcb_reopen._unique,
            )
            sha = saved["sha256"]
            require(pcb_delivery.HASH.fullmatch(sha), "复验记录缺少摘要")
            state = {
                "id": folder.name,
                "sha256": sha,
                "state": "saved",
                "order_ready": False,
            }
            if failed or not (folder / "reopen.json").is_file():
                state.update(state="failed", message=FAILED)
            return state
        except (OSError, KeyError, TypeError, ValueError, RecursionError):
            return None

    def _previous(self, sha):
        with self.lock:
            last = self.last
            if last and last["state"] in ("review", "saved") and last["sha256"] == sha:
                folder = self.parent / last["id"]
                # While rechecking, do not expose an earlier, possibly stale report.
                self.last = {**last, "state": "saved"}
                self.last.pop("report", None)
                return folder
        return None

    def inspect(self, stream, length, headers):
        with self.lock:
            self.pending = None
        data = inspect(stream, length, headers, previous=self._previous)
        self.offer(data)
        return data

    def discard(self, ticket):
        with self.lock:
            if self.pending and self.pending[0] == ticket:
                self.pending = None
        return {"discarded": True}

    def offer(self, result):
        packages = result["packages"]
        with self.lock:
            self.pending = None
            if len(packages) != 1 or result["status"] != "verified":
                return
            receipt = packages[0]["receipt"]
            last = self.last
            if (
                last
                and last["state"] == "saved"
                and last["sha256"] == receipt["sha256"]
            ):
                if "saved_report" in packages[0]:
                    self.last = {
                        **last,
                        "state": "review",
                        "historical": True,
                        "report": packages[0]["saved_report"],
                    }
                elif packages[0].get("saved_record_invalid"):
                    self.last = {
                        **last,
                        "state": "failed",
                        "message": "原包核对通过，但上次复验目录中的文件不全或与记录不符。",
                    }
            if receipt.get("format") in pcb_delivery.WITH_USB:
                token = secrets.token_hex(24)
                self.pending = (token, receipt["sha256"], receipt["bytes"])
                result["reopen_ticket"] = token

    def status(self, folder=None):
        with self.lock:
            latest = self.last
        if folder is not None:
            require(
                latest and latest["id"] == folder and latest["state"] == "review",
                "请选择本次已通过的独立重开记录。",
            )
            dest = self.parent / latest["id"]
            require(
                os.name == "nt" and dest.resolve() == dest and dest.is_dir(),
                "复验目录不可用。",
            )
            os.startfile(dest)
        return {"last": latest}

    def copy_project(self, stream, length, headers):
        """Never make the saved LCEDA check itself the user's editing directory."""
        from . import pcb_edit

        with self.lock:
            last = self.last
            require(
                last
                and last["state"] == "review"
                and headers.get("X-ALECE-Reopen") == last["id"]
                and headers.get("X-ALECE-Confirm") == "editable-copy"
                and 0 < length <= pcb_delivery.MAX_BYTES,
                "请先核对资料包和本机重开记录。",
            )
            folder = self.parent / last["id"]
        raw = stream.read(length)
        require(
            len(raw) == length and pcb_delivery.digest(raw) == last["sha256"],
            "所选资料包与本次重开不一致，未创建编辑副本。",
        )
        return pcb_edit.local(self.parent.parent, raw, last["sha256"], previous=folder)

    def start(self, stream, length, headers):
        with self.lock:
            require(
                not self.last or self.last["state"] != "running",
                "请等待已开始的重开检查完成。",
            )
            require(self.pending is not None, "请先单独核对一份资料包。")
            token, expected, size = self.pending
            require(
                headers.get("X-ALECE-Ticket") == token,
                "核对结果已更新。没有启动 EDA。",
            )
            if headers.get("X-ALECE-Confirm") != "trusted-copy" or length != size:
                self.pending = None
                raise ValueError("未确认来源或资料包已变化。没有启动 EDA。")
        try:
            raw = stream.read(size)
            require(
                len(raw) == size and pcb_delivery.digest(raw) == expected,
                "资料包已变化。没有启动 EDA。",
            )
        except (ValueError, OSError):
            self.discard(token)
            raise
        with self.lock:
            require(
                self.pending == (token, expected, size),
                "核对结果已更新。没有启动 EDA。",
            )
            self.pending = None
            require(
                not self.last or self.last["state"] != "running",
                "已有重开检查正在进行。",
            )
            uid = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(5)
            folder = self.parent / uid
            require(
                folder.resolve() == folder and not folder.exists(), "复验目录已变化。"
            )
            state = {
                "id": uid,
                "sha256": expected,
                "state": "running",
                "order_ready": False,
            }
            worker = threading.Thread(
                target=copy_context().run,
                args=(self._run, folder, raw, state),
                daemon=False,
            )
            worker.start()
            self.last = state
            return state

    def _run(self, folder, raw, state):
        outcome = {**state, "state": "failed"}
        try:
            verified = pcb_reopen.reopen_bytes(raw, state["sha256"], folder)
            outcome = {**state, "state": "review", "report": verified}
        except Exception as exc:  # noqa: BLE001 - isolate tool failure from the current project
            outcome["message"] = FAILED
            try:
                if folder.resolve() == folder:
                    folder.mkdir(parents=True, exist_ok=True)
                    write(
                        folder / "failed.json",
                        {
                            **outcome,
                            "exception": type(exc).__name__,
                            "reason": str(exc)[:400]
                            if isinstance(exc, ValueError)
                            else None,
                        },
                    )
            except (OSError, ValueError):
                outcome["message"] = (
                    "重开检查未完成，复验记录也未能写入。请检查磁盘与 EDA 会话状态。"
                )
        finally:
            with self.lock:
                self.last = outcome
