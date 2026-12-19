# kicad-semdiff

**What changed in a KiCad schematic or board, in the words a reviewer uses: parts, values,
footprints, BOM lines and which pins are on which net.** It reads KiCad 8/9 `.kicad_sch` and
`.kicad_pcb` files directly (no KiCad install needed), compares two git revisions, and a GitHub
Action posts the result on the pull request.

[![CI](https://github.com/anthony-firn/kicad-semdiff/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/anthony-firn/kicad-semdiff/actions/workflows/ci.yml?query=branch%3Amain)

Text diffs of KiCad files are unreadable, and the open-source picture diffs (KiRI, KiDiff,
kicadiff) show *where* something moved but not *what it means electrically*. kicad-semdiff resolves
the schematic's connectivity the way KiCad does, then compares nets by their pins, so a renamed net
shows as a rename, a re-annotated part as a re-annotation, and a pin that moved to another net as
exactly that.

## Example

[OpenJBOD/rp2040](https://github.com/OpenJBOD/rp2040) commit
[`3c4495f`](https://github.com/OpenJBOD/rp2040/commit/3c4495f) "added pulldowns to SR latch pins".
`git diff` reports 30,138 added and 29,346 removed lines across three schematic files.
`kicad-semdiff git --base 04e6e3b --head 3c4495f` reports:

> **components: 4 added; nets: 5 gained/lost pins; 1 BOM line changed**
>
> **Components**
>
> |  | Ref | Change | Connections |
> |---|---|---|---|
> | ➕ | `R32` | `10k` · *(empty)* | `1`→`/LOUT`, `2`→`GND` |
> | ➕ | `R33` | `10k` · *(empty)* | `1`→`/~{LOUT}`, `2`→`GND` |
> | ➕ | `R34` | `10k` · *(empty)* | `1`→`/LSET`, `2`→`GND` |
> | ➕ | `R35` | `10k` · *(empty)* | `1`→`/LRESET`, `2`→`GND` |
>
> 5 nets changed only by the pins of parts added or removed above.
>
> **BOM**
>
> | Value | Footprint | Qty | Refs |
> |---|---|---|---|
> | `10k` | *(empty)* | 0 → 4 | +`R32, R33, R34, R35` |

The footprint is empty because the upstream commit left it empty; a reviewer would catch that here.

A refactor reads differently. In [`5a317ae`](https://github.com/OpenJBOD/rp2040/commit/5a317ae)
("schematic cleanup") the root sheet was split into MCU, Environment and Power sub-sheets. 36 nets
keep their pins but take new hierarchical names, so the report lists 36 renames rather than 36
removed and 36 added nets. J9 was deleted and placed again as J7, so it shows as a removal and an
addition (excerpt):

> **components: 1 added, 1 removed; nets: 36 renamed, 3 gained/lost pins**
>
> **Components**
>
> |  | Ref | Change | Connections |
> |---|---|---|---|
> | ➕ | `J7` | `TEMP1` · `Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical` | `1`→`/+3.3vSB`, `2`→`/Environment/T2_DATA`, `3`→`GND` |
> | ➖ | `J9` | `TEMP1` · `Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical` | was `1`→`/+3.3vSB`, `2`→`/T2_DATA`, `3`→`GND` |
>
> **Nets**
>
> |  | Net | Pins |
> |---|---|---|
> | renamed | `/FAN_ALERT` → `/Environment/ALERT` | `U1.13, U6.8` |
> | renamed | `/Fan Controller/PWM` → `/Environment/PWM` | `FAN1.4, FAN2.4, FAN3.4, FAN4.4, FAN5.4, U6.5` |
> | renamed | `/FAN_SCL` → `/Environment/SCL` | `U1.12, U6.2` |
> | renamed | `/FAN_SDA` → `/Environment/SDA` | `U1.11, U6.1` |
> | renamed | `/T1_DATA` → `/Environment/T1_DATA` | `R31.1, U1.29, U8.1` |
> | … | *(31 more renames)* | |

The example board files are CERN-OHL-P-2.0, © their authors.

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
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0          # the base commit must be present
          persist-credentials: false
      - uses: anthony-firn/kicad-semdiff@635f161b9ef59f4d2b57a15d4349841d60aa5284 # v0.1.1
```

Both actions are pinned to a full commit SHA, since a tag can be moved. The action needs Python
3.10+ (preinstalled on GitHub's Ubuntu runners) and nothing else.

It posts one comment and updates it on every push, and writes the same report to the job summary.
Inputs: `paths`, `comment`, `summary`, `fail-on-change`, `github-token`, `comment-author`; outputs:
`changed`, `report`, `json`. `changed` is `true` when anything semantic changed or a file could not
be read. Pull requests from forks get a read-only token, so the comment step only warns there.

### Security

The design files in a pull request are untrusted input, and the report goes into a comment that
other people read.

- Use the `pull_request` trigger, as above. Don't run this (or any job that reads a pull request's
  files) under `pull_request_target` or `workflow_run` with a checkout of the pull request's head:
  those runs have a write token and the repository's secrets.
- The action runs its Python with `-I` from an empty temporary folder, so no module in the
  checkout can replace its code or the standard library.
- Every string from a design file (values, footprints, references, pins, net and field names,
  paths) is shown inside a Markdown code span, so it cannot turn into links, images, HTML or
  @mentions. Newlines, control, bidi, zero-width and other invisible characters and combining
  marks are shown as escapes (`\n`, `\u202e`), and a backslash from the file is shown doubled, so
  an escape cannot be faked. CI renders [18 hostile strings](tests/crafted.py) through GitHub's
  own Markdown API to check this.
- Sheet files must resolve to `.kicad_sch` files inside the project folder, and symlinks in the
  working tree are not followed.
- It only edits an earlier comment that starts with its marker and was written by the login in
  `comment-author`, which is `github-actions[bot]` by default. If you pass another
  `github-token`, set `comment-author` to that token's own login, as a fixed string. Never set it
  from a value the pull request controls, such as `github.actor` or anything in
  `github.event.pull_request`: the author of the pull request could then plant a comment the
  report would be written into.

## Checked against KiCad itself

The [`kicad` CI job](https://github.com/anthony-firn/kicad-semdiff/actions/workflows/ci.yml) installs
KiCad 9 from the official PPA (KiCad 10 runs too, as an extra) and runs
[`scripts/oracle.py`](scripts/oracle.py) on eight open-source boards, each pinned to a commit and
checked by SHA-256 ([`fixtures/manifest.json`](fixtures/manifest.json); the files are downloaded, not
vendored). For each board:

1. **Schematic netlist.** `kicad-cli sch export netlist` against our netlist. Every KiCad net must
   have a net in ours with exactly the same pins and the same name, and the part lists must match.
2. **Board.** KiCad's own `pcbnew` Python module loads the `.kicad_pcb`. Footprints (value,
   footprint, side, position within 0.0001 mm, rotation), every pad's net, and each net's track
   length (within 0.01 mm) and via count must match ours. (`kicad-cli pcb export ipc356` cuts
   references to 6 characters and pin names to 4, so it can't serve as the reference.)
3. **Write-back.** `set-field` changes one part's Value. The file's git diff must be one line,
   KiCad must read the new value, and KiCad's netlist must not change.

Result with KiCad 9.0.9 (KiCad 10.0.8 gives the same table):

| Board (license) | Sheets | Schematic nets, same pins and name | Parts | Board: pad nets · footprints · routed nets | Write-back |
|---|---|---|---|---|---|
| [ADF4158 PLL](https://github.com/daniestevez/ADF4158_PCB/tree/da14144caf7b5aac27e8aff3c27dd1bad9d9071d) (CERN-OHL-P) | 4 | 56/56 | 83 ✅ | 56/56 · 83 · 47/47 ✅ | ✅ |
| [OpenJBOD RP2040](https://github.com/OpenJBOD/rp2040/tree/4d657ca34d95ce67ebfae65a99e9a0d66d440883) (CERN-OHL-P) | 5 | 144/144 | 127 ✅ | 144/144 · 127 · 83/83 ✅ | ✅ |
| [VESC 6](https://github.com/craigg96/VESC6_OPEN_HARDWARE/tree/1a11171913bd54e77269862e8c9f013df70e8481) (MIT) | 6 | 117/117 | 128 ✅ | 117/117 · 127 · 92/92 ✅ | ✅ |
| [mikoto](https://github.com/zhiayang/mikoto/tree/86318f6c69495b8308354b6393d85229177b26ae) (Apache-2.0) | 1 | 93/93 | 67 ✅ | 93/93 · 67 · 60/60 ✅ | ✅ |
| [BFO-9000](https://github.com/keebio/bfo9000-pcb/tree/984cb91ef5d5e1b03571d9ab189e3f19bce9ca7e) (MIT) | 1 | 84/84 | 122 ✅ | 84/84 · 122 · 75/75 ✅ | ✅ |
| [PAW3395](https://github.com/badjeff/paw3395-pcb/tree/b71e346fc04ef18c26e0e8638ce0333395d41a14) (CERN-OHL-P) | 1 | 16/16 | 18 ✅ | 16/16 · 18 · 13/13 ✅ | ✅ |
| [STM32 guitar pedal](https://github.com/GuitarML/GuitarPedalSTM32/tree/72dfd26114fa515f8440eb86c7d32173be304a98) (MIT) | 5 | 131/131 | 101 ✅ | 131/131 · 101 · 75/75 ✅ | ✅ |
| [TS/Rat pedal](https://github.com/GuitarML/GuitarPedalPCBs/tree/e2fa7e1e22f4939215cfbb1d5a3df2a66068275e) (MIT) | 1 | 51/51 | 86 ✅ | 51/51 · 85 · 49/49 ✅ | ✅ |

692 of 692 schematic nets and 730 of 730 footprints[^refs] agree. The boards cover KiCad 8 and 9 files,
hierarchical sheets, local, global and hierarchical labels, rotated and mirrored symbols,
multi-unit op-amps, power symbols and no-connect flags. They have no buses (see Limits).

The unit tests (`pytest`) also check that every fixture file round-trips byte for byte, that each
board diffed against itself is empty, and that scripted edits (value, footprint, DNP, label rename,
pin moved to another net, re-annotation) come out as exactly that change. Small synthetic
schematics cover the connectivity rules one by one.

[^refs]: Footprints are compared by reference. The 157 footprints whose reference contains `*`
    (`REF**`, `G***`: cut-outs, mounting holes and logos on OpenJBOD, VESC 6 and BFO-9000) are
    not parts; kicad-semdiff skips them and the check drops them from KiCad's side too. Where a
    board reuses a reference (`H4` on BFO-9000; `CAN` and `swGnd` on two others), one footprint per
    reference is compared on both sides.

## Develop

```sh
git clone https://github.com/anthony-firn/kicad-semdiff && cd kicad-semdiff
python -m pip install -e '.[test]'
python scripts/fetch_fixtures.py     # the 8 pinned boards, about 16 MB, into fixtures/cache
python -m pytest
```

Without the fixture boards, their tests are skipped and pytest says so at the end of the run. The
comparison with KiCad needs KiCad 9 (`kicad-cli` and its `pcbnew` Python module):
`python3 scripts/oracle.py --out oracle-results`. CI runs it on every push.

## Limits

- KiCad 8 and 9 files only (format versions 20231120/20250114 for schematics, 20240108/20241229
  for boards). Other versions, including KiCad 10's own format, load with a warning and are
  untested. No Altium, OrCAD or Eagle yet.
- Buses are not resolved: nets that meet only through a bus are reported separately (with a warning).
- Text variables (`${VAR}`) in labels and values are not expanded.
- Hierarchies stop, with a warning, at 64 levels, 10,000 sheet instances or 500,000 symbol, pin,
  wire and label instances. Real boards are far below that (the largest fixture uses 1,712).
- Not diffed: graphics, text notes, symbol/footprint geometry, pad shapes, zones and fills, DRC/ERC
  results, net classes, and positions on the schematic. Copper routing is summarised per net
  (length, via count), not shown.
- Parts are matched by KiCad's stable IDs, then by reference. A part deleted and placed again gets
  a new ID, so it shows as one removal and one addition (J9/J7 above).
- When nets split or merge, the report pairs old and new nets by shared pins and lists the pins
  that moved; it does not show the split or merge as such.
- The reader round-trips schematics and boards byte for byte (every token keeps the whitespace
  before it). `set-field` changes one token and never adds a property, because a new property
  needs KiCad layout attributes it would have to invent.

## License

Apache-2.0. The example board in `examples/paw3395` is CERN-OHL-P-2.0 (see its NOTICE.md).

Built with AI coding agents, which wrote most of the code and tests; I set the requirements and reviewed the results.
