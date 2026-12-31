"""Temporary folders for local, generated C runtime checks."""

import time
from contextlib import contextmanager
from tempfile import TemporaryDirectory


@contextmanager
def runtime_directory():
    """On Windows the process image can remain mapped briefly after exit."""
    folder = TemporaryDirectory()
    try:
        yield folder.name
    finally:
        for delay in (0.05, 0.1, 0.25, 0.5, 1.0, None):
            try:
                folder.cleanup()
                break
            except PermissionError as exc:
                if getattr(exc, "winerror", None) != 32 or delay is None:
                    raise
                time.sleep(delay)
