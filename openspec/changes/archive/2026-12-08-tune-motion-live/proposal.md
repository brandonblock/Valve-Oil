# Proposal

## Why

Valve Oil UI's Tune → Calibrate tab has grown into a mix of unrelated cards: homing, leveling, endstops, probe, load cell, Klipper's input shaper, and Shake&Tune below them all. Shake&Tune's input shaper repeats Klipper's. Every resonance test shows its result only after it ends, though the accelerometer measures the whole time. WobbleScope (mjonuschat/wobblescope, GPL-3.0-or-later), a newer port of Shake&Tune, shows the accelerometer live and corrects many cases where Shake&Tune's analysis misleads or fails. Valve Oil already has its own Shake&Tune port, so it takes WobbleScope's ideas and fixes without installing it.

## What Changes

- **Tune is reorganized into Bed, Probe and Motion tabs.** Bed holds the bed mesh, bed soak, Z tilt and bed screws. Probe holds probe accuracy, Z offset, the load-cell check and endstops. Motion holds everything the accelerometer measures. Homing status and Home all sit in Tune's header on every tab. The Calibrate tab is removed. Its old link opens Probe, and the old bed soak link opens Bed.
- **Motion is a scope panel that stays dark in both themes.**
  - The left column lists Live, Input shaper, Belts, Vibrations and Axes map, each with its last result.
  - The middle shows the live accelerometer: a spectrum with peak markers, a scrolling waterfall, X/Y/Z traces, and a large frequency readout.
  - The right column holds the selected tool's options and Run, its saved values and its past results.
  - A tool's result opens under the panel, with today's charts.
- **Live accelerometer.** While someone watches Motion on an idle printer, the accelerometer streams to Valve Oil UI. Motion shows:
  - the level of each axis
  - the strongest peaks, with damping ratios
  - **Tap test**, which finds the toolhead's resonances and their damping from a knock on the toolhead, with no motion
  - **Shake**, which holds one frequency on X or Y and follows a slider as it moves
- **Tests draw as they run.** During an input shaper or belt test, the response draws in over the live spectrum as the sweep passes each frequency, and the waterfall shows the sweep. Vibrations and axes map tests show which speed, angle or move is running.
- **The analysis takes WobbleScope's fixes to Shake&Tune.**
  - Belts: a strength imbalance between the belts lowers the health score. Peaks and scores count only the swept range. Peak finding no longer depends on the maximum frequency. Edge peaks are placed correctly. Pairs are limited to 10 Hz and numbered left to right. A dead sensor reads as a failed test.
  - Input shaper: the analysis and the shaper search reach the end of the tested range, with a warning when the best shaper is at the top. A shaper whose formula can't take the damping is listed with a warning instead of failing the analysis. The damping width stops at a valley towards a second peak.
  - Axes map: it says "unable to determine" or "no motion seen" rather than failing or guessing. It handles the Z move on printers whose bed moves in Z, and warns of a mirrored reading.
  - Vibrations: only constant-speed motion is analyzed, the last speed is the maximum asked for, and a run with no good range says so.
- **BREAKING (UI only):** Klipper's own input shaper card (`SHAPER_CALIBRATE`) leaves Valve Oil UI. Motion's input shaper replaces it, and `SHAPER_CALIBRATE` still works from the console.

## Capabilities

### New Capabilities

- `live-accelerometer`: streaming the accelerometer to Valve Oil UI, the tap test, and holding one frequency, with their limits (idle printer only, a lease while watched, a time limit).

### Modified Capabilities

- `shaketune`: the UI requirement moves to the Motion tab with tests drawing as they run. The results requirement takes the analysis fixes.
- `valve-oil-calibration-controls`: Tune's tabs become Bed, Probe and Motion. The homing status requirement moves from the Calibrate card to Tune's header.

## Impact

- `installer/klipper/extras/shaketune.py`, which is installed as `vo_shaketune.py`. It gains a lease-controlled live sample stream to a local socket, the hold command and its control endpoint, the test phase in the stream, and capture changes for the vibrations and axes map fixes.
- `rust/vo-services/src/status/`. vo-status serves the live view's websocket, turns samples into spectrum and trace frames, and runs the tap test. Its DSP is shared with `rust/vo-services/src/shaketune/`, which takes the analysis fixes, and the printers' program is rebuilt.
- `installer/runtime/remote_screen.py`, whose nginx route for `/vo-status/` gains WebSocket upgrade headers.
- `ui/src/screens/Tune.tsx` and `ui/src/components/tune/`. These cover the new tabs, the Motion panel, and the live renderers, with translations. The `dev/fake` Moonraker gets a simulated accelerometer.
- `scripts/shaketune_reference.py` and its test data, `docs/tools.md`, `docs/valve-oil-ui.md`, `CHANGELOG.md`, and `THIRD_PARTY_NOTICES.md` (WobbleScope credit).
- Hardware tests move the toolhead, so the user runs them.
