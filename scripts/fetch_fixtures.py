#!/usr/bin/env python3
"""Download the fixture boards listed in fixtures/manifest.json at their pinned commits.

Files are checked against the SHA-256 in the manifest and cached under
fixtures/cache/<name>/ (git-ignored). Nothing is vendored into this repository; the
licenses of the upstream projects are recorded in the manifest and the README."""

import hashlib
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def main() -> int:
    manifest = json.load(open(os.path.join(ROOT, "fixtures", "manifest.json"), encoding="utf-8"))
    cache = os.environ.get("KICAD_SEMDIFF_FIXTURES", os.path.join(ROOT, "fixtures", "cache"))
    only = set(sys.argv[1:])
    for fx in manifest["fixtures"]:
        if only and fx["name"] not in only:
            continue
        for f in fx["files"]:
            dest = os.path.join(cache, fx["name"], *f["path"].split("/"))
            if os.path.exists(dest) and hashlib.sha256(open(dest, "rb").read()).hexdigest() == f["sha256"]:
                continue
            url = f"https://raw.githubusercontent.com/{fx['repo']}/{fx['commit']}/{f['path']}"
            with urllib.request.urlopen(url, timeout=60) as r:
                data = r.read()
            digest = hashlib.sha256(data).hexdigest()
            if digest != f["sha256"]:
                print(f"checksum mismatch for {url}: {digest}", file=sys.stderr)
                return 1
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as fh:
                fh.write(data)
        print(f"{fx['name']}: {len(fx['files'])} files from {fx['repo']}@{fx['commit'][:10]} ({fx['license']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
