"""Write tiny KiCad 9 schematics for unit tests (geometry in mm)."""

from __future__ import annotations

import itertools
import os
import uuid as _uuid

_ids = itertools.count(1)


def uid() -> str:
    return str(_uuid.UUID(int=next(_ids)))


LIB_R = """
		(symbol "Device:R"
			(pin_numbers (hide yes))
			(pin_names (offset 0))
			(exclude_from_sim no) (in_bom yes) (on_board yes)
			(property "Reference" "R" (at 0 0 0) (effects (font (size 1.27 1.27))))
			(property "Value" "R" (at 0 0 0) (effects (font (size 1.27 1.27))))
			(symbol "R_0_1" (rectangle (start -1.016 -2.54) (end 1.016 2.54) (stroke (width 0.254) (type default)) (fill (type none))))
			(symbol "R_1_1"
				(pin passive line (at 0 3.81 270) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
				(pin passive line (at 0 -3.81 90) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
			)
		)"""

LIB_GND = """
		(symbol "power:GND"
			(power)
			(pin_numbers (hide yes))
			(pin_names (offset 0) (hide yes))
			(exclude_from_sim no) (in_bom yes) (on_board yes)
			(property "Reference" "#PWR" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
			(property "Value" "GND" (at 0 0 0) (effects (font (size 1.27 1.27))))
			(symbol "GND_1_1"
				(pin power_in line (at 0 0 270) (length 0) (hide yes) (name "GND" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
			)
		)"""

LIB_OPAMP = """
		(symbol "Amp:Dual"
			(exclude_from_sim no) (in_bom yes) (on_board yes)
			(property "Reference" "U" (at 0 0 0) (effects (font (size 1.27 1.27))))
			(property "Value" "Dual" (at 0 0 0) (effects (font (size 1.27 1.27))))
			(symbol "Dual_1_1"
				(pin output line (at 7.62 0 180) (length 2.54) (name "OUT" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
				(pin input line (at -7.62 2.54 0) (length 2.54) (name "-" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
			)
			(symbol "Dual_2_1"
				(pin output line (at 7.62 0 180) (length 2.54) (name "OUT" (effects (font (size 1.27 1.27)))) (number "7" (effects (font (size 1.27 1.27)))))
				(pin input line (at -7.62 2.54 0) (length 2.54) (name "-" (effects (font (size 1.27 1.27)))) (number "6" (effects (font (size 1.27 1.27)))))
			)
		)"""


class Sheet:
    def __init__(self, project: str = "test"):
        self.project = project
        self.uuid = uid()
        self.items: list[str] = []
        self.libs = {LIB_R, LIB_GND, LIB_OPAMP}

    def symbol(self, lib_id: str, ref: str, value: str, x: float, y: float, rot: int = 0,
               mirror: str | None = None, unit: int = 1, paths: dict[str, str] | None = None,
               footprint: str = "", extra: str = "") -> str:
        u = uid()
        mirror_s = f"(mirror {mirror})" if mirror else ""
        insts = paths or {None: ref}
        inst_s = "".join(
            f'(path "{p if p else "/" + self.uuid}" (reference "{r}") (unit {unit}))' for p, r in insts.items()
        )
        self.items.append(
            f"""	(symbol (lib_id "{lib_id}") (at {x} {y} {rot}) {mirror_s} (unit {unit})
		(exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)
		(uuid "{u}")
		(property "Reference" "{ref}" (at 0 0 0) (effects (font (size 1.27 1.27))))
		(property "Value" "{value}" (at 0 0 0) (effects (font (size 1.27 1.27))))
		(property "Footprint" "{footprint}" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
		{extra}
		(instances (project "{self.project}" {inst_s}))
	)"""
        )
        return u

    def wire(self, x1, y1, x2, y2):
        self.items.append(
            f"\t(wire (pts (xy {x1} {y1}) (xy {x2} {y2})) (stroke (width 0) (type default)) (uuid \"{uid()}\"))"
        )

    def junction(self, x, y):
        self.items.append(f"\t(junction (at {x} {y}) (diameter 0) (color 0 0 0 0) (uuid \"{uid()}\"))")

    def no_connect(self, x, y):
        self.items.append(f"\t(no_connect (at {x} {y}) (uuid \"{uid()}\"))")

    def label(self, kind: str, text: str, x, y):
        head = {"local": "label", "global": "global_label", "hier": "hierarchical_label"}[kind]
        shape = "" if kind == "local" else "(shape input)"
        self.items.append(
            f'\t({head} "{text}" {shape} (at {x} {y} 0) (effects (font (size 1.27 1.27))) (uuid "{uid()}"))'
        )

    def sheet(self, name: str, file: str, pins: list[tuple[str, float, float]], x=100, y=100) -> str:
        u = uid()
        pins_s = "".join(
            f'\n\t\t(pin "{n}" input (at {px} {py} 180) (uuid "{uid()}") (effects (font (size 1.27 1.27))))'
            for n, px, py in pins
        )
        self.items.append(
            f"""	(sheet (at {x} {y}) (size 20 20) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)
		(uuid "{u}")
		(property "Sheetname" "{name}" (at {x} {y} 0) (effects (font (size 1.27 1.27))))
		(property "Sheetfile" "{file}" (at {x} {y} 0) (effects (font (size 1.27 1.27)))){pins_s}
	)"""
        )
        return u

    def text(self) -> str:
        libs = "".join(sorted(self.libs))
        body = "\n".join(self.items)
        return (
            f'(kicad_sch\n\t(version 20250114)\n\t(generator "eeschema")\n\t(generator_version "9.0")\n'
            f'\t(uuid "{self.uuid}")\n\t(paper "A4")\n\t(lib_symbols{libs}\n\t)\n{body}\n'
            f'\t(sheet_instances (path "/" (page "1")))\n\t(embedded_fonts no)\n)\n'
        )

    def write(self, directory: str, name: str) -> str:
        path = os.path.join(directory, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(self.text())
        return path
