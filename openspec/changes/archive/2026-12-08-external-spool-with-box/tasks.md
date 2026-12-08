# Tasks

## 1. Print start detection (Klipper)

- [x] 1.1 In `OPTIMIZED_START_PRINT_FILAMENT_PREP`, add the external-loaded test (Box on, Box available on the USB adapter, toolhead sensor detects filament, `box_extras.b_endstop_state` is 1, read through `vo_macro_status.hub_clear`) and read `TOOLCHANGES`. With one filament, take the existing external-tool branch with its own console line. Verify with a G-code flow harness test (`installer/tests/gcode_flow/`) that prep saves `enable_box` 0 and `vo_box_off_for_external_tool` 1, runs no `BOX_PRINT_START`, and that normal end turns the Box back on.
- [x] 1.2 Add `_VO_START_SPOOL_CHOICE` (pending flag and saved prep parameters). For a non-zero or missing `TOOLCHANGES`, prep sets it, logs the question, runs `PAUSE`, and returns. Verify with a harness test that no Box command or slot motion runs and the print is paused with the flag set.
- [x] 1.3 Make VO's `RESUME` handle a pending choice first. It clears the flag, saves `enable_box` 0 and `vo_box_off_for_external_tool` 1, reruns prep with the saved parameters and `SOURCE=EXTERNAL`, then resumes through Klipper's base resume from where prep left the toolhead. Verify with a harness test that resume takes the clean path, never `TRY_RESUME_PRINT`, and that a later tool change stays on the external spool.
- [x] 1.4 Clear the pending flag on cancel, error, and Klipper restart, and make sure cancel during a pending choice moves no Box slot. Verify with harness tests for cancel and for a second print after a cancelled one.
- [x] 1.5 Verify with harness tests that a hub sensor reading filament, a missing hub reading, an empty toolhead, Use QIDI Box off, and no Box attached all keep today's prep.

## 2. Slicer start G-code and contracts

- [x] 2.1 Pass `TOOLCHANGES=[total_toolchanges]` in `orcaslicer_gcode/<printer>/start.gcode` for every printer. Verify against OrcaSlicer's source that `total_toolchanges` is set before the start G-code and counts changes without a wipe tower, and add it to the G-code flow harness's slicer context.
- [x] 2.2 Leave `TOOLCHANGES` out of `qidistudio_gcode/<printer>/start.gcode`, because QIDI Studio's `total_toolchanges` counts only wipe-tower changes. Verify against QIDI Studio's source, and with a harness test that a QIDI Studio print asks.
- [x] 2.3 Update the start-print path contract in `openspec/contracts/gcode-paths/` for the new branch and pause, and regenerate its view (`openspec/contracts/README.md`). Verify with the contract check that `scripts/check_changed.py` runs.

## 3. VO UI

- [x] 3.1 Add a Use QIDI Box switch to the Box card header in `ui/src/components/home-deck/BoxDeck.tsx`. It is shown with a Box attached, disabled while not ready or while printing or paused, and saves through `boxCommands.setting('enable_box', …)`. Remove `enable_box` from `BoxSettingsDialog`. Verify with a component test and a screenshot of the card both on and off.
- [x] 3.2 In `ui/src/components/PrintDialog.tsx`, replace the Use QIDI Box switch with an External spool option in each filament's picker. Choosing it sets every filament to it and makes start write `value_t<n> = 'slot16'` for every file tool. With Use QIDI Box off, show every filament on the external spool with a line pointing to the Box card, and write no mapping. Keep the no-toolhead-filament warning. Verify with unit tests of the mapping commands for Box slots, external, and Box off.
- [x] 3.3 While a print is paused with `_VO_START_SPOOL_CHOICE` pending, show the question on Home's print card with Print from the external spool (sends `RESUME`) and Cancel print (the existing confirmed cancel). Verify with a component test against fake printer status.
- [x] 3.4 Add and translate the new strings in en, es, and ru (`ui/README.md`). Verify with the i18n check.

## 4. VO screen

- [x] 4.1 Add the Use QIDI Box switch to the Box tab (`rust/crates/vo-screen/src/screens/qbox/`), with the same visibility and lock rules as VO UI, saving through `commands::use_box`. Verify with a screen test and a rendered snapshot.
- [x] 4.2 In `screens/print_setup.rs`, replace the toggle with an External spool choice in each filament's slot list, with the same one-print mapping and Box-off display as VO UI. Update `app/files.rs` and `data/commands.rs` for the `slot16` mappings. Verify with unit tests matching VO UI's commands.
- [x] 4.3 Show the pending start question on the printing screen with Print from the external spool and Cancel print. Verify with a screen test against fake status.

## 5. Docs, specs, and checks

- [x] 5.1 Update the operator docs that describe printing from the external spool with a Box (`README.md` / `docs/`, following `DEVELOPMENT.md` "Writing docs"), and add the operator-facing change to `CHANGELOG.md` under the next unreleased version. Verify by reading them against the specs.
- [x] 5.2 Update `openspec/observations/qidi-box/state-and-commands.md` with what issue #553's logs showed, under the README's qualifiers. That covers OrcaSlicer's plain upload sending no mapping and the Box feed-assist running into a disconnected hub after Klipper restarts.
- [x] 5.3 Run `python3 scripts/check_changed.py` with `.venv-thr` and fix what it reports.

## Workflow follow-up

- Sync the delta specs and archive the change once the PR is ready (one branch, one PR).
