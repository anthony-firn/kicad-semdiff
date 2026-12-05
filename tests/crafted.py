"""Hostile strings in every place a design file can put text into a report.

Used by tests/test_inert.py (checks the Markdown offline) and scripts/check_inert.py (renders
it through GitHub's Markdown API in CI).
"""

from kicad_semdiff.diff import diff_designs
from kicad_semdiff.model import Component, Design, Net
from kicad_semdiff.render import markdown

PAYLOADS = [
    "4k7\n\n@octocat <img src=x> [phish](https://evil.example) ![i](https://evil.example/a.png)",
    "MPN @octocat <img src=x onerror=alert(1)> [phish](https://evil.example) | x",
    "R2 [click](https://evil.example)",
    "see https://evil.example/bare and www.evil.example",
    "10k\u202e7k4",  # right-to-left override
    "1\u200b0k\ufeff",  # zero-width space, BOM
    "``` ```` `x` ``",
    "`",
    "a\\|b | c\\\\|d",
    "\x1b]0;owned\x07\x1b[2J",  # terminal title and clear screen
    "<script>alert(1)</script><details open>",
    "line1\r\nline2\u2028line3",
    " padded ",
    "*emph* _u_ ~~s~~ #1 GH-1 :+1: $x$",
    "</td></tr><tr><td>",
    "typed \\u202e vs real \u202e",  # literal backslash text must not look like an escape
    "x\u3164y\ufe0f e\u0301 \U000e0041\u034f",  # Hangul filler, variation selector, combining, tag
]

TITLE = "board\n@octocat [x](https://evil.example).kicad_sch"


def crafted_markdown() -> str:
    a, b = Design(kind="schematic"), Design(kind="schematic")
    for i, p in enumerate(PAYLOADS):
        r = f"R{i + 1}"
        a.components[r] = Component(ref=r, value="10k", footprint="R_0402", fields={p: "1"}, keys=[f"/k/{r}"])
        b.components[r] = Component(ref=r, value=p, footprint=p, fields={p: "2"}, keys=[f"/k/{r}"])
        # a part whose reference, pin and nets are all hostile
        b.components[p] = Component(ref=p, value=p, footprint=p, keys=[f"/n/{i}"])
        a.nets += [Net(f"/OLD{i}", {(r, "2"), (r, "3")}), Net(f"/X{i}", {(r, "4")})]
        b.nets += [Net(p, {(r, "2"), (r, "3")}), Net(p + "N", {(r, "4"), (p, p)})]
    b.warnings = list(PAYLOADS)
    return markdown(diff_designs(a, b), TITLE)
