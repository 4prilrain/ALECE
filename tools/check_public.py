"""Check staged/tracked blobs, never developer files. Do not print matched content."""

import re
import subprocess
from pathlib import PurePosixPath

PRIVATE = {
    ".dev",
    ".settings",
    "runs",
    "research",
    "practice",
    ".venv",
    "settings.json",
    "node_modules",
    "dist",
    "build",
}
BINARY = {".pem", ".key", ".pfx", ".log", ".exe", ".zip", ".epcb2", ".esch2", ".eprj3"}
PATTERNS = {
    "possible credential": rb"(?:sk-|gh[pousr]_|github_pat_|Bearer\s+)[a-z0-9_-]{16,}|AKIA[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY",
    "local path": rb"\b[a-z]:[\\/]+(?:users|alece|temp|program files)[\\/]",
    "private address": rb"https?://(?:192\.168\.|10\.|172\.(?:1[6-9]|2\d|3[01])\.)",
}


def check(name, data):
    path = PurePosixPath(name.lower())
    if (
        PRIVATE.intersection(path.parts)
        or path.suffix in BINARY
        or path.name.startswith(".env")
    ):
        yield "private file"
    for reason, pattern in PATTERNS.items():
        if re.search(pattern, data, re.IGNORECASE):
            yield reason


def main():
    records = subprocess.check_output(["git", "ls-files", "--stage", "-z"]).split(
        b"\0"
    )[:-1]
    errors = 0
    with subprocess.Popen(
        ["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as git:
        for record in records:
            metadata, raw = record.split(b"\t", 1)
            mode, oid, stage = metadata.split()
            name = raw.decode("utf-8")
            if not mode.startswith(b"100") or stage != b"0":
                raise SystemExit(f"Unexpected link or unresolved entry: {name!r}")
            git.stdin.write(oid + b"\n")
            git.stdin.flush()
            sha, kind, size = git.stdout.readline().split()
            data = git.stdout.read(int(size))
            if sha != oid or kind != b"blob" or git.stdout.read(1) != b"\n":
                raise SystemExit("Cannot read index")
            for reason in check(name, data):
                print(f"{name!r}: {reason}")
                errors += 1
        git.stdin.close()
    if git.returncode or errors or not records:
        raise SystemExit("Public tree check failed")
    print(f"Checked {len(records)} tracked files")


if __name__ == "__main__":
    main()
