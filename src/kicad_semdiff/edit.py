"""Small in-place edits that keep every other byte of the file unchanged."""

from __future__ import annotations

from . import sexpr


def _symbol_ref(node: sexpr.SList) -> set[str]:
    refs = set()
    for p in node.find_all("property"):
        if p.arg(0) == "Reference":
            refs.add(p.arg(1, ""))
    inst = node.find("instances")
    if inst is not None:
        for proj in inst.find_all("project"):
            for path in proj.find_all("path"):
                r = path.get("reference")
                if r:
                    refs.add(r)
    return refs


def set_field(doc: sexpr.Document, ref: str, name: str, value: str) -> int:
    """Set property ``name`` (e.g. "Value", "Footprint", "MPN") of every schematic symbol
    or board footprint whose reference is ``ref``. Returns how many were changed.

    Only existing properties are edited; adding a new one would need KiCad's layout
    attributes (position, font), which this tool does not invent."""
    root = doc.root
    kind = "symbol" if root.head == "kicad_sch" else "footprint"
    changed = 0
    for node in root.find_all(kind):
        if ref not in _symbol_ref(node):
            continue
        for p in node.find_all("property"):
            if p.arg(0) == name:
                atom = [it for it in p.items[1:] if isinstance(it, sexpr.Atom)][1]
                atom.set(value, as_string=True)
                changed += 1
                if name == "Value":
                    # KiCad 7 boards and schematics may also carry the value in instances
                    inst = node.find("instances")
                    for proj in inst.find_all("project") if inst is not None else []:
                        for path in proj.find_all("path"):
                            v = path.find("value")
                            if v is not None:
                                v.items[1].set(value, as_string=True)
    return changed
