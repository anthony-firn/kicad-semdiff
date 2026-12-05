"""Tests on real open-source boards (downloaded by scripts/fetch_fixtures.py)."""

import os
import shutil

import pytest
from conftest import MANIFEST, fixture_dir

from kicad_semdiff import diff_designs, read_pcb, read_schematic, sexpr
from kicad_semdiff.edit import set_field
from kicad_semdiff.kicadnet import compare

NAMES = [fx["name"] for fx in MANIFEST]
BY_NAME = {fx["name"]: fx for fx in MANIFEST}


@pytest.mark.parametrize("name", NAMES)
def test_every_file_round_trips_byte_for_byte(name):
    base = fixture_dir(name)
    for f in BY_NAME[name]["files"]:
        if f["path"].endswith(".kicad_pro"):  # JSON, not S-expressions
            continue
        data = open(os.path.join(base, f["path"]), "rb").read()
        assert sexpr.dumps(sexpr.loads(data.decode("utf-8"))).encode("utf-8") == data


@pytest.mark.parametrize("name", NAMES)
def test_diff_with_itself_is_empty(name):
    base = fixture_dir(name)
    fx = BY_NAME[name]
    sch = os.path.join(base, fx["schematic"])
    assert diff_designs(read_schematic(sch), read_schematic(sch)).empty
    pcb = os.path.join(base, fx["pcb"])
    assert diff_designs(read_pcb(pcb), read_pcb(pcb)).empty


# Boards whose PCB is in sync with the schematic upstream: our schematic netlist must
# equal the pad nets KiCad stored in the board, names included.
@pytest.mark.parametrize("name", ["adf4158", "mikoto", "bfo9000", "paw3395", "guitarpedal-stm32"])
def test_schematic_nets_match_board_pad_nets(name):
    base = fixture_dir(name)
    fx = BY_NAME[name]
    a = compare(read_schematic(os.path.join(base, fx["schematic"])), read_pcb(os.path.join(base, fx["pcb"])))
    assert not a.partition_mismatches and not a.name_mismatches
    assert a.nets_same_pins_and_name == a.nets_kicad


def _edit(tmp_path, fn):
    src = fixture_dir("paw3395")
    dst = tmp_path / "paw3395"
    shutil.copytree(src, dst)
    sch = str(dst / "paw3395.kicad_sch")
    doc = sexpr.load(sch)
    fn(doc)
    sexpr.dump(doc, sch)
    return diff_designs(read_schematic(os.path.join(src, "paw3395.kicad_sch")), read_schematic(sch))


def _labels(doc, kind, text):
    return [n for n in doc.root.find_all(kind) if n.arg(0) == text]


def test_edit_value(tmp_path):
    d = _edit(tmp_path, lambda doc: set_field(doc, "R1", "Value", "4k7"))
    assert [(c.ref, c.changes) for c in d.changed] == [("R1", [("value", "10K", "4k7")])]
    assert not d.pin_moves and not d.nets_renamed


def test_edit_footprint(tmp_path):
    d = _edit(tmp_path, lambda doc: set_field(doc, "R2", "Footprint", "Resistor_SMD:R_0402_1005Metric"))
    assert [(c.ref, [w for w, _, _ in c.changes]) for c in d.changed] == [("R2", ["footprint"])]


def test_rename_global_label_is_a_net_rename(tmp_path):
    def fn(doc):
        for lab in _labels(doc, "global_label", "MOTION"):
            lab.items[1].set("MOTION_N")

    d = _edit(tmp_path, fn)
    assert [(n.old_name, n.new_name) for n in d.nets_renamed] == [("MOTION", "MOTION_N")]
    assert not d.pin_moves and not d.changed


def test_relabel_one_end_moves_pins(tmp_path):
    def fn(doc):
        _labels(doc, "global_label", "MISO")[0].items[1].set("MOSI")

    d = _edit(tmp_path, fn)
    assert d.pin_moves
    assert all(old == "MISO" and new == "MOSI" for _, old, new in d.pin_moves)


def test_reannotation(tmp_path):
    def fn(doc):
        for node in doc.root.find_all("symbol"):
            props = {p.arg(0): p for p in node.find_all("property")}
            if "Reference" in props and props["Reference"].arg(1) == "R3":
                props["Reference"].items[2].set("R30")
                for proj in node.find("instances").find_all("project"):
                    for path in proj.find_all("path"):
                        path.find("reference").items[1].set("R30")

    d = _edit(tmp_path, fn)
    assert d.reannotated == [("R3", "R30")]
    assert not d.added and not d.removed and not d.pin_moves and not d.bom


def test_dnp(tmp_path):
    def fn(doc):
        for node in doc.root.find_all("symbol"):
            props = {p.arg(0): p.arg(1) for p in node.find_all("property")}
            if props.get("Reference") == "C5":
                node.find("dnp").items[1].set("yes")

    d = _edit(tmp_path, fn)
    assert [(c.ref, c.changes) for c in d.changed] == [("C5", [("DNP", "no", "yes")])]
    assert len(d.bom) == 1 and d.bom[0]["refs_removed"] == ["C5"]
