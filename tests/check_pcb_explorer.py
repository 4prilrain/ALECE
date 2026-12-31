"""Open a copy of a previously verified study in the actual desktop UI."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from alece import acceptance_review, pcb_atlas, system_preflight, workbench
from alece.workflow import read


def hashes(root):
    return {
        file.relative_to(root): hashlib.sha256(file.read_bytes()).hexdigest()
        for file in root.rglob("*")
        if file.is_file()
    }


def run(output, source):
    output.mkdir()
    review = system_preflight.location(source)
    original, exported = hashes(source), hashes(review)
    with TemporaryDirectory() as scratch:
        folder = Path(scratch).resolve()
        root = folder / "runs"
        study = root / "workbench" / source.name
        shutil.copytree(source, study)
        copied = system_preflight.location(study)
        shutil.copytree(review, copied)
        version = read(study / "study.json")["version"]
        with workbench.LocalApp(root, folder / "prefs") as app:
            desk = app.desk
            desk.configure("standard", "deepseek", True)
            project = desk.result(study.name, version)
            package = project["preflight"]["package"]
            assert package["status"] == "verified"
            from alece import pcb_delivery

            zipfile = pcb_delivery.location(copied) / package["filename"]
            sha = package["sha256"]

            def reject(v, key):
                try:
                    desk.pcb_explorer(study.name, v, key)
                except workbench.Notice as exc:
                    print("Refused stale input", str(exc))
                else:
                    raise AssertionError("Accepted unverified view")

            reject("0" * 64, sha)
            reject(version, "0" * 64)
            with ZipFile(zipfile) as bundle:
                page = bundle.read(pcb_atlas.FILE)
                manifest = bundle.read(pcb_delivery.INDEX)
            view = desk.pcb_explorer(study.name, version, sha)
            assert view["page"] == pcb_atlas.desk_body(page)
            assert view["version"] == version and view["sha256"] == sha
            assert ' style="' not in view["page"]
            decision = read(study / "decision.json")
            record = decision["system_record"]
            actions = view.get("actions")
            spec = decision["spec"]
            if spec.get("layout_version") == 17 and spec.get("control_panel", {}).get(
                "refs"
            ):
                assert actions and actions["physical_verified"] is False
                assert set(actions["inputs"]) == set(spec["control_panel"]["refs"])
                assert actions.get("states") == record.get("program")
                assert "description" not in actions
            entry = record["model_reviews"][-1]
            expectations = []
            if entry.get("draft_checks", 0) >= 11:
                for row in sorted(
                    entry["response"]["coverage"], key=lambda r: r["check"]
                ):
                    key = row["check"]
                    goal = record["plan"]["checks"][key - 1]
                    assert row["quote"] in record["description"]
                    assert row["evidence"].encode() not in page + manifest
                    assert goal.encode() not in page + manifest
                    expectations.append(
                        [
                            row["quote"],
                            goal,
                            row["evidence"],
                            row["extra"],
                            acceptance_review.ORIGINS[row["origin"]],
                        ]
                    )
                wrong = json.loads(manifest)
                wrong["acceptance"][0]["origin"] = "unknown"
                try:
                    acceptance_review.desk_checks(decision, wrong)
                except ValueError:
                    pass
                else:
                    raise AssertionError("Accepted a different review attribution")
            checks = folder / "expectations.json"
            steps = decision.get("pcb_revision", {}).get("steps", [])
            drawing = read(study / "core/compose.json")
            checks.write_text(
                json.dumps(
                    {
                        "expected": expectations,
                        "nativeFormat": project["preflight"].get("native_format"),
                        "actions": actions,
                        "edits": [step["text"] for step in steps],
                        "transfer": drawing.get("transfer", {}).get("flag"),
                        "retained": drawing.get("keptRouting", False),
                        "reuse": drawing.get("reusedComponents", False),
                    }
                ),
                "utf8",
            )
            (output / "manifest.json").write_bytes(manifest)
            worker = threading.Thread(target=app.serve_forever, daemon=True)
            worker.start()
            try:
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if not k.upper().endswith("_API_KEY") and "TOKEN" not in k.upper()
                }
                command = [
                    "node",
                    str(Path(__file__).with_suffix(".cjs")),
                    str(output),
                    study.name,
                    str(checks),
                ]
                subprocess.run(
                    command,
                    env={**env, "DESK_PAGE": app.url},
                    check=True,
                    timeout=240,
                )
            finally:
                app.shutdown()
                worker.join(3)
            assert hashes(source) == hashes(study) == original
            assert hashes(review) == hashes(copied) == exported
            # Damage only the temporary copy, after the successful viewing.
            with zipfile.open("ab") as dest:
                dest.write(b"changed")
            reject(version, sha)
    assert hashes(source) == original and hashes(review) == exported
    print("Verified local explorer and unchanged project", version)


if __name__ == "__main__":
    run(*(Path(p).resolve() for p in sys.argv[1:]))
