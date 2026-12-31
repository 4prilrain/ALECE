"""Recheck an actual routed LCEDA study. Work only on private temporary copies."""

import argparse
import hashlib
import json
import shutil
import tempfile
import zipfile
from pathlib import Path

from alece import board_study, pcb_delivery, system_preflight, workbench
from alece.workflow import read


def snapshot(root):
    return {
        f.relative_to(root): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in root.rglob("*")
        if f.is_file()
    }


def refused(raw, expected=None):
    try:
        pcb_delivery.verify(raw, expected or pcb_delivery.digest(raw))
    except ValueError:
        return 1
    raise AssertionError("accepted a damaged or incomplete package")


def check(source):
    origin = system_preflight.location(source)
    untouched = snapshot(source), snapshot(origin)
    version = read(source / "study.json")["version"]
    assert board_study.result(source, version)["study"]["routing_complete"]
    with tempfile.TemporaryDirectory() as name:
        tmp = Path(name).resolve()
        desk = workbench.Desk(tmp, tmp / "prefs")
        copy = shutil.copytree(source, desk.projects / source.name)
        root = system_preflight.location(copy)
        shutil.copytree(
            origin,
            root,
            ignore=shutil.ignore_patterns("pcb-delivery*", ".pcb-review-*.partial"),
        )
        native = root / "native"
        checked = snapshot(copy), snapshot(native), snapshot(root / "files")
        # Simulate only a partial file write, not a CLI or model response.
        partial = root / ".pcb-review-aborted.partial"
        partial.mkdir()
        (partial / "receipt.json").write_bytes(b"{")
        assert system_preflight.status(copy, version)["can_package"]
        result = desk.rebuild_pcb_package(copy.name, version)
        saved = result["package"]
        assert result["status"] == "review" and saved["status"] == "verified"
        assert result == desk.rebuild_pcb_package(copy.name, version)
        assert saved["version"] == version and not saved["order_ready"]
        folder = pcb_delivery.location(root)
        path = folder / saved["filename"]
        raw = path.read_bytes()
        assert pcb_delivery.inspect_file(path, saved["sha256"])["version"] == version
        with zipfile.ZipFile(path) as z:
            pieces = {p: z.read(p) for p in z.namelist()}
            manifest = json.loads(pieces[pcb_delivery.INDEX])
            assert set(pieces) == pcb_delivery.paths(manifest) | {pcb_delivery.INDEX}
            for name, directory in (
                ("project", copy / "core/project"),
                ("manufacturing", root / "files"),
            ):
                assert {
                    Path(k).relative_to(name): pcb_delivery.digest(data)
                    for k, data in pieces.items()
                    if k.startswith(name + "/")
                } == snapshot(directory)
            assert not any(
                "decision.json" in k or "transcript" in k or "prefs" in k
                for k in pieces
            )
        count = refused(raw, "0" * 64) + refused(raw[:-64])
        for key, value in pieces.items():
            others = {k: v for k, v in pieces.items() if k != key}
            count += refused(pcb_delivery._zip(others))
            count += refused(pcb_delivery._zip({**others, key: value + b" "}))
        count += refused(pcb_delivery._zip({**pieces, "../extra": b"x"}))
        for flag in ("order_ready", "stock_verified", "physical_verified"):
            altered = pcb_delivery.encode({**manifest, flag: True})
            count += refused(pcb_delivery._zip({**pieces, pcb_delivery.INDEX: altered}))
        path.write_bytes(raw[:-4])
        damaged = snapshot(folder)
        broken = system_preflight.status(copy, version)
        assert broken["status"] == "review" and broken["can_package"]
        assert broken["package"]["status"] == "changed"
        regenerated = desk.rebuild_pcb_package(copy.name, version)
        second = pcb_delivery.location(root)
        assert second != folder and regenerated == result
        assert (second / path.name).read_bytes() == raw
        assert snapshot(folder) == damaged
        assert (partial / "receipt.json").read_bytes() == b"{"
        assert checked == (snapshot(copy), snapshot(native), snapshot(root / "files"))
        (second / "receipt.json").write_bytes(b"{")
        assert desk.rebuild_pcb_package(copy.name, version) == result
        third = pcb_delivery.location(root)
        assert third not in (folder, second)
        assert (second / "receipt.json").read_bytes() == b"{"
        assert (third / path.name).read_bytes() == raw
        for bad_version in ("", "1" * 64):
            try:
                desk.rebuild_pcb_package(copy.name, bad_version)
            except workbench.Notice:
                continue
            raise AssertionError("version check missing")
        (root / "files/bom.csv").write_bytes(b"changed")
        assert system_preflight.status(copy, version)["status"] == "changed"
        try:
            desk.rebuild_pcb_package(copy.name, version)
        except workbench.Notice:
            pass
        else:
            raise AssertionError("repackaged a changed manufacturing file")
        assert third == pcb_delivery.location(root)
        assert checked[:2] == (snapshot(copy), snapshot(native))
    assert untouched == (snapshot(source), snapshot(origin))
    print(source.name, version, "mutations refused", count, "recovered twice", saved)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", type=Path, nargs="+")
    for path in parser.parse_args().study:
        check(path.resolve(strict=True))
