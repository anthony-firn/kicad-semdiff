"""Text from design files must stay inert in the Markdown report and the text output.

The parser below follows the GitHub rules that matter here: table rows split on unescaped
``|`` first, ``\\|`` then becomes ``|``, and code spans follow CommonMark (a closing run of
exactly as many backticks; one space stripped from each end when both ends have one).
scripts/check_inert.py renders the same report through GitHub's own Markdown API in CI.
"""

import re
import unicodedata

from crafted import PAYLOADS, TITLE, crafted_markdown

from kicad_semdiff.diff import diff_designs
from kicad_semdiff.model import Component, Design
from kicad_semdiff.render import text, visible


def code_spans(s: str) -> tuple[str, list[str]]:
    outside, codes, i, n = [], [], 0, len(s)
    while i < n:
        if s[i] != "`":
            outside.append(s[i])
            i += 1
            continue
        j = i
        while j < n and s[j] == "`":
            j += 1
        run, k, close = j - i, j, -1
        while k < n:
            if s[k] == "`":
                m = k
                while m < n and s[m] == "`":
                    m += 1
                if m - k == run:
                    close = k
                    break
                k = m
            else:
                k += 1
        if close < 0:
            outside.append(s[i:j])
            i = j
            continue
        body = s[j:close]
        if len(body) >= 2 and body[0] == " " and body[-1] == " " and body.strip(" "):
            body = body[1:-1]
        codes.append(body)
        i = close + run
    return "".join(outside), codes


def parse(md: str):
    outside, codes, header_cells = [], [], None
    for line in md.split("\n"):
        if line.startswith("|"):
            cells = re.split(r"(?<!\\)\|", line)[1:-1]
            if header_cells is None:
                header_cells = len(cells)
            assert len(cells) == header_cells, f"table row broken: {line!r}"
            for cell in cells:
                o, c = code_spans(cell.replace("\\|", "|"))
                outside.append(o)
                codes += c
        else:
            header_cells = None
            o, c = code_spans(line[2:] if line.startswith("> ") else line)
            outside.append(o)
            codes += c
    return outside, codes


HIDDEN = {"Cc", "Cf", "Zl", "Zp"}


def test_crafted_text_stays_in_code_spans():
    md = crafted_markdown()
    assert not [c for c in md if c != "\n" and unicodedata.category(c) in HIDDEN]
    outside, codes = parse(md)
    for o in outside:
        for bad in ("@", "<", ">", "[", "]", "http", "www", "://", "`", "\\"):
            assert bad not in o, f"{bad!r} outside a code span: {o!r}"
    for p in PAYLOADS + [TITLE]:
        assert visible(p) in codes, f"payload not shown intact: {p!r}"
    assert "\\u202e" in md and "\\x1b" in md and "\\n" in md


def test_field_names_are_quoted():
    md = crafted_markdown()
    assert "field `MPN @octocat <img src=x onerror=alert(1)> [phish](https://evil.example) \\| x`" in md


def test_text_output_has_no_terminal_controls():
    a, b = Design(kind="schematic"), Design(kind="schematic")
    a.components["R1"] = Component(ref="R1", value="10k", keys=["/k"])
    b.components["R1"] = Component(ref="R1", value="\x1b]0;owned\x07\x1b[2J\u202e\nfake line", keys=["/k"])
    out = text(diff_designs(a, b), "x\x1b[31m.kicad_sch")
    assert not [c for c in out if c != "\n" and unicodedata.category(c) in HIDDEN]
    assert not [line for line in out.split("\n") if line.startswith("fake")]
    assert "\\x1b]0;owned\\x07" in out and "\\u202e\\nfake line" in out


def test_sources_have_no_hidden_characters():
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    for path in [*root.glob("src/**/*.py"), *root.glob("tests/*.py"), *root.glob("scripts/*.py"), root / "action.yml"]:
        body = path.read_text(encoding="utf-8")
        bad = [c for c in body if c not in "\n\t" and unicodedata.category(c) in HIDDEN]
        assert not bad, f"{path.name} contains hidden characters {bad!r}"


def test_escapes_are_unambiguous_and_cover_invisible_letters():
    assert visible("\\u202e") != visible("\u202e")
    assert visible("a\\nb") == "a\\\\nb" and visible("a\nb") == "a\\nb"
    for ch in ("\u3164", "\ufe0f", "\u0301", "\U000e0041", "\u00ad", "\u2066"):
        assert ch not in visible(f"x{ch}y"), repr(ch)
    assert visible("10k µF Ω ±5%") == "10k µF Ω ±5%"


def test_comment_body_cut_closes_details_and_keeps_code_spans_whole():
    from kicad_semdiff.diff import diff_designs as dd
    from kicad_semdiff.model import Component, Design
    from kicad_semdiff.render import COMMENT_MARKER, comment_body, markdown

    a, b = Design(kind="schematic"), Design(kind="schematic")
    for i in range(300):  # > 40 rows: the Components table is a collapsed <details> block
        r = f"R{i}"
        a.components[r] = Component(ref=r, value="10k", keys=[f"/k/{r}"])
        b.components[r] = Component(ref=r, value=f"{i} @octocat [x](https://evil.example) µΩ", keys=[f"/k/{r}"])
    report = markdown(dd(a, b), "board.kicad_sch")
    assert "<details>" in report and len(report.encode()) > 20_000
    for limit in (5_000, 5_001, 5_002, 5_003, 12_345):
        body = comment_body(report, "https://example.invalid/run", limit=limit)
        lines = body.split("\n")
        assert lines[0] == COMMENT_MARKER
        assert body.count("<details>") == body.count("</details>")
        assert lines.index("</details>") < lines.index("… truncated, full report: https://example.invalid/run")
        assert lines[-2].startswith("<sub>[kicad-semdiff]")
        outside, _ = parse("\n".join(lines[1:-4]))
        assert not [o for o in outside if "@" in o or "[" in o], "a cut left text outside a code span"

    short = comment_body("#### x\n\n**no semantic changes**\n", "u")
    assert short.split("\n")[1:4] == ["#### x", "", "**no semantic changes**"] and "truncated" not in short
