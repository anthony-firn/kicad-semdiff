"""Markdown (for PR comments) and plain-text rendering of a DesignDiff."""

from __future__ import annotations

from .diff import DesignDiff

MAX_ROWS = 40
MAX_PINS = 12


def _plain(s: object) -> str:
    """Text from a design file, made inert for a GitHub comment: no HTML, no @mentions,
    no table breaks."""
    s = "" if s is None else str(s)
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("@", "&#64;").replace("|", "&#124;").replace("\n", " ").replace("\r", " "))


def _code(s: object) -> str:
    s = "" if s is None else str(s)
    if s == "":
        return "*(empty)*"
    if "`" in s or "|" in s:
        return f"<code>{_plain(s)}</code>"
    return f"`{s}`"


def _pins(nodes, limit=MAX_PINS) -> str:
    items = [_plain(f"{r}.{p}") for r, p in nodes]
    text = ", ".join(items[:limit])
    if len(items) > limit:
        text += f", … (+{len(items) - limit})"
    return text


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
    out = [f"#### {_plain(title)}", "", f"**{summary_line(d)}**", ""]
    if d.empty:
        out.append("No component, net or BOM changes (layout-only or cosmetic edits are not shown).")
        out.append("")
    comp_rows = []
    for c in d.added:
        pins = d.new_pins.get(c.ref, [])
        conn = ", ".join(f"{_plain(p)}→{_code(n)}" for p, n in pins[:MAX_PINS])
        if len(pins) > MAX_PINS:
            conn += f", … (+{len(pins) - MAX_PINS})"
        comp_rows.append(f"| ➕ | {_plain(c.ref)} | {_code(c.value)} · {_code(c.footprint)} | {conn} |")
    for c in d.removed:
        pins = d.old_pins.get(c.ref, [])
        conn = ", ".join(f"{_plain(p)}→{_code(n)}" for p, n in pins[:MAX_PINS])
        if len(pins) > MAX_PINS:
            conn += f", … (+{len(pins) - MAX_PINS})"
        comp_rows.append(f"| ➖ | {_plain(c.ref)} | {_code(c.value)} · {_code(c.footprint)} | {'was ' + conn if conn else ''} |")
    groups: dict[tuple, list[str]] = {}
    for c in d.changed:
        ref = _plain(c.ref if c.ref == c.old_ref else f"{c.old_ref} → {c.ref}")
        groups.setdefault(tuple(c.changes), []).append(ref)
    for changes, refs in groups.items():
        what = "; ".join(f"{w}: {_code(o)} → {_code(n)}" for w, o, n in changes)
        shown = ", ".join(refs[:20]) + (f", … ({len(refs)} parts)" if len(refs) > 20 else "")
        comp_rows.append(f"| ✏️ | {shown} | {what} | |")
    reann = [(o, n) for o, n in d.reannotated if not any(c.ref == n for c in d.changed)]
    if reann:
        text = ", ".join(_plain(f"{o}→{n}") for o, n in reann[:60])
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
            refs.append("+" + _plain(", ".join(b["refs_added"])))
        if b["refs_removed"]:
            refs.append("−" + _plain(", ".join(b["refs_removed"])))
        bom_rows.append(
            f"| {_code(b['value'])} | {_code(b['footprint'])} | {b['old_qty']} → {b['new_qty']} | {' '.join(refs)} |"
        )
    out += _details("BOM", bom_rows, ["Value", "Footprint", "Qty", "Refs"])

    route_rows = [
        f"| {_code(r['net'])} | {r['old_length_mm']:.2f} → {r['new_length_mm']:.2f} | {r['old_vias']} → {r['new_vias']} |"
        for r in d.routing
    ]
    out += _details("Routing (copper length, vias)", route_rows, ["Net", "Length mm", "Vias"])
    board_rows = [f"| {w} | {_code(o)} | {_code(n)} |" for w, o, n in d.board]
    out += _details("Board", board_rows, ["", "Was", "Now"])
    for w in d.warnings:
        out.append(f"> ⚠️ {_plain(w)}")
    if d.warnings:
        out.append("")
    return "\n".join(out)


def text(d: DesignDiff, title: str) -> str:
    lines = [f"{title}: {summary_line(d)}"]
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
        lines.append(f"  + net {nc.new_name} ({_pins(nc.nodes)})")
    for nc in d.nets_removed:
        lines.append(f"  - net {nc.old_name} ({_pins(nc.nodes)})")
    for b in d.bom:
        lines.append(f"  ~ BOM {b['value']} {b['footprint']}: {b['old_qty']} -> {b['new_qty']}")
    for r in d.routing:
        lines.append(f"  ~ routing {r['net']}: {r['old_length_mm']:.2f} -> {r['new_length_mm']:.2f} mm, vias {r['old_vias']} -> {r['new_vias']}")
    for w, o, n in d.board:
        lines.append(f"  ~ board {w}: {o} -> {n}")
    for w in d.warnings:
        lines.append(f"  ! {w}")
    return "\n".join(lines)

