"""Double-click on Windows. No terminal, dependency download or provider request."""

import sys
from pathlib import Path

try:
    from alece.workbench import launch

    home = (
        Path(sys.executable if getattr(sys, "frozen", False) else __file__)
        .resolve()
        .parent
    )
    if sys.argv[1:] == ["--check"]:
        from alece.workbench import ASSETS, EXAMPLES, FILES, SAMPLES, Desk

        desk = Desk(home / "runs")
        if not all((ASSETS / name).is_file() for name, _ in FILES.values()):
            sys.exit(2)
        from alece import mechanical
        from alece.eda import client

        if not all(
            f.is_file()
            for f in (
                mechanical.SCRIPT,
                mechanical.SCRIPT.with_name("fit_step.py"),
                ASSETS.parent / "assembly_page.html",
                ASSETS.parent / "station_profiles.json",
            )
        ):
            sys.exit(8)

        if not all(
            Path(client.__file__).with_name(script).is_file()
            for script in (
                "assembly.js",
                "catalog.js",
                "common.js",
                "draw.js",
                "place.js",
                "rewire.js",
                "route.js",
                "lookup.js",
                "frame.js",
                "active.js",
                "observe.js",
                "transfer.js",
                "compose.js",
                "study_route.js",
                "graph_route.js",
            )
        ):
            sys.exit(7)
        # The source checkout can run without the optional replay download. The
        # published Windows archive and any installed set must be complete.
        samples = desk.home()["samples"]
        if getattr(sys, "frozen", False) or samples:
            if set(samples) != {*SAMPLES, *EXAMPLES}:
                sys.exit(3)
            first, second = desk.result("sample1"), desk.result("sample2")
            if first["state"] != "review" or second["state"] != "review":
                sys.exit(3)
            if not second.get("impact") or second.get("origin") != {
                "id": "sample1",
                "version": first["version"],
            }:
                sys.exit(5)
            for name in EXAMPLES:
                if desk.result(name)["state"] != "review":
                    sys.exit(6)
        # Exercise the local HTTP server and its actual UI, without opening
        # a window, modifying user preferences, or contacting a provider.
        import json
        import threading
        from http.client import HTTPConnection

        from alece.workbench import LocalApp

        with LocalApp(home / "runs") as app:
            worker = threading.Thread(target=app.serve_forever, daemon=True)
            worker.start()
            try:
                conn = HTTPConnection("127.0.0.1", app.server_port, timeout=8)
                for asset in ("", "desk.js", "projects.js", "modes.js"):
                    conn.request("GET", "/" + asset)
                    resp = conn.getresponse()
                    body = resp.read()
                    if resp.status != 200 or not body:
                        sys.exit(9)
                conn.request(
                    "POST",
                    "/api/home",
                    b"{}",
                    {
                        "Content-Type": "application/json",
                        "Origin": "http://" + app.host,
                        "X-ALECE": app.key,
                    },
                )
                resp = conn.getresponse()
                if (
                    resp.status != 200
                    or json.loads(resp.read()).get("samples") != samples
                ):
                    sys.exit(10)
                # The optional local replay copies are never shipped with user data.
                for item in app.desk.home()["items"]:
                    if item.get("kind") != "study":
                        continue
                    conn.request(
                        "POST",
                        "/api/result",
                        json.dumps({"name": item["id"]}),
                        {
                            "Content-Type": "application/json",
                            "Origin": "http://" + app.host,
                            "X-ALECE": app.key,
                        },
                    )
                    resp = conn.getresponse()
                    data = json.loads(resp.read())
                    if (
                        resp.status != 200
                        or not data.get("layout")
                        or len(data.get("pages", [])) != data["study"]["pages"]
                    ):
                        sys.exit(11)
                conn.close()
            finally:
                app.shutdown()
                worker.join(timeout=3)
    else:
        launch(home / "runs")
except (ImportError, OSError, RuntimeError):
    if sys.argv[1:] == ["--check"]:
        sys.exit(4)
    if sys.platform != "win32":
        raise
    from ctypes import windll

    windll.user32.MessageBoxW(
        None,
        "无法启动工作台。请检查是否完整解压、浏览器能否打开，然后重试。",
        "ALECE",
        16,
    )
