"""Verify the pinned upstream snapshot and build a data-only ALECE reference index."""

import argparse
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "third_party/easyeda-agent"
SKILLS = VENDOR / "skills"
DESIGN = SKILLS / "easyeda-agent"
OUTPUT = ROOT / "alece/skills/easyeda-index.json"
REVISION = "add9e801a3351d8d56f85c3bb6a3749bca8f22c3"
TREES = {
    "easyeda-agent": "c80bfa400b76c8b4d80e86ff5ea5ecaf1ceaa28e",
    "easyeda-repo-lookup": "2b26f9d2ea90d08d5b28a00571ebb998df71e9be",
    "easyeda-repo-maintain": "c4ca33f65ad190f6fed0f0c6b8aea8e579b96620",
}
# Upstream file modes are not preserved by Windows checkouts.
EXECUTABLES = {
    "audit-baseline.py",
    "blocks-pin-audit.py",
    "bulk-connect.py",
    "bulk-place.py",
    "lint.sh",
    "parts-add.py",
    "validate_260919_can_plan.py",
}
LINKS = {
    SKILLS / name / "scripts/repo-root.py"
    for name in TREES
    if name.startswith("easyeda-repo-")
}


def git_id(kind, data):
    return hashlib.sha1(
        f"{kind} {len(data)}\0".encode() + data, usedforsecurity=False
    ).digest()


def tree_id(path):
    records = []
    for item in sorted(
        path.iterdir(), key=lambda p: p.name + ("/" if p.is_dir() else "")
    ):
        if item.name == "__pycache__":
            continue
        if item.is_symlink() or item.resolve() != item:
            raise ValueError(f"Unexpected link: {item}")
        if item.is_dir():
            mode, oid = "40000", tree_id(item)
        elif item in LINKS:
            if (
                git_id("blob", item.read_bytes()).hex()
                != "56b918622e63c2b8c4b53b1b396547f1e9d918c9"
            ):
                raise ValueError(f"Changed upstream helper: {item}")
            mode, oid = (
                "120000",
                git_id("blob", b"../../../../scripts/agent-repo-root.py"),
            )
        else:
            mode = (
                "100755"
                if item.parent == DESIGN / "scripts" and item.name in EXECUTABLES
                else "100644"
            )
            oid = git_id("blob", item.read_bytes())
        records.append(f"{mode} {item.name}\0".encode() + oid)
    return git_id("tree", b"".join(records))


def verify():
    for path, oid in [
        (VENDOR / "LICENSE", "fe727093320831a89d19884a9fb23bf014aca5a6"),
        (SKILLS / "README.md", "703e425a51387da686a2aab3032c962967b482ad"),
    ]:
        if git_id("blob", path.read_bytes()).hex() != oid:
            raise ValueError(f"Changed upstream notice: {path}")
    for name, oid in TREES.items():
        if tree_id(SKILLS / name).hex() != oid:
            raise ValueError(f"Changed upstream skill: {name}")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def index():
    verify()
    refs = DESIGN / "references"
    library = DESIGN / "library/modules"
    symbols = load(refs / "symbol-pins.json")["parts"]
    parts = []
    for key, raw in load(refs / "standard-parts.json")["parts"].items():
        code = raw["lcsc"]
        parts.append(
            {
                "id": key,
                "mpn": raw.get("mpn") or raw["name"],
                "code": code if re.fullmatch("C[1-9][0-9]+", code) else None,
                "value": raw.get("value"),
                "package": raw.get("package") or raw.get("footprint"),
                "pins": symbols.get(key),
            }
        )
    modules = []
    for row in load(library / "catalog.json")["modules"]:
        entry = {
            k: row[k] for k in ("id", "title", "category", "maturity", "constraints")
        }
        if "topologyAsset" in row:
            asset = library / row["topologyAsset"]
            topology = load(asset)["module"]
            if topology["id"] != row["id"] or topology["maturity"] != row["maturity"]:
                raise ValueError(f"Wrong topology: {asset}")
            # Reviewed principal role of each upstream module, never generic passives.
            anchor = topology["parts"][0]
            labels = {p["number"]: p["name"] for p in anchor["pins"]}
            if not labels or len(labels) != len(anchor["pins"]):
                raise ValueError(f"Ambiguous symbol: {asset}")
            entry["anchor"] = {
                "code": anchor["lcsc"],
                "mpn": anchor["device"]["name"],
                "labels": labels,
            }
            entry["asset"] = asset.name
        modules.append(entry)
    return {
        "schema": "alece.references/1",
        "source": "zhoushoujianwork/easyeda-agent",
        "version": "1.27.0",
        "revision": REVISION,
        "license": (DESIGN / "LICENSE").read_text(encoding="utf-8"),
        "parts": parts,
        "modules": modules,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write", action="store_true", help="Rebuild the data index after verification"
    )
    args = parser.parse_args()
    data = index()
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if args.write:
        OUTPUT.write_text(text, encoding="utf-8", newline="\n")
        print(
            "After review, set knowledge.INDEX_SHA256 to",
            hashlib.sha256(text.encode()).hexdigest(),
        )
    elif OUTPUT.read_text(encoding="utf-8") != text:
        raise SystemExit("Stale index: run python tools/easyeda_index.py --write")
    print(
        f"{len(TREES)} verified skills, {len(data['parts'])} parts, {len(data['modules'])} modules"
    )


if __name__ == "__main__":
    main()
