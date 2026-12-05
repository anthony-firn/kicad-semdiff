"""Semantic diff of two designs: components, BOM lines, nets and pin connections."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field

from .model import Component, Design, Net, natural_key, node_key

NOT_CONNECTED = "(not connected)"
ROUTING_TOLERANCE_MM = 0.05  # ignore copper length changes below this (tiny nudges)


@dataclass
class ComponentChange:
    ref: str
    old_ref: str
    changes: list[tuple[str, str, str]]  # (what, old, new)


@dataclass
class NetChange:
    old_name: str | None
    new_name: str | None
    added: list[tuple[str, str]] = field(default_factory=list)
    removed: list[tuple[str, str]] = field(default_factory=list)
    nodes: list[tuple[str, str]] = field(default_factory=list)  # all pins (for add/remove)


@dataclass
class DesignDiff:
    kind: str
    old_source: str
    new_source: str
    added: list[Component] = field(default_factory=list)
    removed: list[Component] = field(default_factory=list)
    changed: list[ComponentChange] = field(default_factory=list)
    reannotated: list[tuple[str, str]] = field(default_factory=list)
    bom: list[dict] = field(default_factory=list)
    nets_added: list[NetChange] = field(default_factory=list)
    nets_removed: list[NetChange] = field(default_factory=list)
    nets_renamed: list[NetChange] = field(default_factory=list)
    nets_changed: list[NetChange] = field(default_factory=list)
    pin_moves: list[tuple[str, str, str]] = field(default_factory=list)  # pin, old net, new net
    new_pins: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # ref -> [(pin, net)]
    old_pins: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    routing: list[dict] = field(default_factory=list)
    board: list[tuple[str, object, object]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str = ""  # set when a file could not be read; nothing else is filled in then

    @property
    def empty(self) -> bool:
        return not any(self.summary().values())

    def summary(self) -> dict[str, int]:
        return {
            "components_added": len(self.added),
            "components_removed": len(self.removed),
            "components_changed": len(self.changed),
            "reannotated": len(self.reannotated),
            "bom_lines_changed": len(self.bom),
            "nets_added": len(self.nets_added),
            "nets_removed": len(self.nets_removed),
            "nets_renamed": len(self.nets_renamed),
            "nets_changed": len(self.nets_changed),
            "pin_moves": len(self.pin_moves),
            "nets_rerouted": len(self.routing),
            "board_changes": len(self.board),
            "errors": 1 if self.error else 0,
        }

    def to_json(self) -> dict:
        def comp(c: Component):
            d = {"ref": c.ref, "value": c.value, "footprint": c.footprint}
            if c.fields:
                d["fields"] = c.fields
            return d

        def pin(n):
            return f"{n[0]}.{n[1]}"

        def net(nc: NetChange):
            d = {"old_name": nc.old_name, "new_name": nc.new_name}
            if nc.added:
                d["pins_added"] = [pin(n) for n in nc.added]
            if nc.removed:
                d["pins_removed"] = [pin(n) for n in nc.removed]
            if nc.nodes:
                d["pins"] = [pin(n) for n in nc.nodes]
            return d

        return {
            "kind": self.kind,
            "old": self.old_source,
            "new": self.new_source,
            "summary": self.summary(),
            "components": {
                "added": [comp(c) for c in self.added],
                "removed": [comp(c) for c in self.removed],
                "changed": [
                    {"ref": c.ref, **({"old_ref": c.old_ref} if c.old_ref != c.ref else {}),
                     "changes": [{"what": w, "old": o, "new": n} for w, o, n in c.changes]}
                    for c in self.changed
                ],
                "reannotated": [{"old": o, "new": n} for o, n in self.reannotated],
            },
            "bom": self.bom,
            "nets": {
                "added": [net(n) for n in self.nets_added],
                "removed": [net(n) for n in self.nets_removed],
                "renamed": [net(n) for n in self.nets_renamed],
                "changed": [net(n) for n in self.nets_changed],
            },
            "pin_moves": [{"pin": p, "old": o, "new": n} for p, o, n in self.pin_moves],
            "routing": self.routing,
            "board": [{"what": w, "old": o, "new": n} for w, o, n in self.board],
            "warnings": self.warnings,
            **({"error": self.error} if self.error else {}),
        }


def _match_components(old: Design, new: Design) -> dict[str, str]:
    """old ref -> new ref, by stable id first (survives re-annotation), then by reference."""
    mapping: dict[str, str] = {}
    claimed: set[str] = set()
    # Full KIID path first, then the bare symbol UUID (a part moved to another sheet).
    for keyfn in (lambda k: k, lambda k: k.rsplit("/", 1)[-1]):
        by_key: dict[str, str] = {}
        for ref, c in new.components.items():
            for k in c.keys:
                by_key.setdefault(keyfn(k), ref)
        for ref, c in old.components.items():
            if ref in mapping:
                continue
            votes = Counter(by_key[keyfn(k)] for k in c.keys if keyfn(k) in by_key)
            if votes:
                target = votes.most_common(1)[0][0]
                if target not in claimed:
                    mapping[ref] = target
                    claimed.add(target)
    for ref in old.components:
        if ref not in mapping and ref in new.components and ref not in claimed:
            mapping[ref] = ref
            claimed.add(ref)
    return mapping


def _field_changes(a: Component, b: Component, kind: str) -> list[tuple[str, str, str]]:
    ch: list[tuple[str, str, str]] = []
    for attr, label in (("value", "value"), ("footprint", "footprint"), ("lib_id", "symbol")):
        va, vb = getattr(a, attr), getattr(b, attr)
        if va != vb:
            ch.append((label, va, vb))
    for attr, label in (("dnp", "DNP"), ("in_bom", "in BOM"), ("on_board", "on board")):
        va, vb = getattr(a, attr), getattr(b, attr)
        if va != vb:
            ch.append((label, "yes" if va else "no", "yes" if vb else "no"))
    gone = {k: v for k, v in a.fields.items() if k not in b.fields and v}
    came = {k: v for k, v in b.fields.items() if k not in a.fields and v}
    renamed = set()
    for k_old, v in sorted(gone.items()):
        for k_new, v2 in sorted(came.items()):
            if v == v2 and k_new not in renamed:
                ch.append(("field renamed", k_old, k_new))
                renamed |= {k_old, k_new}
                break
    for k in sorted(set(a.fields) | set(b.fields)):
        if k in renamed:
            continue
        va, vb = a.fields.get(k, ""), b.fields.get(k, "")
        if va != vb:
            ch.append((f"field {k}", va, vb))
    if kind == "pcb":
        if a.layer != b.layer:
            ch.append(("side", a.layer, b.layer))
        if a.position and b.position:
            (x0, y0, r0), (x1, y1, r1) = a.position, b.position
            d = math.dist((x0, y0), (x1, y1))
            if d > 0.001:
                ch.append(("moved", f"({x0:g}, {y0:g})", f"({x1:g}, {y1:g}) mm, {d:.3f} mm"))
            if abs(((r1 - r0) + 180) % 360 - 180) > 0.01:
                ch.append(("rotation", f"{r0:g}°", f"{r1:g}°"))
    return ch


def _bom(design: Design) -> dict[tuple[str, str], list[str]]:
    lines: dict[tuple[str, str], list[str]] = {}
    for ref, c in design.components.items():
        if c.in_bom and not c.dnp:
            lines.setdefault(c.bom_key(), []).append(ref)
    return lines


def _is_disconnected(net: Net) -> bool:
    return len(net.nodes) == 1 and net.auto_named


def diff_designs(old: Design, new: Design) -> DesignDiff:
    out = DesignDiff(kind=new.kind or old.kind, old_source=old.source, new_source=new.source)
    out.warnings = sorted(set(old.warnings) | set(new.warnings))
    ref_map = _match_components(old, new)
    matched_new = set(ref_map.values())

    # ---- components -------------------------------------------------------------------
    for oref, nref in sorted(ref_map.items(), key=lambda kv: natural_key(kv[1])):
        if oref != nref:
            out.reannotated.append((oref, nref))
        ch = _field_changes(old.components[oref], new.components[nref], out.kind)
        if ch:
            out.changed.append(ComponentChange(nref, oref, ch))
    out.added = [new.components[r] for r in sorted(new.components, key=natural_key) if r not in matched_new]
    out.removed = [old.components[r] for r in sorted(old.components, key=natural_key) if r not in ref_map]

    # ---- BOM -------------------------------------------------------------------------
    ob, nb = _bom(old), _bom(new)
    for key in sorted(set(ob) | set(nb), key=lambda k: (natural_key(k[0]), k[1])):
        o_refs = {ref_map.get(r, r) for r in ob.get(key, [])}
        n_refs = set(nb.get(key, []))
        if len(ob.get(key, [])) != len(n_refs):
            out.bom.append({
                "value": key[0],
                "footprint": key[1],
                "old_qty": len(ob.get(key, [])),
                "new_qty": len(n_refs),
                "refs_added": sorted(n_refs - o_refs, key=natural_key),
                "refs_removed": sorted(o_refs - n_refs, key=natural_key),
            })

    # ---- nets ------------------------------------------------------------------------
    # Old pins in new reference names. A removed part whose reference was reused by a
    # re-annotated one keeps a distinct name so their pins are not confused.
    taken = set(ref_map.values())
    old_name = {r: ref_map.get(r, f"{r} (old)" if r in taken else r) for r in old.components}

    def tr(nodes):
        return frozenset((old_name.get(r, r), p) for r, p in nodes)

    old_nets = [(n, tr(n.nodes)) for n in old.nets if not _is_disconnected(n)]
    new_nets = [(n, frozenset(n.nodes)) for n in new.nets if not _is_disconnected(n)]
    pairs: list[tuple[int, int]] = []
    o_free = set(range(len(old_nets)))
    n_free = set(range(len(new_nets)))

    by_set: dict[frozenset, list[int]] = {}
    for j, (_, s) in enumerate(new_nets):
        by_set.setdefault(s, []).append(j)
    for i, (_, s) in enumerate(old_nets):
        for j in by_set.get(s, ()):
            if j in n_free:
                pairs.append((i, j))
                o_free.discard(i)
                n_free.discard(j)
                break
    by_name = {new_nets[j][0].name: j for j in n_free}
    for i in sorted(o_free):
        j = by_name.get(old_nets[i][0].name)
        if j is not None and j in n_free:
            pairs.append((i, j))
            o_free.discard(i)
            n_free.discard(j)
    # Remaining: best pin overlap, at least half of the smaller net.
    cands = []
    pin_to_new = {}
    for j in n_free:
        for node in new_nets[j][1]:
            pin_to_new[node] = j
    for i in o_free:
        counts = Counter(pin_to_new[n] for n in old_nets[i][1] if n in pin_to_new)
        for j, inter in counts.items():
            if inter * 2 >= min(len(old_nets[i][1]), len(new_nets[j][1])):
                cands.append((-inter, i, j))
    for _, i, j in sorted(cands):
        if i in o_free and j in n_free:
            pairs.append((i, j))
            o_free.discard(i)
            n_free.discard(j)

    old_to_new_net: dict[str, str] = {}
    for i, j in pairs:
        on, os_ = old_nets[i]
        nn, ns = new_nets[j]
        old_to_new_net[on.name] = nn.name
        renamed = on.name != nn.name and not (on.auto_named and nn.auto_named)
        added = sorted(ns - os_, key=node_key)
        removed = sorted(os_ - ns, key=node_key)
        if renamed and not added and not removed:
            out.nets_renamed.append(NetChange(on.name, nn.name, nodes=sorted(ns, key=node_key)))
        elif added or removed:
            out.nets_changed.append(NetChange(on.name if renamed else nn.name, nn.name, added, removed))
    for i in sorted(o_free, key=lambda i: natural_key(old_nets[i][0].name)):
        n, s = old_nets[i]
        out.nets_removed.append(NetChange(n.name, None, nodes=sorted(s, key=node_key)))
    for j in sorted(n_free, key=lambda j: natural_key(new_nets[j][0].name)):
        n, s = new_nets[j]
        out.nets_added.append(NetChange(None, n.name, nodes=sorted(s, key=node_key)))
    out.nets_renamed.sort(key=lambda c: natural_key(c.new_name or ""))
    out.nets_changed.sort(key=lambda c: natural_key(c.new_name or ""))

    # ---- pin-level view ----------------------------------------------------------------
    old_pin_net: dict[tuple[str, str], str] = {}
    for n, s in old_nets:
        for node in s:
            old_pin_net[node] = n.name
    new_pin_net: dict[tuple[str, str], str] = {}
    for n, s in new_nets:
        for node in s:
            new_pin_net[node] = n.name
    kept_refs = set(ref_map.values())
    for node in sorted(set(old_pin_net) | set(new_pin_net), key=node_key):
        if node[0] not in kept_refs:
            continue
        o = old_pin_net.get(node)
        nn = new_pin_net.get(node)
        o_mapped = old_to_new_net.get(o) if o is not None else None
        if o is None and nn is None:
            continue
        if o is not None and o_mapped == nn:
            continue
        out.pin_moves.append((f"{node[0]}.{node[1]}", o or NOT_CONNECTED, nn or NOT_CONNECTED))
    for c in out.added:
        out.new_pins[c.ref] = sorted(
            [(p, new_pin_net.get((r, p), NOT_CONNECTED)) for (r, p) in new_pin_net if r == c.ref],
            key=lambda t: natural_key(t[0]),
        )
    for c in out.removed:
        mine = old_name.get(c.ref, c.ref)
        out.old_pins[c.ref] = sorted(
            [(p, old_pin_net[(r, p)]) for (r, p) in old_pin_net if r == mine],
            key=lambda t: natural_key(t[0]),
        )

    # ---- PCB routing and board -----------------------------------------------------------
    if out.kind == "pcb":
        for oname, od in sorted(old.routing.items(), key=lambda kv: natural_key(kv[0])):
            nname = old_to_new_net.get(oname, oname)
            nd = new.routing.get(nname)
            if nd is None:
                continue
            if abs(nd["length_mm"] - od["length_mm"]) > ROUTING_TOLERANCE_MM or nd["vias"] != od["vias"]:
                out.routing.append({
                    "net": nname,
                    "old_length_mm": od["length_mm"],
                    "new_length_mm": nd["length_mm"],
                    "old_vias": int(od["vias"]),
                    "new_vias": int(nd["vias"]),
                })
        seen = {old_to_new_net.get(n, n) for n in old.routing}
        for nname, nd in sorted(new.routing.items(), key=lambda kv: natural_key(kv[0])):
            if nname not in seen:
                out.routing.append({"net": nname, "old_length_mm": 0.0, "new_length_mm": nd["length_mm"],
                                    "old_vias": 0, "new_vias": int(nd["vias"])})
        for key in ("copper_layers", "outline_mm"):
            if old.board.get(key) != new.board.get(key):
                out.board.append((key, old.board.get(key), new.board.get(key)))
    return out
