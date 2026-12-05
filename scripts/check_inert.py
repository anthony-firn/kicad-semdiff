"""Render the crafted report (tests/crafted.py) through GitHub's Markdown API and check
that nothing in it became a link, image, mention or HTML, and that every hostile string
comes out whole inside one code span (a string that broke its table cell or code span would
not). Needs GH_TOKEN or GITHUB_TOKEN; never prints it.

    python scripts/check_inert.py [--show]
"""

from __future__ import annotations

import html.parser
import json
import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src"), os.path.join(ROOT, "tests")]

from crafted import PAYLOADS, TITLE, crafted_markdown  # noqa: E402

from kicad_semdiff.render import visible  # noqa: E402


def render(md: str) -> str:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        sys.exit("set GH_TOKEN or GITHUB_TOKEN")
    req = urllib.request.Request(
        "https://api.github.com/markdown",
        data=json.dumps({"text": md, "mode": "gfm"}).encode(),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "User-Agent": "kicad-semdiff-ci"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode()


class Walk(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.problems: list[str] = []
        self.codes: list[str] = []
        self.rows = 0
        self._code = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and not (a.get("href") or "").startswith("#"):
            self.problems.append(f"live link {a}")
        if tag in ("img", "script", "iframe", "details", "summary", "input"):
            self.problems.append(f"<{tag}> rendered")
        if "user-mention" in (a.get("class") or ""):
            self.problems.append("@mention rendered")
        if tag == "code":
            self._code = []
        if tag == "tr":
            self.rows += 1

    def handle_endtag(self, tag):
        if tag == "code" and self._code is not None:
            self.codes.append("".join(self._code))
            self._code = None

    def handle_data(self, data):
        if self._code is not None:
            self._code.append(data)


def main() -> int:
    md = crafted_markdown()
    out = render(md)
    w = Walk()
    w.feed(out)
    if "--show" in sys.argv:
        print(out)
    problems = list(w.problems)
    for p in PAYLOADS + [TITLE]:
        if visible(p) not in w.codes:
            problems.append(f"payload not shown intact in a code span: {visible(p)!r}")
    for p in problems:
        print("FAIL", p)
    print(f"{len(PAYLOADS) + 1} hostile strings, {len(w.codes)} code spans, {w.rows} table rows:",
          "inert" if not problems else f"{len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
