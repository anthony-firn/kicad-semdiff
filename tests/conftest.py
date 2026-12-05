import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

CACHE = os.environ.get("KICAD_SEMDIFF_FIXTURES", os.path.join(ROOT, "fixtures", "cache"))
MANIFEST = json.load(open(os.path.join(ROOT, "fixtures", "manifest.json"), encoding="utf-8"))["fixtures"]


def fixture_dir(name: str) -> str:
    path = os.path.join(CACHE, name)
    if not os.path.isdir(path):
        pytest.skip(f"fixture {name} not downloaded (run scripts/fetch_fixtures.py)")
    return path


def pytest_terminal_summary(terminalreporter):
    """Say loudly when the real-board tests did not run."""
    absent = sorted(f["name"] for f in MANIFEST if not os.path.isdir(os.path.join(CACHE, f["name"])))
    if absent:
        terminalreporter.write_sep(
            "!", f"{len(absent)} of {len(MANIFEST)} fixture boards not downloaded; their tests were SKIPPED",
            yellow=True, bold=True,
        )
        terminalreporter.write_line("run: python scripts/fetch_fixtures.py   (about 16 MB, pinned and checked by SHA-256)")
