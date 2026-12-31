"""Routing provenance for a thickness-only copy of a verified LCEDA board."""

from . import pcb_corners
from .circuit import require
from .eda.client import write
from .workflow import fingerprint, read

ORIGIN = "original-routing.json"
JOB = "graph_route.json"
ADJUST = "refine_ground.json"
TRACKS = "tracks_before.json"
CORNERS = (pcb_corners.BEFORE, pcb_corners.RECEIPT, "align_corners.js")


def aligned(core):
    flags = [(core / name).is_file() for name in CORNERS]
    require(all(flags) or not any(flags), "走线端点修订记录不完整")
    return all(flags)


def corner_data(core):
    if not aligned(core):
        return {}
    return {
        "corners": read(core / pcb_corners.RECEIPT),
        "prior_tracks": read(core / pcb_corners.BEFORE),
    }


def inherited(step):
    return "routing" in step.get("native", {})


def evidence(core, steps):
    """Keep the original project ID and the original router receipts intact."""
    if not steps or not inherited(steps[-1]):
        require(not (core / ORIGIN).exists(), "当前布线与继承记录不能混用")
        return {
            "route": read(core / JOB),
            "adjust": read(core / ADJUST) if (core / ADJUST).is_file() else None,
            "tracks": read(core / TRACKS) if (core / TRACKS).is_file() else None,
            **corner_data(core),
        }
    require(
        not any(
            (core / f).exists()
            for f in (
                JOB,
                ADJUST,
                TRACKS,
                "graph_route.js",
                "refine_ground.js",
                *CORNERS,
            )
        ),
        "仅改板厚时不得重新布线或调整覆铜",
    )
    proof = read(core / ORIGIN)
    digest = fingerprint(proof)
    # A chain of thickness edits keeps one original job, until a new outline
    # actually requires another import and route.
    for step in reversed(steps):
        if not inherited(step):
            break
        require(step["native"]["routing"] == digest, "原版布线依据在改板期间发生改变")
        first = step
    origin = {
        "version": first["version"],
        "sha256": first["sha256"],
        "project": first["native"]["project"],
    }
    require(
        set(proof)
        == (
            {"origin", "route", "adjust", "tracks"}
            | ({"corners", "prior_tracks"} if "corners" in proof else set())
        )
        and proof["origin"] == origin
        and proof["route"]["identity"]["project"] == origin["project"]
        and (proof["adjust"] is None) == (proof["tracks"] is None),
        "原始布线与来源版本不符",
    )
    return proof


def capture(parent, receipt):
    """Read only after pcb_revision.source has verified the closed parent."""
    core = parent / "core"
    card = read(parent / "decision.json")
    proof = evidence(core, card.get("pcb_revision", {}).get("steps", []))
    if "origin" not in proof:
        identity = read(core / "compose.json")["identity"]
        require(identity == proof["route"]["identity"], "布线记录不属于原版")
        proof["origin"] = {
            "version": receipt["version"],
            "sha256": receipt["sha256"],
            "project": identity["project"],
        }
    return proof


def store(core, parent, step):
    proof = capture(parent, step)
    require(fingerprint(proof) == step["native"]["routing"], "原版布线记录与确认时不符")
    write(core / ORIGIN, proof)


def route(core):
    """For CAM, via rules and enclosed stubs, use the job that made the copper."""
    if not (core / ORIGIN).exists():
        return read(core / JOB)
    history = read(core.parent / "decision.json")["pcb_revision"]
    return evidence(core, history["steps"])["route"]


def before_relief(core):
    """Authoritative view for stubs, with any measured corner edits applied."""
    history = read(core.parent / "decision.json").get("pcb_revision", {})
    data = evidence(core, history.get("steps", []))
    if "corners" in data:
        return data["corners"]["copper"]
    return data["route"]["initialCopper"]
