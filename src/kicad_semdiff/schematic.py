"""Read a KiCad 8/9 schematic hierarchy and resolve its netlist without KiCad.

The connectivity and net-naming rules follow KiCad 9's own code (eeschema
``connection_graph.cpp``, ``sch_pin.cpp``, ``sch_label.cpp``, ``schematic.cpp``):

* items connect only where their connection points coincide exactly (wire ends, pin
  ends, junctions, labels, sheet pins, no-connect flags);
* wires are split at junctions, and collinear overlapping wires are merged, as
  KiCad's load-time clean-up does;
* a label that sits on the middle of a wire connects to it;
* local and hierarchical labels join nets by name within one sheet instance, global
  labels and power symbols join nets by name everywhere, and sheet pins join the
  hierarchical labels of the same name in the child sheet;
* each net is named after its strongest driver (global label > power symbol > local
  label > hierarchical label > sheet pin > pin), with KiCad's tie-breaks.

Buses are not resolved (bus members that only meet through a bus are reported as a
warning), and text variables (``${VAR}``) are not expanded.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from . import sexpr
from .model import Component, Design, Net

MM = 10000  # eeschema internal units per millimetre

# Driver priorities, as in CONNECTION_SUBGRAPH::PRIORITY
NONE, PIN, SHEET_PIN, HIER_LABEL, LOCAL_LABEL, POWER_PIN, GLOBAL = range(7)

SUPPORTED_VERSIONS = (20231120, 20250114)  # KiCad 8, KiCad 9 schematic formats


def _iu(v: str) -> int:
    return round(float(v) * MM)


def escape_netname(s: str) -> str:
    """EscapeString(..., CTX_NETNAME)."""
    return s.replace("/", "{slash}").replace("\n", "").replace("\r", "")


def unit_letter(unit: int) -> str:
    """LIB_SYMBOL::LetterSubReference: 1 -> A, 26 -> Z, 27 -> AA."""
    out = ""
    while unit > 0:
        unit -= 1
        out = chr(ord("A") + unit % 26) + out
        unit //= 26
    return out


# --------------------------------------------------------------------------------------
# File model
# --------------------------------------------------------------------------------------


@dataclass
class LibPin:
    unit: int
    body: int
    x: int
    y: int  # already inverted (library Y axis points up)
    name: str
    number: str
    etype: str
    hidden: bool

    @property
    def shown_name(self) -> str:
        return "" if self.name == "~" else self.name


@dataclass
class LibSymbol:
    name: str
    pins: list[LibPin]
    power: bool
    unit_count: int
    ref_prefix: str


@dataclass
class Symbol:
    lib: LibSymbol | None
    lib_id: str
    x: int
    y: int
    t: tuple[int, int, int, int]
    unit: int
    body: int
    uuid: str
    props: dict[str, str]
    instances: dict[str, dict[str, str]]
    in_bom: bool
    on_board: bool
    dnp: bool
    pins: list[LibPin] = field(default_factory=list)  # active pins for unit/body style

    def pin_pos(self, p: LibPin) -> tuple[int, int]:
        x1, y1, x2, y2 = self.t
        return (self.x + x1 * p.x + y1 * p.y, self.y + x2 * p.x + y2 * p.y)

    def instance(self, kiid_path: str) -> dict[str, str]:
        inst = self.instances.get(kiid_path)
        if inst is None and self.instances and len(self.instances) == 1:
            # Hand-made or single-use files sometimes carry a path we cannot rebuild.
            inst = next(iter(self.instances.values()))
        return inst or {}

    def ref(self, kiid_path: str) -> str:
        return self.instance(kiid_path).get("reference") or self.props.get("Reference", "?")


@dataclass
class Label:
    kind: str  # local | global | hier
    text: str
    x: int
    y: int


@dataclass
class SheetPin:
    name: str
    x: int
    y: int
    shape: str


@dataclass
class SheetRef:
    uuid: str
    name: str
    file: str
    pins: list[SheetPin]
    on_board: bool


@dataclass
class Screen:
    path: str
    version: int
    uuid: str
    symbols: list[Symbol]
    wires: list[tuple[int, int, int, int]]
    junctions: list[tuple[int, int]]
    no_connects: list[tuple[int, int]]
    labels: list[Label]
    sheets: list[SheetRef]
    bus_count: int
    # connectivity, filled by _connect()
    comp_items: list[list[tuple]] = field(default_factory=list)
    item_comp: dict[tuple, int] = field(default_factory=dict)


def _props(node: sexpr.SList) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in node.find_all("property"):
        vals = p.atoms()
        if len(vals) >= 2:
            out[vals[0]] = vals[1]
    return out


def _parse_lib_symbol(node: sexpr.SList) -> LibSymbol:
    name = node.arg(0) or ""
    props = _props(node)
    power_node = node.find("power")
    power = power_node is not None and power_node.arg(0) != "local"
    pins: list[LibPin] = []
    unit_count = 1
    units = [(0, 0, node)]
    for sub in node.find_all("symbol"):
        m = re.match(r"^(.*)_(\d+)_(\d+)$", sub.arg(0) or "")
        if m:
            u, b = int(m.group(2)), int(m.group(3))
            unit_count = max(unit_count, u)
            units.append((u, b, sub))
    for u, b, sub in units:
        for p in sub.find_all("pin"):
            at = p.find("at")
            if at is None:
                continue
            ax = at.atoms()
            nm = p.find("name")
            nb = p.find("number")
            pins.append(
                LibPin(
                    unit=u,
                    body=b,
                    x=_iu(ax[0]),
                    y=-_iu(ax[1]),
                    name=nm.arg(0, "") if nm else "",
                    number=nb.arg(0, "") if nb else "",
                    etype=p.arg(0, "passive"),
                    hidden=p.has_flag("hide"),
                )
            )
    return LibSymbol(name, pins, power, unit_count, props.get("Reference", ""))


_ROT = {0: (1, 0, 0, 1), 90: (0, 1, -1, 0), 180: (-1, 0, 0, -1), 270: (0, -1, 1, 0)}


def _parse_symbol(node: sexpr.SList, libs: dict[str, LibSymbol]) -> Symbol:
    lib_id = node.get("lib_id", "") or ""
    lib_name = node.get("lib_name")
    lib = libs.get(lib_name or lib_id) or libs.get(lib_id)
    at = node.find("at").atoms()
    rot = int(float(at[2])) % 360 if len(at) > 2 else 0
    x1, y1, x2, y2 = _ROT.get(rot, (1, 0, 0, 1))
    mirror = node.get("mirror")
    if mirror == "x":  # SYM_MIRROR_X negates the output Y
        x2, y2 = -x2, -y2
    elif mirror == "y":  # SYM_MIRROR_Y negates the output X
        x1, y1 = -x1, -y1
    unit = int(node.get("unit", "1") or 1)
    body = int(node.get("convert", None) or node.get("body_style", None) or 1)
    instances: dict[str, dict[str, str]] = {}
    inst_node = node.find("instances")
    if inst_node is not None:
        for proj in inst_node.find_all("project"):
            for path in proj.find_all("path"):
                d = {k: path.get(k) for k in ("reference", "unit", "value", "footprint")}
                instances[path.arg(0, "")] = {k: v for k, v in d.items() if v is not None}
    sym = Symbol(
        lib=lib,
        lib_id=lib_id,
        x=_iu(at[0]),
        y=_iu(at[1]),
        t=(x1, y1, x2, y2),
        unit=unit,
        body=body,
        uuid=node.get("uuid", "") or "",
        props=_props(node),
        instances=instances,
        in_bom=node.get("in_bom", "yes") != "no",
        on_board=node.get("on_board", "yes") != "no",
        dnp=node.get("dnp", "no") == "yes",
    )
    if lib is not None:
        sym.pins = [
            p for p in lib.pins if p.unit in (0, unit) and p.body in (0, body)
        ]
    return sym


def parse_screen(path: str) -> Screen:
    doc = sexpr.load(path)
    root = doc.root
    if root.head != "kicad_sch":
        raise ValueError(f"{path}: not a KiCad schematic")
    version = int(root.get("version", "0") or 0)
    libs: dict[str, LibSymbol] = {}
    ls = root.find("lib_symbols")
    if ls is not None:
        for s in ls.find_all("symbol"):
            lib = _parse_lib_symbol(s)
            libs[lib.name] = lib
    symbols, wires, junctions, ncs, labels, sheets = [], [], [], [], [], []
    bus_count = 0
    for item in root.lists():
        h = item.head
        if h == "symbol":
            symbols.append(_parse_symbol(item, libs))
        elif h == "wire":
            pts = item.find("pts").find_all("xy")
            a, b = pts[0].atoms(), pts[-1].atoms()
            wires.append((_iu(a[0]), _iu(a[1]), _iu(b[0]), _iu(b[1])))
        elif h in ("bus", "bus_entry", "bus_alias"):
            bus_count += 1
        elif h == "junction":
            a = item.find("at").atoms()
            junctions.append((_iu(a[0]), _iu(a[1])))
        elif h == "no_connect":
            a = item.find("at").atoms()
            ncs.append((_iu(a[0]), _iu(a[1])))
        elif h in ("label", "global_label", "hierarchical_label"):
            a = item.find("at").atoms()
            kind = {"label": "local", "global_label": "global", "hierarchical_label": "hier"}[h]
            labels.append(Label(kind, item.arg(0, ""), _iu(a[0]), _iu(a[1])))
        elif h == "sheet":
            props = _props(item)
            pins = []
            for p in item.find_all("pin"):
                a = p.find("at").atoms()
                pins.append(SheetPin(p.arg(0, ""), _iu(a[0]), _iu(a[1]), p.arg(1, "")))
            sheets.append(
                SheetRef(
                    uuid=item.get("uuid", "") or "",
                    name=props.get("Sheetname", props.get("Sheet name", "")),
                    file=props.get("Sheetfile", props.get("Sheet file", "")),
                    pins=pins,
                    on_board=item.get("on_board", "yes") != "no",
                )
            )
    scr = Screen(
        path=path,
        version=version,
        uuid=root.get("uuid", "") or "",
        symbols=symbols,
        wires=wires,
        junctions=junctions,
        no_connects=ncs,
        labels=labels,
        sheets=sheets,
        bus_count=bus_count,
    )
    _connect(scr)
    return scr


# --------------------------------------------------------------------------------------
# Geometry: per-sheet connectivity
# --------------------------------------------------------------------------------------


class _UF:
    def __init__(self):
        self.parent: dict = {}

    def add(self, a):
        self.parent.setdefault(a, a)

    def find(self, a):
        p = self.parent
        root = a
        while p[root] != root:
            root = p[root]
        while p[a] != root:
            p[a], a = root, p[a]
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


class _WireIndex:
    """Find wires passing through a point (KiCad TestSegmentHit, accuracy 1 IU)."""

    def __init__(self, wires):
        self.h: dict[int, list] = {}
        self.v: dict[int, list] = {}
        self.d: list = []
        for i, (x1, y1, x2, y2) in enumerate(wires):
            if y1 == y2:
                self.h.setdefault(y1, []).append((min(x1, x2), max(x1, x2), i))
            elif x1 == x2:
                self.v.setdefault(x1, []).append((min(y1, y2), max(y1, y2), i))
            else:
                self.d.append((x1, y1, x2, y2, i))

    def hits(self, x: int, y: int) -> list[int]:
        out = []
        for dy in (-1, 0, 1):
            for lo, hi, i in self.h.get(y + dy, ()):
                if lo - 1 <= x <= hi + 1:
                    out.append(i)
        for dx in (-1, 0, 1):
            for lo, hi, i in self.v.get(x + dx, ()):
                if lo - 1 <= y <= hi + 1:
                    out.append(i)
        for x1, y1, x2, y2, i in self.d:
            if min(x1, x2) - 1 <= x <= max(x1, x2) + 1 and min(y1, y2) - 1 <= y <= max(y1, y2) + 1:
                dx, dy = x2 - x1, y2 - y1
                cross = abs(dx * (y - y1) - dy * (x - x1))
                if cross * cross <= dx * dx + dy * dy:  # distance <= 1 IU
                    out.append(i)
        return sorted(set(out))

    def interior_hits(self, x: int, y: int, wires) -> list[int]:
        """Wires with (x, y) strictly inside the segment (for splitting at junctions)."""
        res = []
        for lo, hi, i in self.h.get(y, ()):
            if lo < x < hi:
                res.append(i)
        for lo, hi, i in self.v.get(x, ()):
            if lo < y < hi:
                res.append(i)
        for x1, y1, x2, y2, i in self.d:
            if (x, y) in ((x1, y1), (x2, y2)):
                continue
            if min(x1, x2) <= x <= max(x1, x2) and min(y1, y2) <= y <= max(y1, y2):
                if (x2 - x1) * (y - y1) == (y2 - y1) * (x - x1):
                    res.append(i)
        return res


def _connect(scr: Screen) -> None:
    uf = _UF()
    at: dict[tuple[int, int], list[tuple]] = {}

    def put(pt, item):
        uf.add(item)
        at.setdefault(pt, []).append(item)

    for si, sym in enumerate(scr.symbols):
        for pi, p in enumerate(sym.pins):
            put(sym.pin_pos(p), ("P", si, pi))
    for wi, (x1, y1, x2, y2) in enumerate(scr.wires):
        put((x1, y1), ("W", wi))
        put((x2, y2), ("W", wi))
    idx = _WireIndex(scr.wires)
    # BreakSegmentsOnJunctions: a junction on the middle of a wire splits it there.
    for ji, pt in enumerate(scr.junctions):
        put(pt, ("J", ji))
        for wi in idx.interior_hits(pt[0], pt[1], scr.wires):
            put(pt, ("W", wi))
    # Clean-up merges collinear wires that overlap.
    for groups in (idx.h, idx.v):
        for segs in groups.values():
            segs_sorted = sorted(segs)
            for (lo1, hi1, i1), (lo2, hi2, i2) in zip(segs_sorted, segs_sorted[1:]):
                if lo2 < hi1:
                    uf.union(("W", i1), ("W", i2))
    for ni, pt in enumerate(scr.no_connects):
        put(pt, ("N", ni))
    for shi, sh in enumerate(scr.sheets):
        for pi, p in enumerate(sh.pins):
            put((p.x, p.y), ("S", shi, pi))
    for li, lab in enumerate(scr.labels):
        put((lab.x, lab.y), ("L", li))
    # Labels over wires (SCH_LABEL_BASE::UpdateDanglingState and the overlap special case
    # in CONNECTION_GRAPH::updateItemConnectivity).
    for li, lab in enumerate(scr.labels):
        pt = (lab.x, lab.y)
        hits = idx.hits(lab.x, lab.y)
        if len(hits) >= 2:
            for wi in hits:
                uf.union(("L", li), ("W", wi))
            continue
        others = [it for it in at.get(pt, ()) if it[0] in "PLSN" and it != ("L", li)]
        if not others and hits:
            uf.union(("L", li), ("W", hits[0]))
    for items in at.values():
        first = items[0]
        for it in items[1:]:
            uf.union(first, it)
    comps: dict = {}
    for item in uf.parent:
        comps.setdefault(uf.find(item), []).append(item)
    scr.comp_items = list(comps.values())
    scr.item_comp = {it: ci for ci, items in enumerate(scr.comp_items) for it in items}


# --------------------------------------------------------------------------------------
# Hierarchy and nets
# --------------------------------------------------------------------------------------


@dataclass
class _Instance:
    screen: Screen
    kiid: str  # "/root-uuid/sheet-uuid/..."
    human: str  # "/Power/"
    depth: int
    on_board: bool
    children: list[tuple[int, int]] = field(default_factory=list)  # (sheet index, instance index)


MAX_SHEET_INSTANCES = 10_000
MAX_SHEET_DEPTH = 64
# Total work across the hierarchy: symbols plus connectable items (pins, wires, labels, ...)
# counted once per sheet instance. A large real design is ~50k; repeated heavy sheets could
# otherwise make a few hundred KB of files cost minutes and gigabytes.
MAX_ITEM_INSTANCES = 500_000


def _weight(scr: "Screen") -> int:
    return len(scr.symbols) + sum(len(c) for c in scr.comp_items)


def _resolve_sheet_file(parent_path: str, root_dir: str, name: str) -> tuple[str | None, str]:
    """The sheet file a sheet refers to, or (None, reason).

    Only ``.kicad_sch`` files inside the project folder are read, so a crafted schematic
    cannot pull other files on the machine into a report.
    """
    if not name.lower().endswith(".kicad_sch"):
        return None, f"sheet file {name!r} is not a .kicad_sch file; skipped"
    root = os.path.join(os.path.realpath(root_dir), "")  # with a trailing separator
    inside = []
    for base in (os.path.dirname(parent_path), root_dir):
        cand = os.path.realpath(os.path.join(base, name))
        if cand.startswith(root):
            inside.append(cand)
    for cand in inside:
        if os.path.isfile(cand):
            return cand, ""
    if not inside:
        return None, f"sheet file {name!r} is outside the project folder; skipped"
    return None, f"sheet file {name!r} not found; skipped"


class Schematic:
    """A loaded hierarchy: the root sheet and every sheet instance below it."""

    def __init__(self, root_path: str):
        self.root_path = os.path.realpath(root_path)
        self.root_dir = os.path.dirname(self.root_path)
        self.screens: dict[str, Screen] = {}
        self.instances: list[_Instance] = []
        self.warnings: list[str] = []
        self.item_instances = 0
        root = self._screen(self.root_path)
        self._walk(root, "/" + root.uuid, "/", 0, True, frozenset())
        versions = sorted({s.version for s in self.screens.values()})
        for v in versions:
            if v not in SUPPORTED_VERSIONS:
                self.warnings.append(
                    f"file format version {v} is outside the tested KiCad 8/9 versions"
                )
        if any(s.bus_count for s in self.screens.values()):
            self.warnings.append("buses are present; bus member connectivity is not resolved")

    def _screen(self, path: str) -> Screen:
        if path not in self.screens:
            self.screens[path] = parse_screen(path)
        return self.screens[path]

    def _warn_once(self, msg: str) -> None:
        if msg not in self.warnings:
            self.warnings.append(msg)

    def _walk(self, scr: Screen, kiid: str, human: str, depth: int, on_board: bool, seen: frozenset):
        idx = len(self.instances)
        inst = _Instance(scr, kiid, human, depth, on_board)
        self.instances.append(inst)
        self.item_instances += _weight(scr)
        seen = seen | {scr.path}
        for si, sh in enumerate(scr.sheets):
            path, why = _resolve_sheet_file(scr.path, self.root_dir, sh.file)
            if path is None:
                self._warn_once(why)
                continue
            if path in seen:
                self._warn_once(f"sheet file {sh.file!r} contains itself; skipped")
                continue
            if depth + 1 > MAX_SHEET_DEPTH:
                self._warn_once(f"sheets nested deeper than {MAX_SHEET_DEPTH} levels; the rest skipped")
                continue
            if len(self.instances) >= MAX_SHEET_INSTANCES:
                self._warn_once(f"more than {MAX_SHEET_INSTANCES} sheet instances; the rest skipped")
                break
            child = self._screen(path)
            if self.item_instances + _weight(child) > MAX_ITEM_INSTANCES:
                self._warn_once(
                    f"design too large: more than {MAX_ITEM_INSTANCES} symbol, pin, wire and label "
                    "instances across the sheet hierarchy; the rest skipped"
                )
                continue
            ci = self._walk(
                child, f"{kiid}/{sh.uuid}", f"{human}{sh.name}/", depth + 1,
                on_board and sh.on_board, seen,
            )
            inst.children.append((si, ci))
        return idx

    # ----------------------------------------------------------------------------------
    def _pin_net_name(self, inst: _Instance, sym: Symbol, pin: LibPin, force_nc: bool) -> str:
        """SCH_PIN::GetDefaultNetName."""
        lib = sym.lib
        if pin.etype == "power_in" and (pin.hidden or (lib and lib.power)):
            if lib and lib.power:
                return escape_netname(sym.props.get("Value", ""))
            return escape_netname(pin.name)
        unconnected = force_nc or pin.etype == "no_connect"
        name = "unconnected-(" if unconnected else "Net-("
        ref = sym.ref(inst.kiid)
        if ref.endswith("?"):
            return f"{name}{sym.uuid}-Pad{pin.number})"
        shown = pin.shown_name
        has_multiple = any(
            p.shown_name == shown and p.number != pin.number
            and unconnected == (p.etype == "no_connect")
            for p in sym.pins
        )
        if shown and shown != pin.number:
            unit_count = lib.unit_count if lib else 1
            name += ref + (unit_letter(self._unit(inst, sym)) if unit_count > 1 else "")
            name += "-" + escape_netname(shown)
            if unconnected or has_multiple:
                name += "-Pad" + escape_netname(pin.number)
            return name + ")"
        return f"{name}{ref}-Pad{escape_netname(pin.number)})"

    @staticmethod
    def _unit(inst: _Instance, sym: Symbol) -> int:
        u = sym.instance(inst.kiid).get("unit")
        return int(u) if u else sym.unit

    def _is_global_power(self, sym: Symbol, pin: LibPin) -> bool:
        return pin.etype == "power_in" and (pin.hidden or bool(sym.lib and sym.lib.power))

    def _subgraph_driver(self, ii: int, ci: int):
        """ResolveDrivers for one subgraph: (priority, strong, name, n_drivers, kind)."""
        inst = self.instances[ii]
        scr = inst.screen
        items = scr.comp_items[ci]
        force_nc = any(it[0] == "N" for it in items) or any(
            it[0] == "P" and scr.symbols[it[1]].pins[it[2]].etype == "no_connect" for it in items
        )
        drivers = []  # (priority, sort key, name, kind, extra)
        for it in items:
            kind = it[0]
            if kind == "P":
                sym = scr.symbols[it[1]]
                pin = sym.pins[it[2]]
                gp = self._is_global_power(sym, pin)
                if not gp and sym.ref(inst.kiid).endswith("?"):
                    continue
                if gp:
                    prio = POWER_PIN
                elif not sym.on_board or (sym.lib and sym.lib.ref_prefix.startswith("#")):
                    prio = NONE
                else:
                    prio = PIN
                nm = self._pin_net_name(inst, sym, pin, force_nc)
                on_power_sym = bool(sym.lib and sym.lib.power)
                drivers.append((prio, nm, "pin", on_power_sym, sym, pin))
            elif kind == "L":
                lab = scr.labels[it[1]]
                prio = {"local": LOCAL_LABEL, "global": GLOBAL, "hier": HIER_LABEL}[lab.kind]
                drivers.append((prio, escape_netname(lab.text), lab.kind, False, None, None))
            elif kind == "S":
                sp = scr.sheets[it[1]].pins[it[2]]
                drivers.append((SHEET_PIN, escape_netname(sp.name), "sheetpin", sp.shape, None, None))
        if not drivers:
            return None
        top = max(d[0] for d in drivers)
        cands = [d for d in drivers if d[0] == top]

        def key(d):
            prio, nm, kind, extra, _, _ = d
            power_first = 0 if (kind == "pin" and extra) else 1
            return (power_first, 1 if "-Pad" in nm else 0, nm)

        cands.sort(key=key)
        best = cands[0]
        if top == SHEET_PIN and len(cands) > 1:
            for d in cands:
                if d[3] == "output":
                    best = d
                    break
        strong = top >= HIER_LABEL
        prio, nm, kind, _, sym, pin = best
        if not strong and len(drivers) == 1 and kind == "pin":
            nm = self._pin_net_name(inst, sym, pin, True)
        if kind in ("global", "pin"):
            full = nm
        else:
            full = inst.human + nm
        return (prio, strong, full)

    def netlist(self) -> Design:
        uf = _UF()
        by_name: dict[tuple, tuple[int, int]] = {}

        def join(key, sg):
            if key in by_name:
                uf.union(by_name[key], sg)
            else:
                by_name[key] = sg

        for ii, inst in enumerate(self.instances):
            for ci in range(len(inst.screen.comp_items)):
                uf.add((ii, ci))
        for ii, inst in enumerate(self.instances):
            scr = inst.screen
            for li, lab in enumerate(scr.labels):
                sg = (ii, scr.item_comp[("L", li)])
                name = escape_netname(lab.text)
                if lab.kind == "global":
                    join(("G", name), sg)
                else:
                    join(("L", ii, name), sg)
            for si, sym in enumerate(scr.symbols):
                for pi, pin in enumerate(sym.pins):
                    if self._is_global_power(sym, pin):
                        sg = (ii, scr.item_comp[("P", si, pi)])
                        join(("G", self._pin_net_name(inst, sym, pin, False)), sg)
            for si, ci in inst.children:
                child = self.instances[ci]
                hier = {}
                for li, lab in enumerate(child.screen.labels):
                    if lab.kind == "hier":
                        hier.setdefault(lab.text, []).append((ci, child.screen.item_comp[("L", li)]))
                for pi, sp in enumerate(scr.sheets[si].pins):
                    sg = (ii, scr.item_comp[("S", si, pi)])
                    for other in hier.get(sp.name, ()):
                        uf.union(sg, other)

        groups: dict = {}
        for sg in uf.parent:
            groups.setdefault(uf.find(sg), []).append(sg)

        design = Design(kind="schematic", source=self.root_path, warnings=list(self.warnings))
        for sgs in groups.values():
            nodes: set[tuple[str, str]] = set()
            for ii, ci in sgs:
                inst = self.instances[ii]
                scr = inst.screen
                for it in scr.comp_items[ci]:
                    if it[0] != "P":
                        continue
                    sym = scr.symbols[it[1]]
                    ref = sym.ref(inst.kiid)
                    if ref.startswith("#") or not sym.on_board or not inst.on_board:
                        continue
                    nodes.add((ref, sym.pins[it[2]].number))
            if not nodes:
                continue
            drivers = []
            for ii, ci in sgs:
                d = self._subgraph_driver(ii, ci)
                if d is not None:
                    drivers.append((d, self.instances[ii].depth))
            name = self._net_name(drivers)
            design.nets.append(Net(name, nodes))
        design.components = self.components()
        return design

    @staticmethod
    def _net_name(drivers) -> str:
        if not drivers:
            return "<NO NET>"
        if len(drivers) == 1:
            return drivers[0][0][2]
        glob = [d for d in drivers if d[0][0] >= POWER_PIN]
        if glob:
            top = max(d[0][0] for d in glob)
            return min(d[0][2] for d in glob if d[0][0] == top)
        best = min(drivers, key=lambda d: (not d[0][1], -d[0][0], d[1], d[0][2]))
        return best[0][2]

    def components(self) -> dict[str, Component]:
        comps: dict[str, Component] = {}
        for inst in self.instances:
            for sym in inst.screen.symbols:
                ref = sym.ref(inst.kiid)
                if ref.startswith("#") or (sym.lib and sym.lib.power):
                    continue
                key = f"{inst.kiid}/{sym.uuid}"
                if ref in comps:
                    comps[ref].keys.append(key)
                    continue
                props = dict(sym.props)
                inst_data = sym.instance(inst.kiid)
                value = inst_data.get("value") or props.pop("Value", "")
                props.pop("Value", None)
                footprint = inst_data.get("footprint") or props.pop("Footprint", "")
                props.pop("Footprint", None)
                props.pop("Reference", None)
                comps[ref] = Component(
                    ref=ref,
                    value=value,
                    footprint=footprint,
                    lib_id=sym.lib_id,
                    fields=props,
                    dnp=sym.dnp,
                    in_bom=sym.in_bom,
                    on_board=sym.on_board and inst.on_board,
                    sheet=inst.human,
                    keys=[key],
                )
        return comps


def read_schematic(root_path: str) -> Design:
    return Schematic(root_path).netlist()
