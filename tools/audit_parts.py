"""Explicitly run the live LCEDA identity audit in new, blank sessions."""

import argparse
import json
from pathlib import Path

from alece import (
    component_preferences,
    parts,
    primary_sources,
    som_catalog,
    system_design,
    trusted_parts,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live",
        action="store_true",
        required=True,
        help="authorize read-only library sessions",
    )
    parser.add_argument("output", type=Path, help="new local directory for receipts")
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    locks = trusted_parts.identities()
    models = sorted({**component_preferences.CODES, **primary_sources.CODES, **locks})
    results = []
    for i in range(0, len(models), 8):
        batch = models[i : i + 8]
        snapshot = parts.lookup(root, [{"mpn": m} for m in batch], system=True)
        parts.validate_snapshot(snapshot, len(batch))
        for model, row in zip(batch, snapshot["rows"], strict=True):
            evidence = parts.inspect(row, model, None, system=True)
            if model in som_catalog.CATALOG:
                evidence["identity_verified"] = som_catalog.matches(model, evidence)
            elif model in locks:
                evidence["identity_verified"] = trusted_parts.matches(model, evidence)
            result = {
                "mpn": model,
                "run": snapshot["run"],
                "eligible": system_design.usable(evidence),
                "inspection": evidence,
            }
            results.append(result)
            print(model, "eligible" if result["eligible"] else "review", flush=True)
    with (root / "audit.json").open("x", encoding="utf8") as stream:
        json.dump(results, stream, ensure_ascii=False, indent=2)
    return int(not all(r["eligible"] for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
