"""Exercise the installed browser against a real local profile without sending a prompt."""

import os
import subprocess
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

from alece.workbench import LocalApp


def run():
    with (
        TemporaryDirectory() as tmp,
        LocalApp(Path(tmp).resolve() / "runs", Path(tmp).resolve() / "settings") as app,
    ):
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        try:
            env = {
                k: v
                for k, v in os.environ.items()
                if not k.upper().endswith("_API_KEY")
            }
            subprocess.run(
                ["node", str(Path(__file__).with_suffix(".cjs"))],
                check=True,
                env={**env, "DESK_PAGE": app.url},
                timeout=100,
            )
        finally:
            app.shutdown()
            thread.join(3)
        saved = app.desk.settings.public()
        assert saved["mode"] == "standard"
        assert not any(saved["options"]["modes"]["standard"]["outputs"].values())


if __name__ == "__main__":
    run()
