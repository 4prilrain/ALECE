"""Exercise the real first-run profile without using a provider or the user's settings."""

import os
import subprocess
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

from alece.workbench import LocalApp


def run():
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        with LocalApp(root / "runs", root / "profile") as app:
            thread = threading.Thread(target=app.serve_forever, daemon=True)
            thread.start()
            try:
                subprocess.run(
                    ["node", str(Path(__file__).with_suffix(".cjs"))],
                    env={**os.environ, "DESK_PAGE": app.url},
                    check=True,
                    timeout=60,
                )
            finally:
                app.shutdown()
                thread.join(3)
            prefs = app.desk.settings.public()
            assert prefs["mode"] == "pro"
            assert prefs["startup"] == prefs["profiles"][0]["id"]


if __name__ == "__main__":
    run()
