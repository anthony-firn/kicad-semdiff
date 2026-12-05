"""Command line: kicad-semdiff {diff,git,netlist,roundtrip,check-netlist,set-field}."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile

from . import __version__, edit, gitio, render, sexpr
from .diff import DesignDiff, diff_designs
from .kicadnet import compare, read_kicad_netlist
from .model import Design
from .pcb import read_pcb
from .schematic import read_schematic


def read_design(path: str | None, kind: str) -> Design:
    if path is None or not os.path.exists(path):
        return Design(kind=kind, source=path or "")
    return read_schematic(path) if kind == "schematic" else read_pcb(path)


def _kind_of(path: str) -> str:
    if path.endswith(".kicad_sch"):
        return "schematic"
    if path.endswith(".kicad_pcb"):
        return "pcb"
    raise SystemExit(f"error: {path}: expected a .kicad_sch or .kicad_pcb file")


def _emit(results: list[tuple[str, DesignDiff]], fmt: str, heading: str | None, out) -> None:
    if fmt == "json":
        json.dump([{"title": t, **d.to_json()} for t, d in results], out, indent=2, ensure_ascii=False)
        out.write("\n")
        return
    if fmt == "md":
        if heading:
            out.write(f"### {heading}\n\n")
        if not results:
            out.write("No KiCad schematic or board files changed.\n")
        for title, d in results:
            out.write(render.markdown(d, title))
            out.write("\n")
        return
    for title, d in results:
        out.write(render.text(d, title) + "\n")


def _failed(kind: str, old: str, new: str, err: Exception) -> DesignDiff:
    """A result row for a file that could not be read, instead of a traceback."""
    msg = f"could not read: {type(err).__name__}: {err}"
    return DesignDiff(kind=kind, old_source=old, new_source=new, error=msg[:500])


def _diff_files(kind: str, old: str | None, new: str | None) -> DesignDiff:
    try:
        return diff_designs(read_design(old, kind), read_design(new, kind))
    except Exception as err:  # one unreadable project must not hide the others
        return _failed(kind, old or "", new or "", err)


def cmd_diff(a) -> int:
    kind = _kind_of(a.new if a.new else a.old)
    d = _diff_files(kind, a.old, a.new)
    _emit([(os.path.basename(a.new), d)], a.format, a.heading, a.out)
    return 1 if a.exit_code and not d.empty else 0


def _safe_rev(rev: str) -> str:
    if rev.startswith("-") or not rev.strip():
        raise SystemExit(f"error: bad revision {rev!r}")
    return rev


def cmd_git(a) -> int:
    repo = os.path.abspath(a.repo)
    head = _safe_rev(a.head)
    base = _safe_rev(a.base)
    if not a.no_merge_base:
        base = gitio.merge_base(repo, base, head)
    changed = gitio.changed_files(repo, base, head)
    if a.paths:
        prefixes = tuple(p.rstrip("/") for p in a.paths)
        changed = [c for c in changed if c.startswith(prefixes) or c in prefixes]
    base_files = set(gitio.list_files(repo, base))
    head_files = set(gitio.list_files(repo, head))
    projects = gitio.projects_for(changed, [base_files, head_files])
    results: list[tuple[str, DesignDiff]] = []
    with tempfile.TemporaryDirectory(prefix="kicad-semdiff-") as tmp:
        for proj in projects:
            prefix = proj.directory + "/" if proj.directory else ""
            touched = {c.rsplit(".", 1)[-1] for c in changed if c.startswith(prefix)}
            try:
                for rev, files, sub in ((base, base_files, "base"), (head, head_files, "head")):
                    wanted = [f for f in files if f.startswith(prefix) and f.endswith(gitio.KICAD_EXT)]
                    gitio.export(repo, rev, wanted, os.path.join(tmp, sub))
            except Exception as err:
                results.append((proj.schematic, _failed("schematic", base, head, err)))
                continue
            for kind, rel in (("schematic", proj.schematic), ("pcb", proj.pcb)):
                # Any changed sheet re-diffs the whole hierarchy; the board only when it changed.
                if ("kicad_sch" if kind == "schematic" else "kicad_pcb") not in touched:
                    continue
                old = os.path.join(tmp, "base", *rel.split("/"))
                new = os.path.join(tmp, "head", *rel.split("/"))
                if not os.path.exists(old) and not os.path.exists(new):
                    continue
                d = _diff_files(kind, old, new)
                d.old_source, d.new_source = f"{base[:12]}:{rel}", f"{head[:12]}:{rel}"
                results.append((rel, d))
    _emit(results, a.format, a.heading, a.out)
    return 1 if a.exit_code and any(not d.empty for _, d in results) else 0


def cmd_netlist(a) -> int:
    design = read_design(a.file, _kind_of(a.file))
    json.dump(design.to_json(), a.out, indent=2, ensure_ascii=False)
    a.out.write("\n")
    return 0


def cmd_roundtrip(a) -> int:
    bad = 0
    for f in a.files:
        with open(f, "rb") as fh:
            data = fh.read()
        again = sexpr.dumps(sexpr.loads(data.decode("utf-8"))).encode("utf-8")
        ok = again == data
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {render.visible(f)} ({len(data)} bytes)")
    return 1 if bad else 0


def cmd_check_netlist(a) -> int:
    ours = read_schematic(a.schematic)
    kicad = read_kicad_netlist(a.kicad_net)
    agreement = compare(ours, kicad)
    json.dump({"schematic": a.schematic, **agreement.to_json()}, a.out, indent=2, ensure_ascii=False)
    a.out.write("\n")
    return 0 if agreement.exact else 1


def cmd_set_field(a) -> int:
    doc = sexpr.load(a.file)
    n = edit.set_field(doc, a.ref, a.field, a.value)
    if n == 0:
        print(render.visible(f"error: no {a.field!r} field found on {a.ref}"), file=sys.stderr)
        return 1
    sexpr.dump(doc, a.write or a.file)
    print(render.visible(f"set {a.field} of {a.ref} to {a.value!r} ({n} place{'s' if n != 1 else ''})"))
    return 0


def _run(a) -> int:
    try:
        if getattr(a, "output", None):
            with open(a.output, "w", encoding="utf-8") as fh:
                a.out = fh
                return a.fn(a)
        a.out = sys.stdout
        return a.fn(a)
    except SystemExit as err:
        if isinstance(err.code, str):  # our own "error: ..." messages
            print(render.visible(err.code), file=sys.stderr)
            return 2
        raise
    except Exception as err:
        # Names and text from files are escaped, so a crafted file name cannot start a log
        # line with "::error" (a workflow command) or send terminal control sequences.
        print(f"kicad-semdiff: error: {type(err).__name__}: {render.visible(err)}", file=sys.stderr)
        return 2


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="kicad-semdiff", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--format", choices=("md", "json", "text"), default="text")
        sp.add_argument("--heading", help="markdown heading above the report")
        sp.add_argument("--output", "-o", help="write here instead of stdout")
        sp.add_argument("--exit-code", action="store_true", help="exit 1 when anything changed")

    sp = sub.add_parser("diff", help="diff two files (.kicad_sch root sheets or .kicad_pcb)")
    sp.add_argument("old")
    sp.add_argument("new")
    common(sp)
    sp.set_defaults(fn=cmd_diff)

    sp = sub.add_parser("git", help="diff the KiCad projects changed between two git revisions")
    sp.add_argument("--repo", default=".")
    sp.add_argument("--base", default="HEAD", help="base revision (default HEAD)")
    sp.add_argument("--head", default="WORKTREE", help="head revision (default: working tree)")
    sp.add_argument("--no-merge-base", action="store_true",
                    help="compare against BASE itself, not the merge base of BASE and HEAD")
    sp.add_argument("paths", nargs="*", help="limit to these files or folders")
    common(sp)
    sp.set_defaults(fn=cmd_git)

    sp = sub.add_parser("netlist", help="print our netlist / component list as JSON")
    sp.add_argument("file")
    sp.add_argument("--output", "-o")
    sp.set_defaults(fn=cmd_netlist)

    sp = sub.add_parser("roundtrip", help="check that files survive read + write byte for byte")
    sp.add_argument("files", nargs="+")
    sp.add_argument("--output", "-o")
    sp.set_defaults(fn=cmd_roundtrip)

    sp = sub.add_parser("check-netlist", help="compare our netlist with one exported by kicad-cli")
    sp.add_argument("schematic")
    sp.add_argument("kicad_net")
    sp.add_argument("--output", "-o")
    sp.set_defaults(fn=cmd_check_netlist)

    sp = sub.add_parser("set-field", help="change one field (Value, Footprint, MPN, ...) in place")
    sp.add_argument("file")
    sp.add_argument("ref")
    sp.add_argument("field")
    sp.add_argument("value")
    sp.add_argument("--write", "-w", help="write the result here instead of over FILE")
    sp.set_defaults(fn=cmd_set_field)

    return _run(p.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
