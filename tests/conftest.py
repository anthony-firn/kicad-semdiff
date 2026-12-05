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
