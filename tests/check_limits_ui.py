"""Exercise the local workbench in an empty profile without a project or model."""

import os
import subprocess
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alece.workbench import LocalApp


def run():
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        with LocalApp(root / "runs", root / "profile") as app:
            app.desk.configure("pro", None, False)
            worker = threading.Thread(target=app.serve_forever, daemon=True)
            worker.start()
            try:
                with patch(
                    "alece.providers.post", side_effect=AssertionError("offline only")
                ) as post:
                    subprocess.run(
                        ["node", str(Path(__file__).with_suffix(".cjs"))],
                        env={
                            k: v
                            for k, v in os.environ.items()
                            if not k.endswith("_API_KEY")
                        }
                        | {"DESK_PAGE": app.url},
                        check=True,
                        timeout=60,
                    )
                    post.assert_not_called()
            finally:
                app.shutdown()
                worker.join(3)
            assert not app.desk.projects.exists()


if __name__ == "__main__":
    run()
