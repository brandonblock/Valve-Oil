# Tasks

## 1. Step-timing hook in Valve Oil's Klipper

- [x] 1.1 Add the position filter to `klipper/klippy/chelper/itersolve.c`/`.h` and the filter's transfer in `syncemitter_set_stepper_kinematics`. Add `phase_shift.c` with upstream `phase_sk.c`'s math and GPL notice, and the cffi declarations. Verify with C unit tests (shift values against upstream's formula, fade-in/out, mute, direction tables) run by the Klipper tree's tests.
- [x] 1.2 Add `MCU_stepper.set_position_filter` and `set_max_error` in `klipper/klippy/stepper.py`, and rebuild `c_helper.so` with `scripts/build_klipper_chelper.py`. Verify with batch-mode step streams that no filter is byte-identical to the tree before the change, and zero tables at 2 µs match no filter at 2 µs. Also verify that a constant H4 table shifts steps as upstream's wrapper does on the same G-code, and that homing and probing moves are unshifted with the filter muted.

## 2. Analysis in Rust

- [x] 2.1 Add `scripts/phase_correction_reference.py` (upstream f1fda56 under `uv run --with numpy`, simulated plant, synthetic captures) and commit its output in `rust/vo-services/src/phase_correction/testdata/`. Verify that the script reproduces the committed files.
- [x] 2.2 Port the capture reader, detrend, harmonic and axes lock-in, noise and axes verdict. Verify against the reference within 1e-9 relative.
- [x] 2.3 Port the calibration session (base run, probes, least squares, SNR gates, retries, refine), the table model with profile limits, and the profile writer. Verify that the run sequence on the simulated plant matches the reference, that tables agree within 1e-6 rad, and that a plant with a half-microstep angle offset still converges.
- [x] 2.4 Port verification (randomised pairs, spectra, binning) and the metrics with confidence intervals. Verify the report's statistics against the reference within 1e-9.
- [x] 2.5 Add `vo-services phase-correction start|next` with priority, exit codes and atomic writes, and document `setup.json`, actions, capture, profile and report fields in `rust/vo-services/src/phase_correction/README.md`. Verify with an interface test driving a whole session over synthetic captures, plus an incomplete capture and a bad setup.
- [x] 2.6 Run `cargo fmt`, `cargo clippy --all-targets -- -D warnings` and `cargo test`. Rebuild with `scripts/build_vo_services.py --install`, and update crate notices with `scripts/rust_licenses.py`.

## 3. Klipper module and install

- [x] 3.1 Move Shake&Tune's streaming recorder into a shared helper module and point `vo_shaketune.py` at it. Verify that Shake&Tune's existing module tests still pass unchanged.
- [x] 3.2 Add `installer/klipper/extras/phase_correction.py` (`vo_phase_correction`):
  - availability checks
  - MSCNT angle reads and step-loss check
  - fingerprints, the profile and its on/off variable
  - applying tables and mute through the hook
  - the session executor with move checks against the area
  - restore in `finally`, status, and the commands

  Verify with fake-printer tests:
  - refusals before motion (QIDI's Klipper, no TMC, print running, not homed)
  - a move outside the area failing the session
  - restore after a mid-run failure, and `_STOP`
  - a half-microstep MSCNT being corrected, not refused
  - a setup change turning a motor off and back on
  - mute during homing
- [x] 3.3 Add `installer/klipper/macros/phase_correction.cfg`, the Plus 5's calibration centre and area in `installer/klipper/printers/plus5/`, and the `installer/package.yaml` entries. Verify with the installer's manifest and lifecycle tests, and that the Plus 5 area stays below Y320 against `installer/tests/printer_geometry.py`.
- [x] 3.4 Record the Plus 5's MSCNT ≡ 4 (mod 8) rest and Klipper's per-home phase flips in `openspec/observations/qidi-platform.md` with the right qualifiers. Verify with the observations checks in `scripts/check_changed.py`.

## 4. Valve Oil UI

- [x] 4.1 Turn the 2026-12-08 Plus 5 upstream reports (`/tmp/pc-results`, converted to this port's report format) and Rust-generated reports from the simulated plant into UI fixtures in `ui/src/components/tune/fixtures/phase_correction/`. Verify that the fixtures parse with the report types.
- [x] 4.2 Add the Phase correction card with these parts:
  - motor states and reasons, on/off, Calibrate and Verify with confirmation, Stop and Restore
  - the unavailable state
  - the report list (open, download, delete)
  - the live progress grid from `progress.json`

  Include translations in all three locales. Verify with unit tests on status and progress parsing, and against the fake Moonraker through a full calibrate → progress → report flow.
- [x] 4.3 Load the `dataviz` skill. Build the hero row (motor ring with its morph, headline count-up, toolhead trace) and the calibration detail charts (before/after heatmaps with the wipe, per-harmonic curves, stored correction). Verify with unit tests on the ring, trace and heatmap data derived from the fixtures, and with screenshots in light and dark themes and with reduced motion, checked by eye.
- [x] 4.4 Build the verification detail charts: off/on curves with the shaded gap, change bars with intervals, the 3D vibration landscape with the off/on switch and the dB heatmap, and the spectrum with its speed slider. Verify with unit tests on the binning, interval fading and landscape grid. Also take screenshots at desktop and phone widths in both themes, and check them by eye.
- [x] 4.5 Build the explanation view (commanded vs estimated position, the correction's harmonics and sum, the slowed animated cycle with speed and direction controls, shift in µm and µs). Verify that its shift matches the C filter's values for the same profile, speed and angle, within 1e-9, using a shared test vector. Also take screenshots in both themes.

## 5. Docs

- [x] 5.1 Document phase correction in `docs/tools.md`:
  - what it does and which printers
  - calibrating and verifying
  - what the states mean
  - what differs from upstream

  Add klipper-phase-correction's and Prusa Buddy's copyright to `THIRD_PARTY_NOTICES.md` and a `CHANGELOG.md` line. Verify with the docs checks in `scripts/check_changed.py`.

## 6. Integration

- [x] 6.1 Run `.venv-thr/bin/python scripts/check_changed.py`. It must pass.
- [x] 6.2 With the user starting motion on the Plus 5:
  - install the branch, calibrate and verify
  - compare with the 2026-12-08 upstream run (−89 % X, −84 % Y)
  - print a VFA tower whose speed bands each print off, then on, switched from the print's G-code; compare the walls, and compare klippy CPU, `vo_klipper_health` and MCU link stats between the off and on halves

  Record the results in the PR description.

## 7. CoreXY homing

- [x] 7.1 In `klipper/klippy/kinematics/corexy.py`, run QIDI's Z homing retry and the other axes' homing inside the loop over the axes, so `G28 X Y` homes both. The phase-shift and phase-correction batch tests home with one `G28 X Y` and expect both homing moves. Note it in `klipper/README.md` and `CHANGELOG.md`.

## Workflow follow-up

- Sync the spec delta into `openspec/specs/` and archive the change after review.
