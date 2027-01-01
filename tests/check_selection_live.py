"""Explicitly opt in to two real DeepSeek requests and one read-only blank LCEDA session."""

import argparse
import json
import os
import subprocess
import threading
from pathlib import Path

from alece.workbench import LocalApp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--out", type=Path, required=True)
    root = parser.parse_args().out.resolve()
    root.mkdir(exist_ok=False, parents=True)
    with LocalApp(root) as app:
        app.desk.configure("pro", "deepseek", True)
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        try:
            env = {
                k: v
                for k, v in os.environ.items()
                if not k.upper().endswith("_API_KEY")
            }
            env.update(DESK_PAGE=app.url, SELECTION_ROOT=str(root))
            subprocess.run(
                ["node", str(Path(__file__).with_suffix(".cjs"))],
                check=True,
                timeout=180,
                env=env,
            )
        finally:
            app.shutdown()
            thread.join(3)
        assert app.desk.job is None and not app.desk.drafts
        assert len(list((root / "part-lookups").glob("lookup-*"))) == 1
        assert len(app.desk.settings.public()["part_selections"]) == 1
        print(json.loads((root / "usage.json").read_text("utf8")))


if __name__ == "__main__":
    main()
