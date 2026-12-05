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


hypothesis = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

ws = st.sampled_from(["", " ", "\t", "\n", "\r\n", "  \n\t"])
bare = st.from_regex(r"[A-Za-z0-9_.+\-:*/#~]{1,8}", fullmatch=True)
quoted = st.text(st.characters(blacklist_categories=("Cs",)), max_size=8).map(sexpr.quote)


def _tree(depth=0):
    atom = st.tuples(ws, st.one_of(bare, quoted)).map(lambda t: t[0] + t[1])
    if depth > 3:
        return atom
    lst = st.tuples(ws, st.lists(st.deferred(lambda: _tree(depth + 1)), max_size=4), ws).map(
        lambda t: t[0] + "(" + "".join(t[1]) + t[2] + ")"
    )
    return st.one_of(atom, lst)


@settings(max_examples=300, deadline=None)
@given(st.lists(_tree(), min_size=1, max_size=3), ws)
def test_round_trip_property(parts, tail):
    text = "".join(parts) + tail
    # Adjacent bare atoms with no whitespace merge into one token; that is fine, the
    # round trip must still be exact.
    assert sexpr.dumps(sexpr.loads(text)) == text


@settings(max_examples=300, deadline=None)
@given(st.text(st.characters(blacklist_categories=("Cs",)), max_size=30))
def test_quote_unquote_property(s):
    assert sexpr.loads("(x " + sexpr.quote(s) + ")").root.arg(0) == s
