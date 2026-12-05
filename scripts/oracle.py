#!/usr/bin/env python3
"""Check kicad-semdiff against KiCad itself on every fixture board.

For each fixture in fixtures/manifest.json:

1. schematic: ``kicad-cli sch export netlist`` vs our netlist: every net must have the
   same pins and the same name, and every component the same value and footprint;
2. board: KiCad's pcbnew module vs our board reader: footprints (value, footprint,
   side, position, rotation), pad-to-net assignments and per-net copper length/vias;
3. write-back: change one Value with ``kicad-semdiff set-field``, then KiCad must load
   the edited file, show the new value, and give the same nets as before.

Writes a Markdown table (also to $GITHUB_STEP_SUMMARY when set) and a JSON report.
Exit status 1 if anything disagrees. Needs kicad-cli and KiCad's Python bindings.
"""

import argparse
import json
import math
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

from kicad_semdiff import edit, sexpr  # noqa: E402
from kicad_semdiff.kicadnet import compare, read_kicad_netlist  # noqa: E402
from kicad_semdiff.pcb import read_pcb  # noqa: E402
from kicad_semdiff.schematic import read_schematic  # noqa: E402


def run(cmd, **kw):
    res = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if res.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed ({res.returncode}):\n{res.stdout}\n{res.stderr}")
    return res.stdout


def kicad_netlist(sch: str, out: str):
    run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadsexpr", "-o", out, sch])
    return read_kicad_netlist(out)


def pcbnew_dump(pcb: str) -> dict:
    return json.loads(run([sys.executable, os.path.join(HERE, "pcbnew_dump.py"), pcb]))


def compare_pcb(ours, theirs: dict) -> dict:
    problems = []
    oc = ours.components
    # REF** / G*** footprints are logos and graphics; our reader skips them on purpose.
    tc = {r: c for r, c in theirs["components"].items() if "*" not in r}
    for ref in sorted(set(oc) | set(tc)):
        a, b = oc.get(ref), tc.get(ref)
        if a is None or b is None:
            problems.append(f"footprint {ref}: only in {'kicad' if a is None else 'ours'}")
            continue
        if (a.value, a.footprint, a.layer) != (b["value"], b["footprint"], b["layer"]):
            problems.append(f"{ref}: ours {a.value}/{a.footprint}/{a.layer} kicad {b['value']}/{b['footprint']}/{b['layer']}")
        (x, y, r), (bx, by, br) = a.position, b["position"]
        if math.dist((x, y), (bx, by)) > 1e-4 or abs(((r - br) + 180) % 360 - 180) > 1e-3:
            problems.append(f"{ref}: position ours {a.position} kicad {b['position']}")
    ours_nets = {frozenset(n.nodes): n.name for n in ours.nets}
    kicad_nets = {frozenset(tuple(x.rsplit(".", 1)) for x in nodes): name for name, nodes in theirs["nets"].items()}
    same_pins = sum(1 for s in kicad_nets if s in ours_nets)
    same_name = sum(1 for s, n in kicad_nets.items() if ours_nets.get(s) == n)
    for s, n in kicad_nets.items():
        if ours_nets.get(s) != n:
            problems.append(f"net {n!r} ({len(s)} pads): ours {ours_nets.get(s)!r}")
    for s, n in ours_nets.items():
        if s not in kicad_nets:
            problems.append(f"our net {n!r} ({len(s)} pads) not in kicad")
    routing_bad = 0
    for net, d in theirs["routing"].items():
        o = ours.routing.get(net)
        if o is None or abs(o["length_mm"] - d["length_mm"]) > 0.01 or o["vias"] != d["vias"]:
            routing_bad += 1
            if routing_bad <= 10:
                problems.append(f"routing {net!r}: ours {o} kicad {d}")
    return {
        "footprints": [len(oc), len(tc)],
        "nets": [len(ours_nets), len(kicad_nets)],
        "nets_same_pins": same_pins,
        "nets_same_pins_and_name": same_name,
        "routed_nets": len(theirs["routing"]),
        "routing_mismatches": routing_bad,
        "problems": problems[:60],
        "exact": not problems,
    }


