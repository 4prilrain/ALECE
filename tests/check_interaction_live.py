"""Opt-in, real loopback inference through Desk. Never supply or replay a plan."""

import argparse
import base64
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

from alece import controllers, providers
from alece.workbench import Desk, Notice


def record(root, name, value):
    (root / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), "utf8")


def conversation(desk, root, args, provider):
    context = {}
    for i in range(1, len(args.turn) + 1):
        text = "；补充：".join(args.turn[:i])
        with providers.measure() as calls:
            try:
                preview = desk.preview(
                    text, provider=provider, work_mode=args.mode, **context
                )
            finally:
                record(root, f"calls-{i}.json", calls)
        record(
            root,
            f"turn-{i}.json",
            {k: v for k, v in preview.items() if k not in ("ticket", "save_key")},
        )
        for n, call in enumerate(calls):
            if call["provider"] != provider or call["requested"] != args.model:
                raise SystemExit("Provider or requested model changed")
            if call["returned"] != args.model:
                raise SystemExit("Missing or mismatched returned model")
            if call["status"] != "ok" and not (
                call["status"] in {"schema", "length", "format"}
                and any(
                    c["stage"] == call["stage"] and c["status"] == "ok"
                    for c in calls[n + 1 :]
                )
            ):
                raise SystemExit("Model stage did not recover")
        if any(c["stage"] == "implementation_review" for c in calls):
            raise SystemExit("Unexpected controller substitution review")
        if not calls:
            raise SystemExit("Missing real inference")
        key = preview.get("ticket") or preview.get("save_key")
        saved = desk.drafts[key][0] if key in desk.drafts else desk.concepts.get(key)
        if not saved or saved["description"] != text:
            raise SystemExit("User input changed or was not preserved")
        print(
            i,
            [(c["stage"], c["status"], c["elapsed_ms"]) for c in calls],
            preview.get("product") or preview["message"],
            flush=True,
        )
        if hardware := preview.get("hardware"):
            if controllers.retired(hardware["mpn"]) or preview.get("initial_hardware"):
                raise SystemExit("Retired or substituted controller")
            if "hardware_architecture" not in {c["stage"] for c in calls}:
                raise SystemExit("Missing hardware decision")
            print(hardware, flush=True)
        if preview.get("product"):
            if not {"system_outline", "interaction_graph"} <= {
                c["stage"] for c in calls
            }:
                raise SystemExit("Missing interaction model call")
            context = {"product_source": preview["ticket"]}
        elif preview.get("architecture"):
            context = {"continuation": preview["save_key"]}
        else:
            raise SystemExit(preview["message"])
    if args.architecture_only:
        if not hardware or (
            args.expect_mpn and hardware["mpn"] != args.expect_mpn.upper()
        ):
            raise SystemExit("Missing or mismatched controller")
        if not preview.get("product") and (
            preview.get("ticket") or preview.get("auto_draw")
        ):
            raise SystemExit("Unexpected drawing ticket for unbound architecture")
        if args.lookup:
            if not preview.get("architecture"):
                raise SystemExit("Generic architecture expected")
            result = desk.find_parts(
                preview["save_key"], provider=provider, for_design=True
            )
            record(root, "lookup.json", result["parts"])
            rows = result["parts"]["results"]
            print([(r["mpn"], r["status"]) for r in rows], flush=True)
            from alece import design_agent

            if not any(
                r.get("part", {}).get("mpn", "").upper() == hardware["mpn"]
                and design_agent.supported(r)
                for r in rows
            ):
                raise SystemExit("Selected controller not confirmed in LCEDA")
            if args.wiring:
                proposal = desk.prepare_study(result["save_key"], provider=provider)
                record(
                    root,
                    "wiring.json",
                    {k: v for k, v in proposal.items() if k != "ticket"},
                )
                if proposal["type"] != "graph" or not any(
                    hardware["mpn"] in line.upper() for line in proposal["connections"]
                ):
                    raise SystemExit("Controller missing in wiring preview")
                print("Wiring preview:", proposal["parts"], "parts, no CAD write")
        return
    if not preview.get("product") or preview["state"] != "confirm":
        raise SystemExit("No complete product preview")
    if not args.build:
        return
    job = desk.start(preview["ticket"])
    deadline = time.monotonic() + 1200
    while job["state"] == "building":
        if time.monotonic() >= deadline:
            raise SystemExit("Timed out; inspect the native session before another run")
        time.sleep(1)
        job = desk.progress(job["id"])
    if job["state"] != "review":
        raise SystemExit(job["message"])
    result = desk.result(job["id"])
    audit = result["audit"]
    print(job["id"], audit, flush=True)
    if (
        audit["blockers"]
        or not audit["exported"]
        or not audit["solid"]
        or audit["case_check"] != "passed"
    ):
        raise SystemExit("Build did not pass native export and solid checks")
    if args.delivery:
        fit = audit["assembly"]
        if (
            fit["status"] not in ("screened", "incomplete")
            or fit["matched"] != fit["expected"]
            or fit["render"] != "rendered"
            or len(result["views"]) != 2
            or audit["cam"]["status"] not in ("screened", "review")
            or not {"GTL", "GBL", "GKO"} <= result["layers"].keys()
            or audit["runtime"] != "bundled"
            or audit["order_ready"]
            or audit["cam_verified"]
        ):
            raise SystemExit("Missing delivery evidence or incorrect signoff")
    if args.mx_models:
        if not result.get("mx_binding", {}).get("available"):
            raise SystemExit("No verified native MX model bindings")
        # Only after the last inference: exercise the local library in this
        # run's isolated profile. No paths or files go to the model provider.
        library = desk.settings.path.parent / "models"
        library.mkdir()
        selected = {}
        for role, path in zip(("switch", "cap"), args.mx_models, strict=True):
            if (
                path.suffix.lower() not in (".step", ".stp")
                or path.stat().st_size > 16_000_000
            ):
                raise SystemExit(
                    "Expected switch and cap STEP files of at most 16 MB each"
                )
            raw = path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            (library / f"{role}-{digest}-{path.name[:72]}.step").write_bytes(raw)
            selected[role] = digest
        actual = desk.external_step(job["id"], args.mode, selected)
        report = actual["report"]
        print(report)
        (root / "key-area.zip").write_bytes(
            base64.b64decode(actual["zip"], validate=True)
        )
        mx = result["panel"]["mx"]
        if not report["fit"]["clearance_passed"] or report["fit"]["native_sockets"] != (
            mx["count"] if mx["socket"] else 0
        ):
            raise SystemExit("Key-area interference or missing native sockets")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--turn", action="append", required=True)
    parser.add_argument("--mode", choices=("standard", "super"), default="standard")
    parser.add_argument(
        "--build",
        action="store_true",
        help="Authorize one new LCEDA project and FreeCAD solids after the last turn",
    )
    parser.add_argument(
        "--mx-models",
        nargs=2,
        type=Path,
        metavar=("SWITCH", "CAP"),
        help="Check two trusted local STEP files against the new native board and write key-area.zip",
    )
    parser.add_argument(
        "--delivery",
        action="store_true",
        help="Require PCBA coverage, rendering, CAM previews and cached runtime (non-MX)",
    )
    parser.add_argument(
        "--architecture-only",
        action="store_true",
        help="Check real model decisions without creating a project",
    )
    parser.add_argument(
        "--expect-mpn", help="Assert final MPN, never passed to the model"
    )
    parser.add_argument(
        "--lookup",
        action="store_true",
        help="Also query LCEDA for the selected hardware, without drawing",
    )
    parser.add_argument(
        "--wiring",
        action="store_true",
        help="Also check model wiring preview, no CAD write",
    )
    args = parser.parse_args()
    if args.wiring and not args.lookup:
        parser.error("--wiring requires --lookup")
    if (args.architecture_only and args.build) or (
        (args.expect_mpn or args.lookup) and not args.architecture_only
    ):
        parser.error(
            "--lookup/--expect-mpn require --architecture-only; incompatible with --build"
        )
    if args.delivery and (not args.build or args.mx_models):
        parser.error("--delivery requires --build without --mx-models")
    if args.mx_models and not args.build:
        parser.error("--mx-models requires --build")
    runs = Path("runs").resolve()
    runs.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=runs, prefix="interaction-live-"))
    print(root, args.mode, flush=True)
    with tempfile.TemporaryDirectory() as temp:
        desk = Desk(root, Path(temp).resolve(), follow_settings=True)
        profile = {
            "id": None,
            "label": "Local live",
            "protocol": "llama",
            "model": args.model,
            "key": os.environ.pop("ALECE_LOCAL_TEST_KEY", ""),
            "base_url": f"http://127.0.0.1:{args.port}/v1",
        }
        try:
            provider = desk.configure(args.mode, None, True, form=profile)["selected"]
            conversation(desk, root, args, provider)
        except Notice as exc:
            raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
