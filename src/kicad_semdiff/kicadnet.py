"""Read a netlist exported by KiCad (``kicad-cli sch export netlist``, s-expression format)
and compare it with ours. Used by the CI job that checks this tool against KiCad itself."""

from __future__ import annotations

from dataclasses import dataclass, field

from . import sexpr
from .model import Component, Design, Net


def read_kicad_netlist(path: str) -> Design:
    root = sexpr.load(path).root
    if root.head != "export":
        raise ValueError(f"{path}: not a KiCad s-expression netlist")
    d = Design(kind="schematic", source=path)
    comps = root.find("components")
    for c in comps.find_all("comp") if comps is not None else []:
        ref = c.get("ref", "") or ""
        d.components[ref] = Component(ref=ref, value=c.get("value", "") or "", footprint=c.get("footprint", "") or "")
    nets = root.find("nets")
    for n in nets.find_all("net") if nets is not None else []:
        nodes = {(x.get("ref", ""), x.get("pin", "")) for x in n.find_all("node")}
        d.nets.append(Net(n.get("name", "") or "", nodes))
    return d


@dataclass
class Agreement:
    components_ours: int = 0
    components_kicad: int = 0
    component_mismatches: list[str] = field(default_factory=list)
    nets_ours: int = 0
    nets_kicad: int = 0
    nets_same_pins: int = 0
    nets_same_pins_and_name: int = 0
    partition_mismatches: list[str] = field(default_factory=list)
    name_mismatches: list[str] = field(default_factory=list)

    @property
    def exact(self) -> bool:
        return not (self.component_mismatches or self.partition_mismatches or self.name_mismatches)

    def to_json(self) -> dict:
        return {
            "exact": self.exact,
            "components": {"ours": self.components_ours, "kicad": self.components_kicad,
                           "mismatches": self.component_mismatches},
            "nets": {"ours": self.nets_ours, "kicad": self.nets_kicad,
                     "same_pins": self.nets_same_pins, "same_pins_and_name": self.nets_same_pins_and_name,
                     "partition_mismatches": self.partition_mismatches,
                     "name_mismatches": self.name_mismatches},
        }


def compare(ours: Design, kicad: Design, limit: int = 50) -> Agreement:
    mine = {r: c for r, c in ours.components.items() if c.on_board}
    a = Agreement(components_ours=len(mine), components_kicad=len(kicad.components))
    for ref in sorted(set(mine) | set(kicad.components)):
        o, k = mine.get(ref), kicad.components.get(ref)
        if o is None or k is None:
            a.component_mismatches.append(f"{ref}: only in {'kicad' if o is None else 'ours'}")
        elif (o.value, o.footprint) != (k.value, k.footprint):
            a.component_mismatches.append(f"{ref}: ours {o.value!r}/{o.footprint!r} kicad {k.value!r}/{k.footprint!r}")
    a.nets_ours, a.nets_kicad = len(ours.nets), len(kicad.nets)
    ours_by_set = {frozenset(n.nodes): n.name for n in ours.nets}
    kicad_by_set = {frozenset(n.nodes): n.name for n in kicad.nets}
    for s, kname in kicad_by_set.items():
        oname = ours_by_set.get(s)
        if oname is None:
            a.partition_mismatches.append(f"kicad net {kname!r} ({len(s)} pins) has no identical net in ours")
            continue
        a.nets_same_pins += 1
        if oname == kname:
            a.nets_same_pins_and_name += 1
        else:
            a.name_mismatches.append(f"ours {oname!r} kicad {kname!r}")
    for s, oname in ours_by_set.items():
        if s not in kicad_by_set:
            a.partition_mismatches.append(f"our net {oname!r} ({len(s)} pins) has no identical net in kicad")
    a.partition_mismatches = a.partition_mismatches[:limit]
    a.name_mismatches = a.name_mismatches[:limit]
    a.component_mismatches = a.component_mismatches[:limit]
    return a
