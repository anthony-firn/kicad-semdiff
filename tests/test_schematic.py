from builder import Sheet

from kicad_semdiff import read_schematic


def nets_of(path):
    return {n.name: n.nodes for n in read_schematic(str(path)).nets}


def test_wire_between_pins_named_after_lowest_pin(tmp_path):
    s = Sheet()
    s.symbol("Device:R", "R1", "10k", 100, 100)  # pins at y 96.19 (1) and 103.81 (2)
    s.symbol("Device:R", "R2", "1k", 110, 100)
    s.wire(100, 103.81, 110, 103.81)
    nets = nets_of(s.write(tmp_path, "t.kicad_sch"))
    assert nets["Net-(R1-Pad2)"] == {("R1", "2"), ("R2", "2")}
    assert nets["unconnected-(R1-Pad1)"] == {("R1", "1")}
    assert nets["unconnected-(R2-Pad1)"] == {("R2", "1")}


def test_label_on_middle_of_wire_names_the_net(tmp_path):
    s = Sheet()
    s.symbol("Device:R", "R1", "10k", 100, 100)
    s.symbol("Device:R", "R2", "1k", 110, 100)
    s.wire(100, 103.81, 100, 120)
    s.label("local", "SIG", 100, 110)  # middle of the wire
    s.wire(110, 96.19, 110, 90)
    s.label("local", "SIG", 110, 90)  # end of the other wire
    nets = nets_of(s.write(tmp_path, "t.kicad_sch"))
    assert nets["/SIG"] == {("R1", "2"), ("R2", "1")}


def test_rotation_and_mirror(tmp_path):
    s = Sheet()
    s.symbol("Device:R", "R3", "1k", 200, 100, rot=90)  # pin 1 left, pin 2 right
    s.wire(203.81, 100, 210, 100)
    s.label("global", "OUT", 210, 100)
    s.symbol("Device:R", "R4", "1k", 220, 100, mirror="x")  # pin 1 now below
    s.label("global", "OUT", 220, 103.81)
    s.symbol("Device:R", "R5", "1k", 240, 100, rot=270, mirror="y")
    # rot 270 puts pin 1 on the right; mirror y flips it back to the left
    s.label("global", "OUT", 236.19, 100)
    nets = nets_of(s.write(tmp_path, "t.kicad_sch"))
    assert nets["OUT"] == {("R3", "2"), ("R4", "1"), ("R5", "1")}


def test_pin_on_middle_of_wire_needs_a_junction(tmp_path):
    for with_junction in (False, True):
        s = Sheet()
        s.wire(0, 50, 40, 50)
        s.symbol("Device:R", "R5", "1k", 20, 46.19)  # pin 2 at (20, 50): middle of the wire
        s.symbol("Device:R", "R6", "1k", 0, 53.81)  # pin 1 at (0, 50): end of the wire
        if with_junction:
            s.junction(20, 50)
        nets = nets_of(s.write(tmp_path, f"t{with_junction}.kicad_sch"))
        joined = any(n == {("R5", "2"), ("R6", "1")} for n in nets.values())
        assert joined == with_junction


def test_power_symbol_and_no_connect(tmp_path):
    s = Sheet()
    s.symbol("Device:R", "R7", "1k", 50, 50)
    s.symbol("power:GND", "#PWR01", "GND", 50, 53.81)
    s.no_connect(50, 46.19)
    s.symbol("Device:R", "R8", "1k", 70, 50)
    s.symbol("power:GND", "#PWR02", "GND", 70, 53.81)
    nets = nets_of(s.write(tmp_path, "t.kicad_sch"))
    assert nets["GND"] == {("R7", "2"), ("R8", "2")}
    assert nets["unconnected-(R7-Pad1)"] == {("R7", "1")}
    assert all(not ref.startswith("#") for n in nets.values() for ref, _ in n)


def test_named_pin_beats_pad_name_and_units_get_letters(tmp_path):
    s = Sheet()
    s.symbol("Amp:Dual", "U1", "Dual", 100, 100, unit=1)  # OUT (pin 1) at (107.62, 100)
    s.symbol("Amp:Dual", "U1", "Dual", 100, 130, unit=2)  # OUT (pin 7) at (107.62, 130)
    s.symbol("Device:R", "R12", "1k", 107.62, 103.81)  # pin 1 at (107.62, 100)
    nets = nets_of(s.write(tmp_path, "t.kicad_sch"))
    assert nets["Net-(U1A-OUT)"] == {("U1", "1"), ("R12", "1")}
    assert nets["unconnected-(U1B-OUT-Pad7)"] == {("U1", "7")}


