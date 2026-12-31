"""Exercise a fresh desk with two real closed deliveries and their own receipts."""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from alece import pcb_atlas, pcb_changes, pcb_delivery, workbench
from alece.workflow import read


def run(output, first, second):
    output.mkdir()
    pairs = []
    for path in (first, second):
        receipt = read(path.parent / "receipt.json")
        assert pcb_delivery.inspect_file(path, receipt["sha256"]) == receipt
        pairs.append(receipt)
    assert pairs[0]["sha256"] != pairs[1]["sha256"]
    with TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        with workbench.LocalApp(home / "runs", home / "settings") as app:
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
                        str(first),
                        str(second),
                    ],
                    env={**env, "DESK_PAGE": app.url},
                    timeout=180,
                    check=True,
                )
            finally:
                app.shutdown()
                worker.join(3)
            assert not app.desk.home()["items"]
            assert app.desk.receiver.pending is None
            assert not any(home.rglob("*.epcb2")) and not any(home.rglob("*.eprj3"))
    summary = read(output / "summary.json")
    assert not summary["order_ready"] and len(summary["packages"]) == 2
    single = read(output / "single.json")
    assert single["packages"] == summary["packages"][:1]
    assert "reopen_ticket" not in single and "reopen_ticket" not in summary
    assert "atlas" not in single
    if pairs[0]["format"] in pcb_delivery.WITH_ATLAS:
        with ZipFile(first) as bundle:
            assert (output / "atlas.html").read_bytes() == bundle.read(pcb_atlas.FILE)
    for p, r, file in zip(summary["packages"], pairs, (first, second), strict=True):
        assert p["receipt"] == r == pcb_delivery.inspect_file(file, r["sha256"])
        with ZipFile(file) as bundle:
            manifest = json.loads(bundle.read("manifest.json"))
            assert p.get("repairs") == manifest.get("repairs")
            assert p.get("silk") == manifest.get("silk")
            assert p.get("assembly_plan") == manifest.get("assembly_plan")
        assert (
            not p["reopened"] and not p["physical_verified"] and not p["stock_verified"]
        )
    expected = pcb_changes.run(
        first, pairs[0]["sha256"], second, pairs[1]["sha256"], output / "direct"
    )
    letters = expected["lettering"]
    assert (letters is not None) == all("silk" in p for p in summary["packages"])
    assert summary["difference"]["lettering"] == (
        len(letters) if letters is not None else None
    )
    assert json.loads((output / "difference.json").read_bytes()) == read(
        output / "direct/changes.json"
    )
    assert (output / "difference.html").read_bytes() == (
        output / "direct/index.html"
    ).read_bytes()
    print("Both downloads agree with the CLI, no new projects", expected["format"])


if __name__ == "__main__":
    run(*(Path(a).resolve() for a in sys.argv[1:]))
