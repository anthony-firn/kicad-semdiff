import os
import subprocess
import sys

import pytest

from kicad_semdiff import sexpr

SAMPLES = [
    '(kicad_sch (version 20250114) (generator "eeschema"))\n',
    '(a\r\n\t(b "x \\"quoted\\" \\\\ back")\r\n\t(c 1.27 -3.81)\r\n)\r\n',
    "  (top (empty) ()  )   \n\n",
    '(prop "Ünïcödé ✓ µF" (hide yes) hide)',
    '(multi "line\nstring" (x))',
]


@pytest.mark.parametrize("text", SAMPLES)
def test_round_trip_is_byte_exact(text):
    assert sexpr.dumps(sexpr.loads(text)) == text


def test_values_and_navigation():
    doc = sexpr.loads('(sym (property "Reference" "R1") (pin passive line (at 0 3.81 270) hide) (p (hide yes)))')
    root = doc.root
    assert root.head == "sym"
    assert root.find("property").atoms() == ["Reference", "R1"]
    pin = root.find("pin")
    assert pin.find("at").atoms() == ["0", "3.81", "270"]
    assert pin.has_flag("hide")
    assert root.find("p").has_flag("hide")
    assert sexpr.loads('(a "x \\"y\\"")').root.arg(0) == 'x "y"'


def test_edit_changes_only_that_token():
    text = '(kicad_sch\n\t(property "Value" "10k"\n\t\t(at 1 2 0)\n\t)\n)\n'
    doc = sexpr.loads(text)
    doc.root.find("property").items[2].set('4k7 "special"')
    assert sexpr.dumps(doc) == text.replace('"10k"', '"4k7 \\"special\\""')
    assert doc.root.find("property").arg(1) == '4k7 "special"'


@pytest.mark.parametrize("bad", ["(a (b)", "(a))", '(a "open)'])
def test_malformed_input_raises(bad):
    with pytest.raises(sexpr.ParseError):
        sexpr.loads(bad)


def test_string_scanner_handles_escapes_at_the_edges():
    for raw in ['"\\\\"', '"a\\\\\\"b"', '"\\""', '""', '"\\\\\\\\"']:
        doc = sexpr.loads(f"(x {raw} y)")
        assert doc.root.items[1].raw == raw
        assert doc.root.items[2].raw == "y"
    with pytest.raises(sexpr.ParseError):
        sexpr.loads('(x "abc\\")')


def test_long_strings_parse_in_linear_memory():
    # A regex with an alternation inside a repeat used ~220 bytes per character here.
    code = (
        "import resource, sys; sys.path.insert(0, sys.argv[1]); from kicad_semdiff import sexpr\n"
        "big = 'a\\\\\"' * 1_000_000 + 'b' * 5_000_000\n"
        "base = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss\n"
        "doc = sexpr.loads('(x \"' + big + '\")')\n"
        "assert len(doc.root.items[1].raw) == len(big) + 2\n"
        "try:\n"
        "    sexpr.loads('(x \"' + 'c' * 8_000_000)\n"
        "except sexpr.ParseError:\n"
        "    pass\n"
        "print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - base)\n"
    )
    src = os.path.join(os.path.dirname(__file__), "..", "src")
    out = subprocess.run([sys.executable, "-I", "-c", code, src], capture_output=True, text=True, check=True)
    grown_kb = int(out.stdout.strip())
    assert grown_kb < 150_000, f"parsing an 8 MB string grew memory by {grown_kb} KB"
