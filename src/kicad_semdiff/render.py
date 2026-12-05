"""Markdown (for PR comments) and plain-text rendering of a DesignDiff."""

from __future__ import annotations

import re
import unicodedata

from .diff import DesignDiff

MAX_ROWS = 40
MAX_PINS = 12

# Characters that render invisibly or change how the text around them reads: controls (ESC,
# newlines), format characters (bidi overrides, zero-width), line/paragraph separators, and
# combining marks (they draw on the character before them).
_HIDDEN = {"Cc", "Cf", "Zl", "Zp", "Cs", "Mn", "Me"}
_NAMED = {"\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t"}
# Unicode Default_Ignorable_Code_Point (DerivedCoreProperties.txt): drawn as nothing, whatever
# their general category (U+3164 HANGUL FILLER is a letter, U+FE0F a variation selector).
_IGNORABLE = (
    (0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5),
    (0x180B, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164),
    (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF),
)


def _hidden(ch: str) -> bool:
    cp = ord(ch)
    return unicodedata.category(ch) in _HIDDEN or any(a <= cp <= b for a, b in _IGNORABLE)


def visible(s: object) -> str:
    """Text with hidden characters shown as escapes (``\\n``, ``\\x1b``, ``\\u202e``).

    A backslash is shown doubled, so text that already reads ``\\u202e`` in the file cannot
    pass for an escaped character.
    """
    s = "" if s is None else str(s)
    if s.isascii() and s.isprintable() and "\\" not in s:
        return s
    out = []
    for ch in s:
        if ch in _NAMED:
            out.append(_NAMED[ch])
        elif _hidden(ch):
            cp = ord(ch)
            out.append(f"\\x{cp:02x}" if cp < 0x100 else f"\\u{cp:04x}" if cp < 0x10000 else f"\\U{cp:08x}")
        else:
            out.append(ch)
    return "".join(out)


def _code(s: object, cell: bool = True) -> str:
    """Any text that comes from a design file, as an inert Markdown code span.

    Inside a code span GitHub renders no HTML, links, autolinks, images or @mentions. The
    string is shown with hidden characters escaped, and the fence is longer than any backtick
    run inside it. In table cells every ``|`` becomes ``\\|``: GitHub splits cells before
    parsing code spans, then turns each ``\\|`` back into ``|`` (checked against its
    Markdown API; a backslash already before the pipe stays as it is).
    """
    s = visible(s)
    if s == "":
        return "*(empty)*"
    if cell:
        s = s.replace("|", "\\|")
    run = max((len(r) for r in re.findall(r"`+", s)), default=0)
    fence = "`" * (run + 1)
    if s[0] in "` " or s[-1] in "` ":
        s = f" {s} "  # CommonMark strips exactly one space from each side
    return f"{fence}{s}{fence}"


def _pin_list(nodes, limit=MAX_PINS) -> tuple[str, int]:
    items = [f"{r}.{p}" for r, p in nodes]
    return ", ".join(items[:limit]), max(0, len(items) - limit)


def _pins(nodes, limit=MAX_PINS) -> str:
    shown, more = _pin_list(nodes, limit)
    return _code(shown) + (f", … (+{more})" if more else "")


_OUR_LABELS = {"value", "footprint", "symbol", "DNP", "in BOM", "on board", "side", "moved", "rotation",
               "field renamed", "copper_layers", "outline_mm"}


def _what(w: str) -> str:
    """A change label; custom field names come from the file."""
    if w in _OUR_LABELS:
        return w
    if w.startswith("field "):
        return "field " + _code(w[len("field "):])
    return _code(w)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def summary_line(d: DesignDiff) -> str:
    parts = []
    comp = []
    if d.added:
        comp.append(f"{len(d.added)} added")
    if d.removed:
        comp.append(f"{len(d.removed)} removed")
    if d.changed:
        comp.append(f"{len(d.changed)} changed")
    if d.reannotated:
        comp.append(f"{len(d.reannotated)} re-annotated")
    if comp:
        parts.append("components: " + ", ".join(comp))
    nets = []
    if d.nets_added:
        nets.append(f"{len(d.nets_added)} added")
    if d.nets_removed:
        nets.append(f"{len(d.nets_removed)} removed")
    if d.nets_renamed:
        nets.append(f"{len(d.nets_renamed)} renamed")
    if d.nets_changed:
        nets.append(f"{len(d.nets_changed)} gained/lost pins")
    if d.pin_moves:
        nets.append(_plural(len(d.pin_moves), "pin") + " reconnected")
    if nets:
        parts.append("nets: " + ", ".join(nets))
    if d.bom:
        parts.append(_plural(len(d.bom), "BOM line") + " changed")
    if d.routing:
        parts.append(_plural(len(d.routing), "net") + " re-routed")
    if d.board:
        parts.append(_plural(len(d.board), "board change"))
    if d.error:
        return "could not be read"
    return "; ".join(parts) if parts else "no semantic changes"


