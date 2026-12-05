from kicad_semdiff.diff import NOT_CONNECTED, diff_designs
from kicad_semdiff.model import Component, Design, Net
from kicad_semdiff.render import markdown, summary_line


def design(comps, nets, kind="schematic"):
    d = Design(kind=kind)
    for c in comps:
        d.components[c.ref] = c
    d.nets = [Net(name, set(nodes)) for name, nodes in nets.items()]
    return d


def R(ref, value="10k", fp="R_0402", key=None, **kw):
    return Component(ref=ref, value=value, footprint=fp, keys=[key or f"/k/{ref}"], **kw)


BASE_NETS = {
    "VCC": [("R1", "1"), ("R2", "1")],
    "GND": [("R1", "2"), ("C1", "2")],
    "/SDA": [("R2", "2"), ("C1", "1")],
}


def test_identical_designs_have_no_changes():
    a = design([R("R1"), R("R2"), R("C1", "100n", "C_0402")], BASE_NETS)
    b = design([R("R1"), R("R2"), R("C1", "100n", "C_0402")], BASE_NETS)
    d = diff_designs(a, b)
    assert d.empty
    assert summary_line(d) == "no semantic changes"


def test_value_and_footprint_change_and_bom():
    a = design([R("R1"), R("R2"), R("C1", "100n", "C_0402")], BASE_NETS)
    b = design([R("R1", "4k7"), R("R2", fp="R_0603"), R("C1", "100n", "C_0402")], BASE_NETS)
    d = diff_designs(a, b)
    changes = {c.ref: c.changes for c in d.changed}
    assert changes == {"R1": [("value", "10k", "4k7")], "R2": [("footprint", "R_0402", "R_0603")]}
    bom = {(b_["value"], b_["footprint"]): (b_["old_qty"], b_["new_qty"]) for b_ in d.bom}
    assert bom == {("10k", "R_0402"): (2, 0), ("4k7", "R_0402"): (0, 1), ("10k", "R_0603"): (0, 1)}
    assert not d.pin_moves and not d.nets_added and not d.nets_removed


def test_reannotation_is_followed_by_stable_id():
    a = design([R("R1"), R("R2"), R("C1", "100n", "C_0402")], BASE_NETS)
    nets = {k: [("R7" if r == "R2" else r, p) for r, p in v] for k, v in BASE_NETS.items()}
    b = design([R("R1"), R("R7", key="/k/R2"), R("C1", "100n", "C_0402")], nets)
    d = diff_designs(a, b)
    assert d.reannotated == [("R2", "R7")]
    assert not d.added and not d.removed and not d.pin_moves and not d.bom


def test_net_rename_is_not_add_plus_remove():
    a = design([R("R1"), R("R2"), R("C1")], BASE_NETS)
    nets = dict(BASE_NETS)
    nets["/I2C_SDA"] = nets.pop("/SDA")
    b = design([R("R1"), R("R2"), R("C1")], nets)
    d = diff_designs(a, b)
    assert [(n.old_name, n.new_name) for n in d.nets_renamed] == [("/SDA", "/I2C_SDA")]
    assert not d.nets_added and not d.nets_removed and not d.pin_moves


def test_pin_moved_between_nets():
    a = design([R("R1"), R("R2"), R("C1")], BASE_NETS)
    nets = {
        "VCC": [("R1", "1"), ("R2", "1"), ("C1", "1")],
        "GND": [("R1", "2"), ("C1", "2")],
        "/SDA": [("R2", "2")],
    }
    b = design([R("R1"), R("R2"), R("C1")], nets)
    d = diff_designs(a, b)
    assert d.pin_moves == [("C1.1", "/SDA", "VCC")]


def test_pin_disconnected_shows_not_connected():
    a = design([R("R1"), R("R2"), R("C1")], BASE_NETS)
    nets = {
        "VCC": [("R1", "1"), ("R2", "1")],
        "GND": [("R1", "2")],
        "unconnected-(C1-Pad2)": [("C1", "2")],
        "/SDA": [("R2", "2"), ("C1", "1")],
    }
    b = design([R("R1"), R("R2"), R("C1")], nets)
    d = diff_designs(a, b)
    assert d.pin_moves == [("C1.2", "GND", NOT_CONNECTED)]


def test_added_part_lists_its_connections():
    a = design([R("R1"), R("R2"), R("C1")], BASE_NETS)
    nets = {k: list(v) for k, v in BASE_NETS.items()}
    nets["VCC"].append(("R9", "1"))
    nets["/NEW"] = [("R9", "2"), ("R2", "2")]
    nets["/SDA"] = [("C1", "1")]
    b = design([R("R1"), R("R2"), R("C1"), R("R9", "1M")], nets)
    d = diff_designs(a, b)
    assert [c.ref for c in d.added] == ["R9"]
    assert d.new_pins["R9"] == [("1", "VCC"), ("2", "/NEW")]
    assert ("R2.2", "/SDA", "/NEW") in d.pin_moves
    md = markdown(d, "board.kicad_sch")
    assert "R9" in md and "`/NEW`" in md


def test_pcb_move_rotate_flip():
    a = design([R("R1", layer="F.Cu", position=(10.0, 20.0, 0.0))], {}, kind="pcb")
    b = design([R("R1", layer="B.Cu", position=(12.0, 20.0, 90.0))], {}, kind="pcb")
    d = diff_designs(a, b)
    what = [w for w, _, _ in d.changed[0].changes]
    assert what == ["side", "moved", "rotation"]


def test_removed_part_whose_ref_is_reused_keeps_its_own_pins():
    a = design([R("R1"), R("R2"), R("C1")], BASE_NETS)
    # R2 is deleted; R1 is re-annotated as R2 (same stable id as old R1).
    nets = {"VCC": [("R2", "1")], "GND": [("R2", "2"), ("C1", "2")], "/SDA": [("C1", "1")]}
    b = design([R("R2", key="/k/R1"), R("C1")], nets)
    d = diff_designs(a, b)
    assert d.reannotated == [("R1", "R2")]
    assert [c.ref for c in d.removed] == ["R2"]
    assert d.old_pins["R2"] == [("1", "VCC"), ("2", "/SDA")]
    assert not d.pin_moves


def test_markdown_makes_file_text_inert():
    a = design([R("R1")], {})
    b = design([R("R1", value="<img src=x> @someone | `x`")], {})
    md = markdown(diff_designs(a, b), "board.kicad_sch")
    assert "<img" not in md and "@someone" not in md
    assert "&#64;someone" in md
