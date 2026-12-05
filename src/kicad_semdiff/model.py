"""Tool-neutral design model shared by the schematic and PCB readers and the differ."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Component:
    ref: str
    value: str = ""
    footprint: str = ""
    lib_id: str = ""
    fields: dict[str, str] = field(default_factory=dict)  # other user fields (MPN, ...)
    dnp: bool = False
    in_bom: bool = True
    on_board: bool = True
    sheet: str = "/"  # human readable sheet path
    keys: list[str] = field(default_factory=list)  # stable ids (KIID paths) for matching
    # PCB only
    layer: str = ""
    position: tuple[float, float, float] | None = None  # x, y (mm), rotation (deg)

    def bom_key(self) -> tuple[str, str]:
        return (self.value, self.footprint)


@dataclass
class Net:
    name: str
    nodes: set[tuple[str, str]] = field(default_factory=set)  # (ref, pin number)

    @property
    def auto_named(self) -> bool:
        """KiCad made this name up from a pin (no label or power symbol names the net)."""
        n = self.name.rsplit("/", 1)[-1]
        return n.startswith("Net-(") or n.startswith("unconnected-(")


@dataclass
class Design:
    """Components and nets of one revision of a schematic or a board."""

    kind: str  # "schematic" or "pcb"
    source: str = ""
    components: dict[str, Component] = field(default_factory=dict)
    nets: list[Net] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # PCB-only summaries
    routing: dict[str, dict[str, float]] = field(default_factory=dict)  # net -> {length_mm, vias, segments}
    board: dict[str, object] = field(default_factory=dict)  # layers, outline bbox, ...

    def net_of_pin(self) -> dict[tuple[str, str], str]:
        out = {}
        for net in self.nets:
            for node in net.nodes:
                out[node] = net.name
        return out

    def to_json(self) -> dict:
        return {
            "kind": self.kind,
            "source": self.source,
            "components": {
                ref: {
                    "value": c.value,
                    "footprint": c.footprint,
                    "lib_id": c.lib_id,
                    "fields": c.fields,
                    "dnp": c.dnp,
                    "in_bom": c.in_bom,
                    "on_board": c.on_board,
                    "sheet": c.sheet,
                    **({"layer": c.layer, "position": list(c.position)} if c.position else {}),
                }
                for ref, c in sorted(self.components.items(), key=lambda kv: natural_key(kv[0]))
            },
            "nets": [
                {"name": n.name, "nodes": [f"{r}.{p}" for r, p in sorted(n.nodes, key=node_key)]}
                for n in sorted(self.nets, key=lambda n: natural_key(n.name))
            ],
            "warnings": self.warnings,
        }


def natural_key(s: str):
    """Sort "R2" before "R10" (KiCad's StrNumCmp, roughly)."""
    import re

    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"(\d+)", s) if t]


def node_key(node: tuple[str, str]):
    return (natural_key(node[0]), natural_key(node[1]))
