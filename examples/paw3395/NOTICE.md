# Example board: PAW3395 mouse sensor breakout

Copied from [badjeff/paw3395-pcb](https://github.com/badjeff/paw3395-pcb) at commit
`b71e346fc04ef18c26e0e8638ce0333395d41a14` (files `paw3395.kicad_sch`, `paw3395.kicad_pcb`,
`paw3395.kicad_pro`). Licensed under the CERN Open Hardware Licence Version 2 - Permissive
(CERN-OHL-P-2.0), included here as [LICENSE](LICENSE). Copyright remains with the original author.

It is here so pull requests to this repository can show the GitHub Action commenting on a real
board. It is not covered by this repository's Apache-2.0 license.

## Modifications

- 2026-12-05, on this branch only (demo pull request #1): in `paw3395.kicad_sch`,
  R1's value changed from 10K to 4k7, both global labels MOTION renamed to MOTION_N, and C5
  marked do-not-populate; in `paw3395.kicad_pcb`, R1's value changed from 10K to 4k7. Nothing
  else was changed. The files on the main branch are unmodified.
