"""Exercise a real older ground-path failure on private copies only."""

import argparse
import json
import shutil
import tempfile
from copy import deepcopy
from pathlib import Path

from alece import cam_review, providers, system_export, system_preflight, workbench
from alece.workflow import read
from tests.check_pcb_delivery import snapshot


def check(source):
    origin = system_preflight.location(source)
    version = read(source / "study.json")["version"]
    old = system_preflight.status(source, version)
    assert system_preflight.can_recheck_ground(old)
    assert read(source / "decision.json")["pcb_files"] is True
    untouched = snapshot(source), snapshot(origin)
    with tempfile.TemporaryDirectory() as name, providers.measure() as usage:
        tmp = Path(name).resolve()
        desk = workbench.Desk(tmp, tmp / "prefs")
        project = shutil.copytree(source, desk.projects / source.name)
        root = system_preflight.location(project)
        shutil.copytree(origin, root)
        seal = root / "native/closed-export.json"
        baseline = seal.read_bytes()
        decision = project / "decision.json"
        original = decision.read_bytes()
        for failure in ("opt-out", "seal missing", "seal changed"):
            if failure == "opt-out":
                decision.write_text(
                    json.dumps({**read(decision), "pcb_files": False}), "utf8"
                )
            elif failure == "seal missing":
                seal.unlink()
            else:
                seal.write_text("{}", "utf8")
            before = snapshot(root)
            if failure == "opt-out":
                assert system_preflight.resume(project, version) == old
            else:
                assert desk.result(project.name, version)["preflight"] == old
            assert snapshot(root) == before
            decision.write_bytes(original)
            seal.write_bytes(baseline)
        assert (snapshot(project), snapshot(root)) == untouched
        print("Refused opt-out, absent or changed export closure", flush=True)
        result = desk.result(project.name, version)["preflight"]
        assert result["status"] == "review" and result["order_ready"] is False, result[
            "failed"
        ]
        assert result["package"]["status"] == "verified"
        updated = system_preflight.location(project)
        assert (
            updated.parent == root
            and updated.name == f"r{system_export.REVIEW_REVISION}"
        )
        assert system_export.closed_export(
            project, updated / "native", version
        ) == read(seal)
        assert (updated / "native/events.jsonl").read_bytes() == (
            root / "native/events.jsonl"
        ).read_bytes()
        receipt = snapshot(root)
        assert all(receipt[k] == v for k, v in untouched[1].items())
        assert desk.result(project.name, version)["preflight"] == result
        assert (
            not usage
            and snapshot(project) == untouched[0]
            and snapshot(root) == receipt
        )
        print(
            "One local review, no model call or new editor session",
            result["package"],
            flush=True,
        )
        native = updated / "native"
        paths = read(native / "review.json")["cam"]["ground"]["bridges"]
        obs = read(project / "core/observe.json")
        raw = (native / "gerber.zip").read_bytes()
        size = result["board_mm"]
        cam_review.verify_boundaries(raw, obs, size, paths, thermal=True)
        found = 0
        for i, path in enumerate(paths):
            if "thermal" not in path:
                continue
            for j, end in enumerate(path["thermal"]["ends"]):
                for field in ("spoke", "edge", "margin_mm", "strip_mm", "arc_disk_mm"):
                    if field not in end:
                        continue
                    bad = deepcopy(paths)
                    edge = bad[i]["thermal"]["ends"][j]
                    if field == "arc_disk_mm":
                        del edge[field]
                    elif field == "strip_mm":
                        edge[field][0][0] += 0.001
                    else:
                        edge[field] += 1
                    try:
                        cam_review.verify_boundaries(raw, obs, size, bad, thermal=True)
                    except ValueError as exc:
                        assert "热焊盘" in str(exc), exc
                        found += 1
                    else:
                        raise AssertionError(field)
        assert found and not usage
        print("Rejected", found, "modified thermal evidence records")
    assert (snapshot(source), snapshot(origin)) == untouched


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", type=Path, nargs="+")
    for path in parser.parse_args().study:
        check(path.resolve(strict=True))
