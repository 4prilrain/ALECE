"""Double-click on Windows. No terminal, dependency download or provider request."""

import sys
from pathlib import Path

require_packages = sys.argv[1:] == ["--check", "--pcb-packages"]
checking = require_packages or sys.argv[1:] == ["--check"]

try:
    from alece.workbench import launch

    home = (
        Path(sys.executable if getattr(sys, "frozen", False) else __file__)
        .resolve()
        .parent
    )
    if checking:
        from alece.workbench import ASSETS, FILES

        if not all((ASSETS / name).is_file() for name, _ in FILES.values()):
            sys.exit(2)
        from alece import knowledge, mechanical
        from alece.eda import client

        if getattr(sys, "frozen", False):
            from gerbonara import GerberFile, ExcellonFile

            if not GerberFile or not ExcellonFile:
                sys.exit(11)
        with knowledge.sources(False):
            if not knowledge.search("C701341")["primary"]:
                sys.exit(10)
        if not knowledge.search("C165948")["parts"]:
            sys.exit(10)

        if not all(
            f.is_file()
            for f in (
                mechanical.SCRIPT,
                mechanical.SCRIPT.with_name("fit_step.py"),
                mechanical.SCRIPT.with_name("case_step.py"),
                mechanical.SCRIPT.with_name("pcba_step.py"),
                mechanical.SCRIPT.with_name("explode.py"),
                mechanical.SCRIPT.with_name("external_step.py"),
                mechanical.SCRIPT.with_name("system_case.py"),
                ASSETS.parent / "assembly_page.html",
                ASSETS.parent / "case_guide.html",
                ASSETS.parent / "pcb_atlas.html",
                ASSETS.parent / "system_handoff.html",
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
                "live.js",
                "draw.js",
                "place.js",
                "rewire.js",
                "route.js",
                "lookup.js",
                "frame.js",
                "prepare_layers.js",
                "active.js",
                "observe.js",
                "transfer.js",
                "compose.js",
                "study_route.js",
                "graph_route.js",
                "blank_stack.js",
                "refine_ground.js",
                "routing.js",
            )
        ):
            sys.exit(7)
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
                for asset in ("", "desk.js", "live.js", "projects.js", "modes.js", "receiving.js"):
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
                data = json.loads(resp.read())
                if (
                    resp.status != 200
                    or not isinstance(data.get("items"), list)
                    or "samples" in data
                ):
                    sys.exit(10)
                inspected = 0
                for item in data["items"]:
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
                    package = (data.get("preflight") or {}).get("package")
                    if require_packages:
                        if not package or package.get("status") != "verified":
                            sys.exit(12)
                        # An optional offline check for builds tested with an
                        # existing reviewed board. Never grant an EDA approval.
                        from alece import pcb_delivery, pcb_receiving, system_preflight

                        study = app.desk.resolve(item["id"])
                        folder = pcb_delivery.location(system_preflight.location(study))
                        raw = pcb_delivery._bytes(
                            folder / pcb_delivery.name(data["version"]),
                            pcb_delivery.MAX_BYTES,
                        )
                        conn.timeout = 120
                        conn.request(
                            "POST",
                            pcb_receiving.PATH,
                            raw,
                            {
                                "Content-Type": pcb_receiving.MIME,
                                "Origin": "http://" + app.host,
                                "X-ALECE": app.key,
                                "X-ALECE-First-Size": str(len(raw)),
                                "X-ALECE-First-SHA256": package["sha256"],
                            },
                        )
                        resp = conn.getresponse()
                        check = json.loads(resp.read())
                        if (
                            resp.status != 200
                            or check.get("order_ready") is not False
                            or check.get("status") != "verified"
                            or len(check["packages"]) != 1
                            or check["packages"][0]["reopened"] is not False
                            or check["packages"][0]["receipt"]
                            != json.loads(
                                pcb_delivery._bytes(folder / "receipt.json", 4096)
                            )
                        ):
                            sys.exit(12)
                        if ticket := check.get("reopen_ticket"):
                            app.desk.receiver.discard(ticket)
                        inspected += 1
                if require_packages and not inspected:
                    sys.exit(12)
                conn.close()
            finally:
                app.shutdown()
                worker.join(timeout=3)
    else:
        launch(home / "runs")
except (ImportError, OSError, RuntimeError):
    if checking:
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
