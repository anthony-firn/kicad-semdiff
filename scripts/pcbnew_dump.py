#!/usr/bin/env python3
"""Dump footprints, pad nets and routing of a board using KiCad's own pcbnew module.

Run with the system Python that ships KiCad's bindings (CI installs KiCad from the
official PPA). The JSON has the same shape as our reader's output so the two can be
compared field by field."""

import json
import sys

import pcbnew


def main(path: str) -> None:
    board = pcbnew.LoadBoard(path)
    comps = {}
    nets: dict[str, list[str]] = {}
    for fp in board.GetFootprints():
        ref = fp.GetReference()
        pos = fp.GetPosition()
        comps[ref] = {
            "value": fp.GetValue(),
            "footprint": fp.GetFPIDAsString(),
            # Canonical side name; GetLayerName() would return a user-renamed layer ("Front").
            "layer": "B.Cu" if fp.IsFlipped() else "F.Cu",
            "position": [pcbnew.ToMM(pos.x), pcbnew.ToMM(pos.y), fp.GetOrientationDegrees()],
        }
        for pad in fp.Pads():
            num, net = pad.GetNumber(), pad.GetNetname()
            if num and net and ref:
                nets.setdefault(net, [])
                node = f"{ref}.{num}"
                if node not in nets[net]:
                    nets[net].append(node)
    routing: dict[str, dict[str, float]] = {}
    for t in board.GetTracks():
        net = t.GetNetname()
        if not net:
            continue
        d = routing.setdefault(net, {"length_mm": 0.0, "segments": 0, "vias": 0})
        if t.GetClass() == "PCB_VIA":
            d["vias"] += 1
        else:
            d["length_mm"] += pcbnew.ToMM(t.GetLength())
            d["segments"] += 1
    json.dump({"version": pcbnew.Version() if hasattr(pcbnew, "Version") else pcbnew.GetBuildVersion(),
               "components": comps, "nets": nets, "routing": routing}, sys.stdout, indent=1)


if __name__ == "__main__":
    main(sys.argv[1])
