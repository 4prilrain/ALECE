"""Keep test artifacts identifiable when copied or reviewed outside the workbench."""

import re
from pathlib import Path

TEST_NOTICE = "测试工程。未经实物验证，不得用于生产，不作为后续工作的可靠来源。"
INDEX_PREFIX = "ALECE-TEST-ONLY-"
LEGEND = "TEST ONLY / UNVERIFIED"
MARKER = "TEST-ONLY.txt"
_TEXT = re.compile(rb'"text"\s*:\s*"TEST ONLY (?:/|\\/|\\u002[fF]) UNVERIFIED"')
_CONTAINERS = (
    "spec",
    "study",
    "summary",
    "audit",
    "routing_review",
    "product",
    "decision",
    "connectivity",
    "format_check",
    "export_check",
)


def label(folder):
    """Create the marker before writing artifacts. Never replace an existing file."""
    file = Path(folder) / MARKER
    try:
        with file.open("x", encoding="utf-8") as out:
            out.write(TEST_NOTICE + "\n")
    except FileExistsError:
        if (
            file.is_symlink()
            or not file.is_file()
            or file.stat().st_size > 1024
            or file.read_text(encoding="utf-8-sig").strip() != TEST_NOTICE
        ):
            raise ValueError("测试标记异常，原文件保持不变。") from None


def catalog_index(folder):
    """Use the same local marker for lookup creation and close verification."""
    prefix = INDEX_PREFIX if (folder / MARKER).is_file() else "ALECE-"
    return folder / (prefix + "Catalog.eprj3")


def marked_board(raw):
    """Recognize the reserved silkscreen when only an LCEDA board was imported."""
    return bool(_TEXT.search(raw))


def _flag(data):
    pending = [data]
    seen = set()
    while pending:
        row = pending.pop()
        if not isinstance(row, dict) or id(row) in seen:
            continue
        seen.add(id(row))
        if row.get("test_only") is True or row.get("notice") == TEST_NOTICE:
            return True
        pending.extend(row[key] for key in _CONTAINERS if key in row)
    return False


def _native_legend(path):
    """Look for a renamed board only in the selected LCEDA project, not its neighbours."""
    try:
        if path.suffix.lower() == ".epcb2" and path.is_file():
            return (
                not path.is_symlink()
                and path.stat().st_size <= 64_000_000
                and marked_board(path.read_bytes())
            )
    except (OSError, RuntimeError):
        return False
    return False


def is_test_project(spec=None, path=None, *, check_boards=False):
    """Recognize a decision, result, study, core, exported copy or native project."""
    if _flag(spec):
        return True
    if path is None:
        return False
    root = Path(path)
    if root.suffix.lower() == ".epcb2" and root.is_file():
        if _native_legend(root):
            return True
        root = root.parent.parent if root.parent.name.lower() == "pcb" else root.parent
    # Restrict discovery to known project boundaries. A neighbouring test or
    # a word such as “test” in a user-chosen directory name proves nothing.
    if root.name == "core":
        root = root.parent
    if check_boards and root.is_dir():
        root = root.resolve()
    if root.is_dir() and any(root.glob(INDEX_PREFIX + "*.eprj3")):
        return True
    for base in (
        root,
        root / "core",
        root / "core" / "execution",
        root / "export",
        root / "manufacturing-review",
    ):
        if (base / MARKER).is_file() or (base / "project" / MARKER).is_file():
            return True
        project = base / "project"
        if project.is_dir() and any(project.glob(INDEX_PREFIX + "*.eprj3")):
            return True
        if check_boards:
            for directory in (project, base) if base == root else (project,):
                if directory.is_dir() and any(
                    file.resolve().is_relative_to(root) and _native_legend(file)
                    for pattern in ("*.epcb2", "pcb/*.epcb2")
                    for file in directory.glob(pattern)
                ):
                    return True
    return False


def test_project_status(spec=None, path=None):
    if not is_test_project(spec, path):
        return {}
    return {
        "test_only": True,
        "notice": TEST_NOTICE,
        "physical_validation": False,
        "trusted_source": False,
        "order_ready": False,
    }


def mark_report(report):
    """Even a failed or partial report must keep its provenance."""
    report.update(test_project_status({"test_only": True}))
    for key in ("connectivity", "format_check", "export_check"):
        if isinstance(report.get(key), dict):
            report[key].update(test_project_status({"test_only": True}))
    if "text" in report and not report["text"].startswith(TEST_NOTICE):
        report["text"] = TEST_NOTICE + "\n" + report["text"]
    return report
