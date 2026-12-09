## 1. Command

- [x] 1.1 `extrude_gcode` in `rust/crates/vo-screen/src/data/control.rs`, VO UI's `extrudeGcode` with and without `_CLIENT_LINEAR_MOVE`; verify with a test copying `ui/src/components/control/gcode.test.ts`'s `extrudeGcode` cases.

## 2. Move

- [x] 2.1 `ControlView` keeps the extrude length (10) and speed (5), and `Act` gets the length choice, Retract, Extrude, and the speed keypad. `act` sends `extrude_gcode` only when no print runs, `extruder.can_extrude` is true, and the speed is above 0. Verify with `control.rs` tests that Extrude and Retract send VO UI's command, send nothing while printing, cold, or at speed 0, and send while paused.
- [x] 2.2 `KeypadLook` can leave out Off, and the speed keypad takes 1 to 999 and sets the speed; verify with a test of its keys and Set, and that the heater keypads still show Off (fixtures `control-heat-keypad` and `tune-keypad` unchanged).
- [x] 2.3 Draw Move's four columns from mockups `control-move-extrude` and `control-move-extrude-cold`, and No homing in the Home row beside Motors off from `control-move-extrude-unhomed`. Add fixtures `control-move-extrude-cold` and `control-move-speed-keypad`, and update `control-move` and the `control-move-unhomed*` fixtures. Verify by rendering each fixture against its mockup and with `cargo test -p vo-screen` (`tests/redraw.rs`).
- [x] 2.4 Update the `control.rs` module comment and `docs/vo-screen.md` for the Extruder column and where No homing moved; verify by reading both against the mockups.
- [x] 2.5 Rebuild the committed `vo-services` with `python3 scripts/build_vo_services.py --install`; verify with the `rust` check.

## 3. Records

- [x] 3.1 Add extruding and retracting from Move to the unreleased VO screen entry in `CHANGELOG.md`, and keep only the approved mockups in `ui/dev/vo-screen/extrude.tsx`; verify with `python3 scripts/check_changed.py`.
