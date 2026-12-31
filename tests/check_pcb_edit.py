"""Use actual delivered files and an independent LCEDA read session, never a stub."""

import os
import secrets
import shutil
import subprocess
import sys
import threading
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from alece import pcb_delivery, pcb_edit, pcb_reopen, system_preflight, workbench
from alece.workflow import read

from .check_pcb_explorer import hashes


def run(output, source, record):
    output.mkdir()
    review = system_preflight.location(source)
    before = [hashes(p) for p in (source, review, record)]
    root = output / "runs"
    study = root / "workbench" / source.name
    copied = system_preflight.location(study)
    shutil.copytree(source, study)
    shutil.copytree(review, copied)
    uid = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(5)
    saved = root / "pcb-reopens" / uid
    shutil.copytree(record, saved)
    folder = pcb_delivery.location(copied)
    receipt = read(folder / "receipt.json")
    version, sha = receipt["version"], receipt["sha256"]
    (archive,) = folder.glob("*-review.zip")
    raw = archive.read_bytes()
    verified = pcb_delivery._verified(raw, sha)
    assert pcb_reopen.audit_record(raw, verified, saved)["sha256"] == sha
    manifest = verified[1]
    with ZipFile(archive) as z:
        originals = {
            Path(k): z.read(k) for k in manifest["files"] if k.startswith("project/")
        }
    assert len(originals) == manifest["board"]["pages"] + 4

    def rejects(func, *args, **kwargs):
        try:
            func(*args, **kwargs)
        except (ValueError, workbench.Notice) as exc:
            print("Rejected", str(exc)[:120])
        else:
            raise AssertionError("Unexpectedly created a copy")

    def verify_copy(dest):
        note = read(dest / "source.json")
        assert note["source"] == receipt and note["checked_after_edits"] is False
        assert note["order_ready"] is False and note["entry"] == manifest["entry"]
        assert note["original_files"] == {
            key: value
            for key, value in manifest["files"].items()
            if key.startswith("project/")
        }
        assert {f.relative_to(dest) for f in dest.rglob("*") if f.is_file()} == (
            set(originals) | {Path("source.json")}
        )
        for name, data in originals.items():
            assert (dest / name).read_bytes() == data
            assert not (dest / name).samefile(saved / name)
            assert not (dest / name).samefile(study / "core" / name)
        pcb_reopen._unchanged(dest, manifest)

    target = output / "existing"
    rejects(pcb_edit.create, raw, "0" * 64, target)
    rejects(pcb_edit.create, raw, sha, target, version="0" * 64)
    rejects(pcb_edit.create, raw[:-1], sha, target)
    assert not target.exists()
    target.mkdir()
    (target / "unrelated.txt").write_text("keep", encoding="utf8")
    rejects(pcb_edit.create, raw, sha, target)
    assert (target / "unrelated.txt").read_text("utf8") == "keep"
    with workbench.LocalApp(root, output / "prefs") as app:
        desk = app.desk
        desk.configure("standard", "deepseek", True)
        rejects(desk.copy_pcb_project, source.name, "0" * 64, sha)
        rejects(desk.copy_pcb_project, source.name, version, "0" * 64)
        rejects(desk.pcb_edit_folder, "../workbench")
        headers = {"X-ALECE-Reopen": uid, "X-ALECE-Confirm": "editable-copy"}
        received = desk.receiver.copy_project
        rejects(received, BytesIO(raw), len(raw), headers)
        assert not (root / "pcb-edits").exists()
        worker = threading.Thread(target=app.serve_forever, daemon=True)
        worker.start()
        try:
            env = {
                k: v
                for k, v in os.environ.items()
                if not k.upper().endswith("_API_KEY") and "TOKEN" not in k.upper()
            }
            subprocess.run(
                [
                    "node",
                    str(Path(__file__).with_suffix(".cjs")),
                    str(output),
                    study.name,
                    str(archive),
                    sha,
                ],
                env={**env, "DESK_PAGE": app.url},
                check=True,
                timeout=200,
            )
        finally:
            app.shutdown()
            worker.join(3)
        first, second = [
            root / "pcb-edits" / item["id"] for item in read(output / "copies.json")
        ]
        for dest in (first, second):
            verify_copy(dest)
        assert not (first / manifest["entry"]).samefile(second / manifest["entry"])
        assert [hashes(p) for p in (study, copied, saved)] == before
        rejects(received, BytesIO(raw), len(raw), {})
        rejects(received, BytesIO(raw[:-1]), len(raw), headers)
        rejects(received, BytesIO(raw + b"!"), len(raw) + 1, headers)
        rejects(received, BytesIO(raw), len(raw), {**headers, "X-ALECE-Reopen": "x"})
        # Change only disposable files. Copies, source and read session are distinct.
        damaged = output / "damaged"
        shutil.copytree(second, damaged)
        (damaged / manifest["entry"]).write_bytes(b"changed")
        rejects(pcb_reopen._unchanged, damaged, manifest)
        (saved / manifest["entry"]).write_bytes(b"changed")
        rejects(received, BytesIO(raw), len(raw), headers)
        archive.write_bytes(raw + b"changed")
        rejects(desk.copy_pcb_project, source.name, version, sha)
        assert len(list((root / "pcb-edits").iterdir())) == 2
        verify_copy(first)
        verify_copy(second)
    assert before == [hashes(p) for p in (source, review, record)]
    print("All copies and rejection paths checked against original files", sha)


if __name__ == "__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
