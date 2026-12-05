"""Lossless S-expression reader and writer for KiCad files.

Every token keeps the whitespace that came before it, so ``dumps(loads(text)) == text``
holds byte for byte for any input the reader accepts (KiCad 8/9 ``.kicad_sch``,
``.kicad_pcb``, ``.kicad_sym``, ``.kicad_mod`` and exported ``.net`` files).

Editing an atom with :meth:`Atom.set` changes only that token, so a value edit written
back produces a one-line diff in git.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterator, Union

__all__ = ["Atom", "SList", "Document", "ParseError", "loads", "dumps", "load", "dump", "quote"]


class ParseError(ValueError):
    pass


_TOKEN = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<open>\()
  | (?P<close>\))
  | (?P<atom>[^\s()"]+)
    """,
    re.VERBOSE | re.DOTALL,
)


def _string_end(text: str, start: int) -> int:
    """Index just past the closing quote of the string starting at ``start``.

    A plain scan with ``str.find``: a regex for escaped strings backtracks with a few hundred
    bytes of memory per character, which a large crafted string turns into gigabytes.
    """
    i = start + 1
    while True:
        q = text.find('"', i)
        if q < 0:
            raise ParseError(f"unterminated string at offset {start}")
        b = q
        while b > start + 1 and text[b - 1] == "\\":
            b -= 1
        if (q - b) % 2 == 0:  # an even run of backslashes does not escape the quote
            return q + 1
        i = q + 1


_UNESCAPE = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}


def _unquote(raw: str) -> str:
    body = raw[1:-1]
    if "\\" not in body:
        return body
    out = []
    i = 0
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            out.append(_UNESCAPE.get(nxt, "\\" + nxt))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def quote(value: str) -> str:
    """Quote a string the way KiCad writes it."""
    esc = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{esc}"'


@dataclass(eq=False)
class Atom:
    raw: str
    pre: str = ""

    @property
    def is_string(self) -> bool:
        return self.raw.startswith('"')

    @property
    def value(self) -> str:
        return _unquote(self.raw) if self.is_string else self.raw

    def set(self, value: str, *, as_string: bool | None = None) -> None:
        """Replace the token, keeping its leading whitespace."""
        if as_string is None:
            as_string = self.is_string
        self.raw = quote(value) if as_string else value

    def __repr__(self) -> str:
        return f"Atom({self.raw!r})"


@dataclass(eq=False)
class SList:
    items: list["Node"] = field(default_factory=list)
    pre: str = ""
    tail: str = ""  # whitespace before the closing parenthesis

    # -- navigation helpers -------------------------------------------------------------
    @property
    def head(self) -> str | None:
        if self.items and isinstance(self.items[0], Atom):
            return self.items[0].value
        return None

    def lists(self) -> Iterator["SList"]:
        for it in self.items:
            if isinstance(it, SList):
                yield it

    def find(self, name: str) -> "SList | None":
        for it in self.items:
            if isinstance(it, SList) and it.head == name:
                return it
        return None

    def find_all(self, name: str) -> list["SList"]:
        return [it for it in self.items if isinstance(it, SList) and it.head == name]

    def atoms(self) -> list[str]:
        """Values of the atoms after the head, skipping nested lists."""
        return [it.value for it in self.items[1:] if isinstance(it, Atom)]

    def arg(self, index: int = 0, default: str | None = None) -> str | None:
        vals = self.atoms()
        return vals[index] if index < len(vals) else default

    def get(self, name: str, default: str | None = None) -> str | None:
        """First atom of the child list ``(name value ...)``."""
        child = self.find(name)
        if child is None:
            return default
        return child.arg(0, default)

    def has_flag(self, name: str) -> bool:
        """True for a bare ``name`` atom (KiCad 8) or ``(name yes)`` (KiCad 9)."""
        for it in self.items[1:]:
            if isinstance(it, Atom) and it.value == name:
                return True
            if isinstance(it, SList) and it.head == name:
                v = it.arg(0)
                return v is None or v == "yes"
        return False

    def walk(self) -> Iterator["SList"]:
        stack = [self]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(reversed([c for c in node.items if isinstance(c, SList)]))

    def __repr__(self) -> str:
        return f"SList({self.head!r}, {len(self.items)} items)"


Node = Union[Atom, SList]


@dataclass(eq=False)
class Document:
    items: list[Node]
    tail: str = ""

    @property
    def root(self) -> SList:
        for it in self.items:
            if isinstance(it, SList):
                return it
        raise ParseError("document has no list")


def loads(text: str) -> Document:
    stack: list[SList] = []
    top: list[Node] = []
    pending_ws = ""
    pos = 0
    n = len(text)
    match = _TOKEN.match
    while pos < n:
        if text[pos] == '"':
            end = _string_end(text, pos)
            kind, tok, pos = "str", text[pos:end], end
        else:
            m = match(text, pos)
            if m is None:
                raise ParseError(f"bad token at offset {pos}")
            kind = m.lastgroup
            tok = m.group()
            pos = m.end()
        if kind == "ws":
            pending_ws = tok
            continue
        if kind == "open":
            node = SList(pre=pending_ws)
            (stack[-1].items if stack else top).append(node)
            stack.append(node)
        elif kind == "close":
            if not stack:
                raise ParseError(f"unbalanced ')' at offset {pos - 1}")
            stack.pop().tail = pending_ws
        else:
            (stack[-1].items if stack else top).append(Atom(tok, pending_ws))
        pending_ws = ""
    if stack:
        raise ParseError("unbalanced '(' at end of input")
    return Document(top, pending_ws)


def _emit(node: Node, out: list[str]) -> None:
    # Iterative to cope with deep nesting without recursion limits.
    stack: list[tuple[Node, int]] = [(node, 0)]
    while stack:
        cur, state = stack.pop()
        if isinstance(cur, Atom):
            out.append(cur.pre)
            out.append(cur.raw)
            continue
        if state == 0:
            out.append(cur.pre)
            out.append("(")
            stack.append((cur, 1))
            for child in reversed(cur.items):
                stack.append((child, 0))
        else:
            out.append(cur.tail)
            out.append(")")


def dumps(doc: Document) -> str:
    out: list[str] = []
    for it in doc.items:
        _emit(it, out)
    out.append(doc.tail)
    return "".join(out)


def load(path) -> Document:
    with open(path, "rb") as fh:
        data = fh.read()
    return loads(data.decode("utf-8"))


def dump(doc: Document, path) -> None:
    with open(path, "wb") as fh:
        fh.write(dumps(doc).encode("utf-8"))
