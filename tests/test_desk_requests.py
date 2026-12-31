"""Exercise real loopback requests without contacting a model or the editor."""

import threading
from contextvars import ContextVar
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from alece.workbench import Handler, LocalApp


class WorkbenchRequests(TestCase):
    def test_stalled_client_leaves_room_for_another_read(self):
        marker = ContextVar("per_request", default=False)
        seen = []
        blocked = threading.Event()
        release = threading.Event()

        class Observed(Handler):
            def do_GET(self):
                seen.append((threading.current_thread(), marker.get()))
                marker.set(True)
                if not blocked.is_set():
                    blocked.set()
                    release.wait(10)
                return super().do_GET()

        with TemporaryDirectory() as folder:
            with LocalApp(Path(folder).resolve()) as server:
                server.RequestHandlerClass = Observed
                workers = tuple(server._workers)
                serving = threading.Thread(
                    target=server.serve_forever, kwargs={"poll_interval": 0.02}
                )
                serving.start()
                first = HTTPConnection(server.host, timeout=12)
                try:
                    first.request("GET", "/")
                    self.assertTrue(blocked.wait(3))
                    for _ in range(len(workers) * 2):
                        conn = HTTPConnection(server.host, timeout=3)
                        try:
                            conn.request("GET", "/")
                            response = conn.getresponse()
                            self.assertEqual(response.status, 200)
                            self.assertEqual(response.read(), server.page[0])
                        finally:
                            conn.close()
                    self.assertEqual(len(seen), len(workers) * 2 + 1)
                    self.assertTrue(all(t in workers and not v for t, v in seen))
                    self.assertNotIn(seen[0][0], [t for t, _ in seen[1:]])
                    release.set()
                    self.assertEqual(first.getresponse().read(), server.page[0])
                finally:
                    release.set()
                    first.close()
                    server.shutdown()
                    serving.join(3)
            server.server_close()
            for worker in workers:
                worker.join(2)
                self.assertFalse(worker.is_alive())
