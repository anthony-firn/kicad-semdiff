"""Read a KiCad 8/9 board: footprints, pad-to-net assignments and a routing summary."""

from __future__ import annotations

import math

from . import sexpr
from .model import Component, Design, Net

SUPPORTED_VERSIONS = (20240108, 20241229)  # KiCad 8, KiCad 9 board formats


def _f(v: str | None, default: float = 0.0) -> float:
    try:
        return float(v) if v is not None else default
    except ValueError:
        return default


def _xy(node: sexpr.SList | None) -> tuple[float, float]:
    if node is None:
        return (0.0, 0.0)
    a = node.atoms()
    return (_f(a[0]), _f(a[1]))


def _arc_length(s, m, e) -> float:
    """Length of the circular arc through start, mid, end."""
    ax, ay = s
    bx, by = m
    cx, cy = e
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return math.dist(s, e)
    ux = ((ax**2 + ay**2) * (by - cy) + (bx**2 + by**2) * (cy - ay) + (cx**2 + cy**2) * (ay - by)) / d
    uy = ((ax**2 + ay**2) * (cx - bx) + (bx**2 + by**2) * (ax - cx) + (cx**2 + cy**2) * (bx - ax)) / d
    r = math.dist((ux, uy), s)
    a0 = math.atan2(ay - uy, ax - ux)
    a1 = math.atan2(by - uy, bx - ux)
    a2 = math.atan2(cy - uy, cx - ux)

    def ccw(a, b):
        return (b - a) % (2 * math.pi)

    sweep = ccw(a0, a2)
    if ccw(a0, a1) > sweep:  # mid point is on the other way round
        sweep = 2 * math.pi - sweep
    return r * sweep


def _net_name(node: sexpr.SList, codes: dict[str, str]) -> str:
    """Pad/track net: ``(net 3 "GND")`` (KiCad 8/9), ``(net 3)`` or ``(net "GND")`` (KiCad 10)."""
    n = node.find("net")
    if n is None:
        return ""
    vals = n.items[1:]
    if not vals:
        return ""
    if len(vals) >= 2 and isinstance(vals[1], sexpr.Atom):
        return vals[1].value
    first = vals[0]
    if isinstance(first, sexpr.Atom):
        if first.is_string:
            return first.value
        return codes.get(first.value, "")
    return ""


def read_pcb(path: str) -> Design:
    doc = sexpr.load(path)
    root = doc.root
    if root.head != "kicad_pcb":
        raise ValueError(f"{path}: not a KiCad board")
    design = Design(kind="pcb", source=path)
    version = int(root.get("version", "0") or 0)
    if version not in SUPPORTED_VERSIONS:
        design.warnings.append(f"file format version {version} is outside the tested KiCad 8/9 versions")

    codes: dict[str, str] = {}
    for n in root.find_all("net"):
        vals = n.atoms()
        if len(vals) >= 2:
            codes[vals[0]] = vals[1]

    layers = root.find("layers")
    copper = []
    if layers is not None:
        for lay in layers.lists():
            a = lay.atoms()
            if a and a[0].endswith(".Cu"):
                copper.append(a[0])
            elif len(a) >= 2 and a[1].endswith(".Cu"):
                copper.append(a[1])

    pins: dict[str, set[tuple[str, str]]] = {}
    for fp in root.find_all("footprint"):
        props = {}
        for p in fp.find_all("property"):
            vals = p.atoms()
            if len(vals) >= 2:
                props[vals[0]] = vals[1]
        for t in fp.find_all("fp_text"):  # KiCad 7 and earlier
            vals = t.atoms()
            if len(vals) >= 2 and vals[0] in ("reference", "value"):
                props.setdefault(vals[0].capitalize(), vals[1])
        ref = props.pop("Reference", "")
        value = props.pop("Value", "")
        props.pop("Footprint", None)
        attr = fp.find("attr")
        attrs = set(attr.atoms()) if attr is not None else set()
        x, y = _xy(fp.find("at"))
        at = fp.find("at").atoms() if fp.find("at") is not None else []
        rot = _f(at[2]) if len(at) > 2 else 0.0
        keys = [k for k in (fp.get("path"), fp.get("uuid") or fp.get("tstamp")) if k]
        comp = Component(
            ref=ref,
            value=value,
            footprint=fp.arg(0, "") or "",
            fields=props,
            dnp="dnp" in attrs,
            in_bom="exclude_from_bom" not in attrs,
            on_board=True,
            sheet=fp.get("sheetname", "") or "",
            keys=keys,
            layer=fp.get("layer", "") or "",
            position=(x, y, rot),
        )
        if "*" in ref:  # REF**, G***: logos and graphics, not parts
            ref = ""
        if ref:
            if ref in design.components:
                design.warnings.append(f"duplicate footprint reference {ref}")
            design.components[ref] = comp
        for pad in fp.find_all("pad"):
            num = pad.arg(0, "") or ""
            net = _net_name(pad, codes)
            if not num or not net or not ref:
                continue
            pins.setdefault(net, set()).add((ref, num))

    design.nets = [Net(name, nodes) for name, nodes in pins.items()]

    routing: dict[str, dict[str, float]] = {}

    def acc(net: str, key: str, amount: float):
        if not net:
            return
        d = routing.setdefault(net, {"length_mm": 0.0, "segments": 0, "vias": 0})
        d[key] += amount

    for item in root.lists():
        h = item.head
        if h == "segment":
            net = _net_name(item, codes)
            acc(net, "length_mm", math.dist(_xy(item.find("start")), _xy(item.find("end"))))
            acc(net, "segments", 1)
        elif h == "arc":
            net = _net_name(item, codes)
            acc(net, "length_mm", _arc_length(_xy(item.find("start")), _xy(item.find("mid")), _xy(item.find("end"))))
            acc(net, "segments", 1)
        elif h == "via":
            acc(_net_name(item, codes), "vias", 1)
    for d in routing.values():
        d["length_mm"] = round(d["length_mm"], 3)
    design.routing = routing

    xs: list[float] = []
    ys: list[float] = []
    for item in root.lists():
        if item.head in ("gr_line", "gr_rect", "gr_arc", "gr_circle", "gr_poly") and item.get("layer") == "Edge.Cuts":
            for sub in item.walk():
                if sub.head in ("start", "end", "mid", "center", "xy"):
                    px, py = _xy(sub)
                    xs.append(px)
                    ys.append(py)
    design.board = {
        "copper_layers": len(copper),
        "outline_mm": [round(max(xs) - min(xs), 3), round(max(ys) - min(ys), 3)] if xs else None,
        "version": version,
    }
    return design
