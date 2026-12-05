"""Property tests; they need hypothesis (installed by the [test] extra)."""

import pytest

from kicad_semdiff import sexpr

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
