"""Make a separate LCEDA working directory without changing the verified evidence."""

import json
import secrets
from datetime import UTC, datetime
from io import BytesIO
from zipfile import ZipFile

from . import pcb_delivery, pcb_reopen
from .circuit import require


def create(raw, expected, root, *, version=None, previous=None):
    """Verify once in memory. Never extract a guessed path or overwrite prior edits."""
    verified = pcb_delivery._verified(raw, expected)
    receipt, manifest, _, _ = verified
    require(
        manifest["format"] in pcb_delivery.WITH_USB
        and (version is None or version == receipt["version"]),
        "请选择当前已核验、包含逐脚记录的 PCB 资料包。",
    )
    if previous is not None:
        pcb_reopen.audit_record(raw, verified, previous)

    require(
        root.resolve() == root and not root.exists(),
        "编辑副本需要全新的本机目录，已有内容不会被覆盖。",
    )
    with ZipFile(BytesIO(raw)) as z:
        identity = pcb_reopen._identity(manifest, z.read)
        root.mkdir(parents=True, exist_ok=False)
        stage = root / ".preparing"
        stage.mkdir()
        pcb_reopen._copy(stage, manifest, z.read)
        pcb_reopen._unchanged(stage, manifest)
        require(
            pcb_reopen._identity(manifest, lambda key: (stage / key).read_bytes())
            == identity,
            "编辑副本中原理图、PCB 或拼板的关联与原版不一致。",
        )

    files = {k: v for k, v in manifest["files"].items() if k.startswith("project/")}
    note = {
        "source": receipt,
        "entry": manifest["entry"],
        "original_files": files,
        "order_ready": False,
        "checked_after_edits": False,
    }
    with (root / "source.json").open("x", encoding="utf8") as out:
        json.dump(note, out, ensure_ascii=False, indent=2)
    # Expose the complete directory together, only after checking every document.
    source, target = stage / "project", root / "project"
    require(
        source.resolve() == source
        and target.resolve() == target
        and not target.exists(),
        "编辑副本目录已变化，已停止。",
    )
    source.rename(target)
    stage.rmdir()
    pcb_reopen._unchanged(root, manifest)
    return {
        "status": "copied",
        "entry": manifest["entry"],
        "version": receipt["version"],
        "sha256": expected,
        "files": len(files),
        "pages": manifest["board"]["pages"],
        "order_ready": False,
        "checked_after_edits": False,
    }


def local(parent, raw, expected, **context):
    """A new copy per explicit request. No client-supplied path or editor launch."""
    uid = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(5)
    root = parent / "pcb-edits" / uid
    return {**create(raw, expected, root, **context), "id": uid}