def _details(title: str, rows: list[str], header: list[str] | None = None) -> list[str]:
    if not rows:
        return []
    out = []
    collapsed = len(rows) > MAX_ROWS
    if collapsed:
        out.append(f"<details><summary>{title} ({len(rows)})</summary>\n")
    else:
        out.append(f"**{title}**\n")
    if header:
        out.append("| " + " | ".join(header) + " |")
        out.append("|" + "---|" * len(header))
    out.extend(rows)
    out.append("")
    if collapsed:
        out.append("</details>\n")
    return out


def markdown(d: DesignDiff, title: str) -> str:
    out = [f"#### {_code(title, cell=False)}", "", f"**{summary_line(d)}**", ""]
    if d.error:
        return "\n".join(out + [f"> ⚠️ {_code(d.error, cell=False)}", ""])
    if d.empty:
        out.append("No component, net or BOM changes (layout-only or cosmetic edits are not shown).")
        out.append("")
    comp_rows = []
    for c in d.added:
        pins = d.new_pins.get(c.ref, [])
        conn = ", ".join(f"{_code(p)}→{_code(n)}" for p, n in pins[:MAX_PINS])
        if len(pins) > MAX_PINS:
            conn += f", … (+{len(pins) - MAX_PINS})"
        comp_rows.append(f"| ➕ | {_code(c.ref)} | {_code(c.value)} · {_code(c.footprint)} | {conn} |")
    for c in d.removed:
        pins = d.old_pins.get(c.ref, [])
        conn = ", ".join(f"{_code(p)}→{_code(n)}" for p, n in pins[:MAX_PINS])
        if len(pins) > MAX_PINS:
            conn += f", … (+{len(pins) - MAX_PINS})"
        comp_rows.append(f"| ➖ | {_code(c.ref)} | {_code(c.value)} · {_code(c.footprint)} | {'was ' + conn if conn else ''} |")
    groups: dict[tuple, list[str]] = {}
    for c in d.changed:
        ref = c.ref if c.ref == c.old_ref else f"{c.old_ref} → {c.ref}"
        groups.setdefault(tuple(c.changes), []).append(ref)
    for changes, refs in groups.items():
        what = "; ".join(f"{_what(w)}: {_code(o)} → {_code(n)}" for w, o, n in changes)
        shown = _code(", ".join(refs[:20])) + (f", … ({len(refs)} parts)" if len(refs) > 20 else "")
        comp_rows.append(f"| ✏️ | {shown} | {what} | |")
    reann = [(o, n) for o, n in d.reannotated if not any(c.ref == n for c in d.changed)]
    if reann:
        text = _code(", ".join(f"{o}→{n}" for o, n in reann[:60]))
        if len(reann) > 60:
            text += f", … (+{len(reann) - 60})"
        comp_rows.append(f"| 🔁 | re-annotated | {text} | |")
    out += _details("Components", comp_rows, ["", "Ref", "Change", "Connections"])

    net_rows = [f"| {_code(p)} | {_code(o)} | {_code(n)} |" for p, o, n in d.pin_moves]
    out += _details("Pin connections changed", net_rows, ["Pin", "Was on", "Now on"])

    other = []
    for nc in d.nets_renamed:
        other.append(f"| renamed | {_code(nc.old_name)} → {_code(nc.new_name)} | {_pins(nc.nodes)} |")
    for nc in d.nets_added:
        other.append(f"| added | {_code(nc.new_name)} | {_pins(nc.nodes)} |")
    for nc in d.nets_removed:
        other.append(f"| removed | {_code(nc.old_name)} | {_pins(nc.nodes)} |")
    new_refs = {c.ref for c in d.added}
    gone_refs = {c.ref for c in d.removed}
    explained = 0
    for nc in d.nets_changed:
        renamed = nc.old_name and nc.old_name != nc.new_name
        if not renamed and all(r in new_refs for r, _ in nc.added) and all(r in gone_refs for r, _ in nc.removed):
            explained += 1  # already shown in the Connections column above
            continue
        if renamed:
            name = f"{_code(nc.old_name)} → {_code(nc.new_name)}"
        else:
            name = _code(nc.new_name)
        delta = []
        if nc.added:
            delta.append("+" + _pins(nc.added))
        if nc.removed:
            delta.append("−" + _pins(nc.removed))
        other.append(f"| changed | {name} | {' / '.join(delta)} |")
    out += _details("Nets", other, ["", "Net", "Pins"])
    if explained:
        out.append(f"{_plural(explained, 'net')} changed only by the pins of parts added or removed above.\n")

    bom_rows = []
    for b in d.bom:
        refs = []
        if b["refs_added"]:
            refs.append("+" + _code(", ".join(b["refs_added"])))
        if b["refs_removed"]:
            refs.append("−" + _code(", ".join(b["refs_removed"])))
        bom_rows.append(
            f"| {_code(b['value'])} | {_code(b['footprint'])} | {b['old_qty']} → {b['new_qty']} | {' '.join(refs)} |"
        )
    out += _details("BOM", bom_rows, ["Value", "Footprint", "Qty", "Refs"])

    route_rows = [
        f"| {_code(r['net'])} | {r['old_length_mm']:.2f} → {r['new_length_mm']:.2f} | {r['old_vias']} → {r['new_vias']} |"
        for r in d.routing
    ]
    out += _details("Routing (copper length, vias)", route_rows, ["Net", "Length mm", "Vias"])
    board_rows = [f"| {_what(w)} | {_code(o)} | {_code(n)} |" for w, o, n in d.board]
    out += _details("Board", board_rows, ["", "Was", "Now"])
    for w in d.warnings:
        out.append(f"> ⚠️ {_code(w, cell=False)}")
    if d.warnings:
        out.append("")
    return "\n".join(out)


