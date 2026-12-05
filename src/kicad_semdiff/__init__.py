"""Semantic diff for KiCad 8/9 schematics and boards: components, values, footprints, BOM
lines and net connectivity, resolved from the files without KiCad installed."""

__version__ = "0.1.1"

from .diff import DesignDiff, diff_designs  # noqa: E402
from .model import Component, Design, Net  # noqa: E402
from .pcb import read_pcb  # noqa: E402
from .schematic import Schematic, read_schematic  # noqa: E402

__all__ = [
    "Component", "Design", "DesignDiff", "Net", "Schematic",
    "diff_designs", "read_pcb", "read_schematic", "__version__",
]