def test_hierarchy_with_two_instances_of_one_sheet(tmp_path):
    root = Sheet()
    ua = root.sheet("A", "child.kicad_sch", [("IN", 100, 105)], x=100, y=100)
    ub = root.sheet("B", "child.kicad_sch", [("IN", 150, 105)], x=150, y=100)
    root.symbol("Device:R", "R8", "1k", 90, 108.81)  # pin 1 at (90, 105)
    root.wire(90, 105, 100, 105)
    root.symbol("Device:R", "R11", "1k", 140, 108.81)
    root.wire(140, 105, 150, 105)
    child = Sheet()
    child.label("hier", "IN", 50, 50)
    child.symbol(
        "Device:R", "R9", "2k", 50, 53.81,
        paths={f"/{root.uuid}/{ua}": "R9", f"/{root.uuid}/{ub}": "R10"},
    )
    child.write(tmp_path, "child.kicad_sch")
    d = read_schematic(root.write(tmp_path, "root.kicad_sch"))
    nets = {n.name: n.nodes for n in d.nets}
    assert nets["/A/IN"] == {("R8", "1"), ("R9", "1")}
    assert nets["/B/IN"] == {("R11", "1"), ("R10", "1")}
    assert set(d.components) == {"R8", "R9", "R10", "R11"}
    assert d.components["R10"].sheet == "/B/"


def test_global_label_joins_sheets_and_wins_over_local(tmp_path):
    s = Sheet()
    s.symbol("Device:R", "R1", "1k", 0, 0)
    s.label("local", "LOCAL", 0, 3.81)
    s.label("global", "VBUS", 0, 3.81)
    s.symbol("Device:R", "R2", "1k", 20, 0)
    s.label("global", "VBUS", 20, 3.81)
    nets = nets_of(s.write(tmp_path, "t.kicad_sch"))
    assert nets["VBUS"] == {("R1", "2"), ("R2", "2")}


def test_sheet_files_outside_the_project_are_not_read(tmp_path):
    secret = Sheet()
    secret.symbol("Device:R", "R_SECRET", "SECRET-VALUE", 0, 0)
    secret.write(tmp_path, "secret.kicad_sch")
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "notes.txt").write_text("not a schematic")
    root = Sheet()
    root.sheet("Up", "../secret.kicad_sch", [])
    root.sheet("Abs", str(tmp_path / "secret.kicad_sch"), [])
    root.sheet("Txt", "notes.txt", [])
    root.sheet("Missing", "gone.kicad_sch", [])
    root.symbol("Device:R", "R1", "1k", 0, 0)
    d = read_schematic(root.write(proj, "root.kicad_sch"))
    assert set(d.components) == {"R1"}
    assert sum("outside the project folder" in w for w in d.warnings) == 2  # ../ and absolute
    assert any("not a .kicad_sch file" in w for w in d.warnings)
    assert any("not found" in w for w in d.warnings)


def test_self_reference_and_fan_out_are_bounded(tmp_path, monkeypatch):
    import kicad_semdiff.schematic as sch

    loop = Sheet()
    loop.sheet("Again", "loop.kicad_sch", [])
    loop.symbol("Device:R", "R1", "1k", 0, 0)
    d = read_schematic(loop.write(tmp_path, "loop.kicad_sch"))
    assert set(d.components) == {"R1"} and any("contains itself" in w for w in d.warnings)

    monkeypatch.setattr(sch, "MAX_SHEET_INSTANCES", 50)
    leaf = Sheet()
    leaf.symbol("Device:R", "R2", "1k", 0, 0)
    leaf.write(tmp_path, "leaf.kicad_sch")
    mid = Sheet()
    for i in range(10):
        mid.sheet(f"L{i}", "leaf.kicad_sch", [], x=10 * i)
    mid.write(tmp_path, "mid.kicad_sch")
    top = Sheet()
    for i in range(10):
        top.sheet(f"M{i}", "mid.kicad_sch", [], x=10 * i)
    s = sch.Schematic(top.write(tmp_path, "top.kicad_sch"))
    assert len(s.instances) == 50
    assert any("more than 50 sheet instances" in w for w in s.warnings)


def test_heavy_repeated_sheets_stop_at_the_work_cap(tmp_path):
    # 100 x 100 instances of a 100-resistor sheet: ~130 KB of files, ~3.7M item instances
    # (minutes and GBs) without the cap.
    import time

    import kicad_semdiff.schematic as sch

    leaf = Sheet()
    for i in range(100):
        leaf.symbol("Device:R", f"R{i}", "1k", 10 * i, 100)
        leaf.label("local", f"N{i}", 10 * i, 96.19)
    leaf.write(tmp_path, "leaf.kicad_sch")
    mid = Sheet()
    for i in range(100):
        mid.sheet(f"L{i}", "leaf.kicad_sch", [], x=10 * i)
    mid.write(tmp_path, "mid.kicad_sch")
    top = Sheet()
    for i in range(100):
        top.sheet(f"M{i}", "mid.kicad_sch", [], x=10 * i)
    start = time.monotonic()
    s = sch.Schematic(top.write(tmp_path, "top.kicad_sch"))
    d = s.netlist()
    assert s.item_instances <= sch.MAX_ITEM_INSTANCES
    assert len(s.instances) < 2000 and len(d.nets) <= sch.MAX_ITEM_INSTANCES // 2
    assert any("design too large" in w for w in d.warnings)
    assert time.monotonic() - start < 60