def text(d: DesignDiff, title: str) -> str:
    lines = [f"{title}: {summary_line(d)}"]
    if d.error:
        lines.append(f"  ! {d.error}")
    for c in d.added:
        lines.append(f"  + {c.ref}  {c.value}  {c.footprint}")
    for c in d.removed:
        lines.append(f"  - {c.ref}  {c.value}  {c.footprint}")
    for c in d.changed:
        ref = c.ref if c.ref == c.old_ref else f"{c.old_ref}->{c.ref}"
        for w, o, n in c.changes:
            lines.append(f"  ~ {ref}  {w}: {o} -> {n}")
    for o, n in d.reannotated:
        lines.append(f"  ~ {o} re-annotated as {n}")
    for p, o, n in d.pin_moves:
        lines.append(f"  ~ {p}: {o} -> {n}")
    for nc in d.nets_changed:
        delta = ([f"+{r}.{p}" for r, p in nc.added] + [f"-{r}.{p}" for r, p in nc.removed])
        lines.append(f"  ~ net {nc.new_name}: {' '.join(delta)}")
    for nc in d.nets_renamed:
        lines.append(f"  ~ net {nc.old_name} renamed {nc.new_name}")
    for nc in d.nets_added:
        lines.append(f"  + net {nc.new_name} ({_pin_list(nc.nodes)[0]})")
    for nc in d.nets_removed:
        lines.append(f"  - net {nc.old_name} ({_pin_list(nc.nodes)[0]})")
    for b in d.bom:
        lines.append(f"  ~ BOM {b['value']} {b['footprint']}: {b['old_qty']} -> {b['new_qty']}")
    for r in d.routing:
        lines.append(f"  ~ routing {r['net']}: {r['old_length_mm']:.2f} -> {r['new_length_mm']:.2f} mm, vias {r['old_vias']} -> {r['new_vias']}")
    for w, o, n in d.board:
        lines.append(f"  ~ board {w}: {o} -> {n}")
    for w in d.warnings:
        lines.append(f"  ! {w}")
    # Terminal-safe: no escape sequences, newlines or bidi controls from the files.
    return "\n".join(visible(line) for line in lines)


COMMENT_MARKER = "<!-- kicad-semdiff -->"
COMMENT_LIMIT = 60_000  # bytes; GitHub caps a comment at 65,536 characters


def comment_body(report: str, run_url: str, limit: int = COMMENT_LIMIT) -> str:
    """The pull-request comment: marker, report (cut to fit) and footer.

    The cut falls at a line end, so no code span is left open (every one is on a single
    line), and any ``<details>`` block left open is closed, so the note and footer show.
    """
    out = [COMMENT_MARKER]
    data = report.encode("utf-8")
    if len(data) > limit:
        lines = data[:limit].decode("utf-8", "ignore").split("\n")[:-1]  # drop the partial line
        out += lines
        still_open = sum(l.startswith("<details>") for l in lines) - sum(l.startswith("</details>") for l in lines)
        for _ in range(max(0, still_open)):
            out += ["", "</details>"]
        out += ["", f"… truncated, full report: {run_url}"]
    else:
        out.append(report.rstrip("\n"))
    out += ["", f"<sub>[kicad-semdiff](https://github.com/anthony-firn/kicad-semdiff) · [run]({run_url})</sub>", ""]
    return "\n".join(out)
