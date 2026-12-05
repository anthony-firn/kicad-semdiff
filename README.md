# kicad-semdiff

**What changed in a KiCad schematic or board, in the words a reviewer uses: parts, values,
footprints, BOM lines and which pins are on which net.** It reads KiCad 8/9 `.kicad_sch` and
`.kicad_pcb` files directly (no KiCad install needed), compares two git revisions, and a GitHub
Action posts the result on the pull request.

Text diffs of KiCad files are unreadable, and picture diffs (KiRI, KiDiff, kicadiff) show *where*
something moved but not *what it means electrically*. kicad-semdiff resolves the schematic's
connectivity the way KiCad does, then compares nets by their pins, so a renamed net shows as a
rename, a re-annotated part as a re-annotation, and a pin that moved to another net as exactly that.

<!-- example:start -->
<!-- example:end -->

## Use it

```sh
pip install git+https://github.com/anthony-firn/kicad-semdiff   # Python 3.10+, no dependencies

kicad-semdiff git --base main                      # working tree vs main, every changed KiCad project
kicad-semdiff git --base v1.0 --head v1.1 --format md > review.md
kicad-semdiff diff old/board.kicad_sch new/board.kicad_sch --format json
kicad-semdiff netlist board.kicad_sch              # our netlist and part list as JSON
kicad-semdiff set-field board.kicad_sch R1 Value 4k7   # edit in place, one-line git diff
```

### GitHub Action

```yaml
on:
  pull_request:
    paths: ["**/*.kicad_sch", "**/*.kicad_pcb"]
permissions:
  contents: read
  pull-requests: write
jobs:
  kicad-diff:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0          # the base commit must be present
          persist-credentials: false
      - uses: anthony-firn/kicad-semdiff@main
```

It posts one comment and updates it on every push, and writes the same report to the job summary.
Inputs: `paths`, `comment`, `summary`, `fail-on-change`; outputs: `changed`, `report`, `json`.
Pull requests from forks get a read-only token, so the comment step only warns there.

## Checked against KiCad itself

<!-- oracle:start -->
<!-- oracle:end -->

## Limits

- KiCad 8 and 9 files only (format versions 20231120/20250114 for schematics, 20240108/20241229
  for boards). Other versions load with a warning and are untested. No Altium, OrCAD or Eagle.
- Buses are not resolved: nets that meet only through a bus are reported separately (with a warning).
- Text variables (`${VAR}`) in labels and values are not expanded.
- Not diffed: graphics, text notes, symbol/footprint geometry, pad shapes, zones and fills, DRC/ERC
  results, net classes, and positions on the schematic. Copper routing is summarised per net
  (length, via count), not shown.
- The schematic round trip is byte-for-byte (every token keeps its whitespace); edits through
  `set-field` change one token. It never adds new properties, since that would mean inventing
  KiCad layout attributes.

## License

Apache-2.0. The example board in `examples/paw3395` is CERN-OHL-P-2.0 (see its NOTICE.md).

Built with AI coding agents, which wrote most of the code and tests; I set the requirements and reviewed the results.
