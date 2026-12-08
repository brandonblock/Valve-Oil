# Proposal

## Why

With a QIDI Box attached, printing from the external spool needs Use QIDI Box (`enable_box`) off, and the only places to set it are the print dialogs of Fluidd, VO UI, and the VO screen, or a toggle behind VO UI's Box settings gear. A print sent straight from a slicer never shows a dialog, so it runs with whatever was last set. In issue #553 the operator had the external spool loaded at the toolhead and the Box's tube off the hub. Each print from OrcaSlicer still loaded Box slot 1A, which fed filament out of the disconnected hub onto the floor and paused with `QDE_004_005`. Print start had the sensor readings to know the toolhead held the external spool's filament and did nothing with them.

## What Changes

- Print start recognizes filament at the toolhead with the Box hub sensor clear, while Use QIDI Box is on, as the external spool's. A print that uses one filament prints it from the external spool for that print, turns the Box back on at the end, and says so in the console. A print that uses several filaments pauses before any Box motion and asks the operator to print every filament from the external spool or cancel. VO UI and the VO screen show that choice. Resume from any other client prints from the external spool.
- Valve Oil's OrcaSlicer and QIDI Studio start G-code tells print start whether the print uses more than one filament.
- VO UI's Box card and the VO screen's Box tab get a printer-wide Use QIDI Box toggle. VO UI's Box settings dialog no longer lists it.
- VO UI's print dialog and the VO screen's print setup offer External spool as a filament source for the print they start, instead of a Use QIDI Box switch. Choosing it prints every filament from the external spool for that print only, and the Box comes back on at the end. With Use QIDI Box off, both show every filament on the external spool and say the Box is off. **BREAKING** for operators who used the print dialog's switch to leave the Box off for later prints. They now use the Box card's toggle.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: print start prints from external spool filament it finds at the toolhead with the hub clear, and the print dialog's filament source choice applies to one print.
- `valve-oil-home-controls`: the Box card has the printer-wide Use QIDI Box toggle, shared with the VO screen's Box tab.
- `valve-oil-screen`: the print setup's external spool choice applies to one print, as in VO UI, instead of saving Use QIDI Box.

## Impact

- `installer/klipper/macros/filament.cfg` (`OPTIMIZED_START_PRINT_FILAMENT_PREP`), a new choice command and its status in a Valve Oil Klipper extra, and the `RESUME` path while that choice is pending.
- `orcaslicer_gcode/<printer>/start.gcode` and `qidistudio_gcode/<printer>/start.gcode`, and the start-print G-code path contract in `openspec/contracts/gcode-paths/`.
- VO UI: `ui/src/components/PrintDialog.tsx`, the Box card in `ui/src/components/home-deck/BoxDeck.tsx`, `ui/src/components/box/BoxSettingsDialog.tsx`, the paused-print choice, and en/es/ru strings.
- VO screen: `rust/crates/vo-screen/src/screens/print_setup.rs`, the Box tab under `screens/qbox/`, and the paused-print choice.
- Tests in `installer/tests/` (G-code flow harness), `ui/`, and `rust/crates/vo-screen/`.
- The Fluidd fork's print dialog keeps its own Use QIDI Box switch. OrcaSlicer's QIDI print dialog fix is a separate OrcaSlicer change.
