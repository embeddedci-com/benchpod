# JLCPCB export (tools/jlc)

One command turns a board into the files JLCPCB needs, after a set of safety checks. The tool only
reads the KiCad files. It never saves or changes them: the checks run on temporary copies.

```bash
tools/jlc/jlc-export --list                  # boards and their PCBA type
tools/jlc/jlc-export wifi-bridge             # one board
tools/jlc/jlc-export analog digital          # several
tools/jlc/jlc-export all                     # every board that is not optional
tools/jlc/jlc-export pogo-fixture            # optional boards only run when named
tools/jlc/jlc-export analog --allow-dirty    # trial run with uncommitted changes (marked DIRTY)
tools/jlc/jlc-export analog --out /some/dir  # default output is fab/ at the repo root
```

`jlc-export` is a small shell wrapper. It finds a Python that has KiCad's `pcbnew` module (the one
bundled with KiCad on macOS, or set `KICAD_PYTHON`) and runs `jlc_export.py`. `kicad-cli` must be on
the PATH. There are no checks you can switch off.

## Digital v4r1 development pull-ups

Keep digital R193 and R194 DNP and excluded from the BOM and position files.
Check e enforces all three flags for the digital board's `manual_only` references.
Only hand-fit the two 4.7 kΩ 0805 parts for development with an unmodified analog 4.0
module. This restores an always-on pull-up path into an unpowered module.
Remove both before fitting analog 4.1 or a 4.0 module with local pull-ups.

## Checks

All checks run before any fab file is written. One FAIL means exit code 1, no fab files, and a
`checks-failed.txt` in `fab/<board>/`.

| | Check | What fails it |
|---|---|---|
| a | Git | Uncommitted or untracked changes in the board folder or `pcb/libs`. `--allow-dirty` lets it pass and puts DIRTY in the folder name, every file name and the manifest. |
| b | Zone fill | A zone is not filled in the saved file, or its filled area differs from a fresh refill by more than 0.5% (or 1 mm2). Refill (B) and save in KiCad. Rule areas are skipped. |
| c | DRC | Any error, any unconnected item, any schematic-parity issue that is not listed as informational, or more warnings of a type than the accepted baseline. Violations excluded in KiCad's DRC dialog are ignored and listed. |
| d | ERC | Any error that is not in the accepted list, or more warnings of a type than the baseline. |
| e | Schematic vs PCB | LCSC field, DNP, exclude-from-BOM or value differs between the schematic and the PCB footprint, or a reference exists on one side only (board-only footprints are fine). |
| f | BOM completeness | An assembled footprint (not DNP, not excluded from BOM, has pads, not excluded from position files) has no LCSC number matching `C<digits>`. Parts that are not assembled, such as mounting holes and test pads, must be marked exclude-from-BOM in KiCad. |
| g | Assembly side | Economic assembly with any assembled part on the bottom. For standard boards the number of bottom parts is reported. |
| h | Silkscreen | The `silk_text` from `boards.json` is not on F.SilkS or B.SilkS. |
| i | Output cross-check | After generating in a temp folder: BOM and CPL headers, every designator exactly once in both, no duplicates, every CPL position inside the board outline, every copper layer, both masks, both silks, Edge.Cuts, PTH and NPTH drill files in the gerber zip; on every copper layer the filled copper area in the gerber is at least the filled zone area in the board file (2% tolerance), so a pour that did not reach the gerbers fails. Gerbers, drill files and CPL must share one origin (the board's drill/place file origin, or absolute coordinates when none is set): the outline in the gerbers must sit where the CPL's frame puts it, and every hole and every CPL position must lie inside that outline. Only then the files move to the output folder. |
| j | Schematic BOM and PCB BOM match | The BOM exported from the schematic and the JLC BOM built from the PCB list the same assembled designators with the same LCSC number, and the same quantity per LCSC number. |
| k | Connectors did not move | A connector (reference J, CN, USB or P) moved more than 0.01 mm, turned, changed side or footprint, was added or was removed since the previous version: the git tag in `previous` in `boards.json`. Positions are measured from the top left corner of the board outline. Mounting holes and buttons are not compared. |

## Output

`fab/<board>/<revision>[-DIRTY]/` (the `fab/` folder is not tracked by git):

- `<board>-<rev>-gerbers.zip`: gerbers and drill files (same options as the old Wi-Fi bridge script)
- `<board>-<rev>-bom-jlc.csv` and `<board>-<rev>-cpl-jlc.csv`: upload these to JLCPCB
- `<board>-<rev>-bom-kicad.csv`: grouped BOM with manufacturer and description, for the internal BOM import
- `order-options.md`: board facts read from the file, the fixed ordering policy, a list of settings to
  confirm and a pre-order checklist (also printed)
- `manifest.json`: board, revision, git commit, dirty flag, KiCad version, time, check results, counts and the SHA-256 of every file

Positions are measured from the board's drill/place file origin with Y up, the same frame as the
gerbers and drill files. Rotation is KiCad's orientation for top parts and 180 minus KiCad's orientation
for bottom parts (JLC reads the bottom mirrored; the same rule as kicad-jlcpcb-tools). Without the mirror,
polarized bottom parts at 0 or 180 degrees are placed turned around. If a footprint needs a correction in
JLCPCB's preview, put it in `rotation_offsets` for that board in `boards.json` (footprint name to
degrees) and export again. A footprint whose origin is pin 1 (pin headers) shows up shifted in the
preview: list it in `position_from_pads` and its position becomes the middle of its pads.
Always check the rotations in the assembly preview.

JLC asks for a confirmation when its package name differs from our footprint name, even if the pads fit
(U67 on the analog board: our SOT-23-6 is JLC's TSOP-6-1.5mm). After checking the pads, put JLC's name in
`bom_footprint_names` for that board (LCSC number to package name). It only changes the JLC BOM file.

## Updating the accepted baseline

`boards.json` has an `accepted` block per board:

- `drc_warnings` and `erc_warnings`: allowed count per warning type. A higher count fails.
- `erc_errors`: the reviewed ERC errors, each as type, sheet path and item description, with a
  `reason`. A new error that is not in the list fails. Replace `CONFIRM: reviewed?` with a real reason
  once you have looked at it.
- `parity_info`: schematic-parity types that are only informational (for example
  `footprint_filters_mismatch`, because the LCSC footprints do not match the symbol filters on purpose).
- `parity_warnings`: allowed count per other parity type.
- `connector_changes`: connectors that moved on purpose since `previous`, as reference to the exact
  text check k printed (for example `"J5": "moved +0.500, +0.000 mm (...)"`). Another move of the same
  connector fails again. Check the case, the panels and the mating boards first.

After ordering a version, tag it. When you start the next one, set `previous` to that tag and empty
`connector_changes`. A board without an earlier version has `"previous": null`.

The tool prints an info line when a baseline is higher than what it found, so you can tighten it.
Never raise a number just to get a pass: look at the new items first.

`order_options` (per board, on top of `defaults`) feeds `order-options.md`. A value containing
`CONFIRM` is listed under "Confirm before ordering".

## Self test

`python3 tools/jlc/selftest.py` (it starts the tool with KiCad's Python itself) proves on temporary
copies that a missing zone fill, a changed LCSC field and a dirty git state each make the export fail,
that a missing copper pour or a mismatched origin in the output files is caught, and that a moved
connector fails unless that exact move is accepted.

## Not covered here

The 3D-printed parts (the Wi-Fi bridge case and the flash fixture stand) and their hardware are
exported with a separate private tool.