def writeback(fx, src_dir: str, work: str, before_net, check_pcb: bool) -> dict:
    """Edit one Value in the schematic and the board, then let KiCad read the result."""
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(src_dir, work)
    root_sch = os.path.join(work, fx["schematic"])
    pcb = os.path.join(work, fx["pcb"])
    # Pick a component with a Value field, on the root sheet if it has one, else a sub-sheet.
    sheets = [root_sch] + sorted(
        os.path.join(work, f["path"]) for f in fx["files"]
        if f["path"].endswith(".kicad_sch") and f["path"] != fx["schematic"]
    )
    ref = sch = doc = None
    for sch in sheets:
        doc = sexpr.load(sch)
        for node in doc.root.find_all("symbol"):
            props = {p.arg(0): p.arg(1) for p in node.find_all("property")}
            r = props.get("Reference", "")
            if r and not r.startswith("#") and "Value" in props:
                ref = r
                break
        if ref:
            break
    out = {"ref": ref, "sheet": os.path.basename(sch)}
    if ref is None:
        out["skipped"] = "no symbol found"
        return out
    new_value = "SEMDIFF_EDIT"
    original = open(sch, "rb").read()
    assert edit.set_field(doc, ref, "Value", new_value) >= 1
    sexpr.dump(doc, sch)
    edited = open(sch, "rb").read()
    changed_lines = sum(1 for a, b in zip(original.splitlines(), edited.splitlines()) if a != b)
    after = kicad_netlist(root_sch, os.path.join(work, "edited.net"))
    actual_ref = ref
    if ref not in after.components:  # multi-instance sheets: instance refs differ
        actual_ref = next((r for r, c in after.components.items() if c.value == new_value), ref)
    out["schematic"] = {
        "lines_changed": changed_lines,
        "kicad_sees_value": after.components.get(actual_ref) is not None and after.components[actual_ref].value == new_value,
        "nets_unchanged": {frozenset(n.nodes): n.name for n in after.nets}
        == {frozenset(n.nodes): n.name for n in before_net.nets},
    }
    pdoc = sexpr.load(pcb)
    if check_pcb and edit.set_field(pdoc, actual_ref, "Value", new_value):
        sexpr.dump(pdoc, pcb)
        dump = pcbnew_dump(pcb)
        out["pcb"] = {"kicad_sees_value": dump["components"].get(actual_ref, {}).get("value") == new_value}
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="oracle-results")
    ap.add_argument("--fixtures", default=os.environ.get("KICAD_SEMDIFF_FIXTURES", os.path.join(ROOT, "fixtures", "cache")))
    ap.add_argument("--no-pcb", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    manifest = json.load(open(os.path.join(ROOT, "fixtures", "manifest.json"), encoding="utf-8"))
    version = run(["kicad-cli", "version"]).strip()
    if not a.no_pcb and subprocess.run([sys.executable, "-c", "import pcbnew"], capture_output=True).returncode:
        print("KiCad's pcbnew Python module is not available: board checks skipped")
        a.no_pcb = True
    report = {"kicad_cli": version, "fixtures": []}
    rows = []
    ok = True
    for fx in manifest["fixtures"]:
        base = os.path.join(a.fixtures, fx["name"])
        sch = os.path.join(base, fx["schematic"])
        entry = {"name": fx["name"], "repo": fx["repo"], "commit": fx["commit"]}
        try:
            theirs = kicad_netlist(sch, os.path.join(a.out, fx["name"] + ".net"))
            agreement = compare(read_schematic(sch), theirs)
            entry["schematic"] = agreement.to_json()
            sch_ok = agreement.exact
            if a.no_pcb:
                entry["pcb"] = {"exact": True, "skipped": True}
            else:
                entry["pcb"] = compare_pcb(read_pcb(os.path.join(base, fx["pcb"])), pcbnew_dump(os.path.join(base, fx["pcb"])))
            entry["writeback"] = writeback(fx, base, os.path.join(a.out, "work", fx["name"]), theirs, not a.no_pcb)
        except Exception as exc:  # report and keep going
            entry["error"] = str(exc)[-2000:]
            ok = False
            rows.append(f"| {fx['name']} | error | | | | |")
            report["fixtures"].append(entry)
            continue
        wb = entry["writeback"]
        wb_ok = "skipped" in wb or (
            wb["schematic"]["kicad_sees_value"] and wb["schematic"]["nets_unchanged"]
            and wb["schematic"]["lines_changed"] == 1 and wb.get("pcb", {}).get("kicad_sees_value", True)
        )
        s = entry["schematic"]["nets"]
        p = entry["pcb"]
        ok = ok and sch_ok and p["exact"] and wb_ok
        pcb_cell = "skipped" if p.get("skipped") else (
            f"{p['nets_same_pins_and_name']}/{p['nets'][1]} nets, {p['footprints'][1]} footprints, "
            f"{p['routed_nets'] - p['routing_mismatches']}/{p['routed_nets']} routed nets"
            + (" ✅" if p["exact"] else " ❌")
        )
        rows.append(
            f"| [{fx['name']}](https://github.com/{fx['repo']}/tree/{fx['commit']}) "
            f"| {s['same_pins_and_name']}/{s['kicad']}"
            f" | {entry['schematic']['components']['kicad']} {'✅' if sch_ok else '❌'}"
            f" | {pcb_cell} | {'✅' if wb_ok else '❌'} |"
        )
        report["fixtures"].append(entry)
    md = [
        f"### kicad-semdiff vs KiCad ({version})",
        "",
        "| Fixture | Schematic nets: same pins and name / KiCad's | Components | Board (pcbnew) | Write-back |",
        "|---|---|---|---|---|",
        *rows,
        "",
    ]
    text = "\n".join(md)
    print(text)
    with open(os.path.join(a.out, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1)
    with open(os.path.join(a.out, "summary.md"), "w", encoding="utf-8") as fh:
        fh.write(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
    if not ok:
        for e in report["fixtures"]:
            s = e.get("schematic", {})
            probs = (s.get("nets", {}).get("partition_mismatches", []) + s.get("nets", {}).get("name_mismatches", [])
                     + s.get("components", {}).get("mismatches", []))
            for pr in probs[:25]:
                print(f"{e['name']} schematic: {pr}")
            for pr in e.get("pcb", {}).get("problems", [])[:25]:
                print(f"{e['name']} pcb: {pr}")
            if "error" in e:
                print(f"{e['name']} error: {e['error']}")
            if "writeback" in e:
                print(f"{e['name']} writeback: {e['writeback']}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
