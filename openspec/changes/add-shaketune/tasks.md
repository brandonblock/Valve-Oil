# Tasks

## 1. Analysis in Rust

- [x] 1.1 Add `scripts/shaketune_reference.py`, which builds synthetic captures and writes upstream's results with this repository's v0.14 `shaper_calibrate.py` (run under `uv run --with numpy --with scipy`), and commit its output in `rust/vo-services/src/shaketune/testdata/`. Verify that the script reproduces the committed files.
- [x] 1.2 Port the capture reader, the result writer, the PSD (Klipper `_psd`), the spectrogram, `process_accelerometer_data`, the shaper fitting with `shaper_defs`, and `common_func` with the damping fix. Verify against the reference within the design's tolerances, and that a synthetic single mode with a known ζ reads ζ within 2%.
- [x] 1.3 Port the input shaper, static frequency and belts computations, with the belts fixes (283, 268, inclusive MHI). Verify against the reference and the fixes' own tests.
- [x] 1.4 Port the vibrations profile (with PR 279's interpolation) and the axes map computations. Verify against the reference.
- [x] 1.5 Add `vo-services shaketune analyze` with its priority, exit codes and atomic write, and document every result field in `rust/vo-services/src/shaketune/README.md`. Verify with an interface test that runs the program on a capture and an incomplete capture.
- [x] 1.6 Run `cargo fmt`, `cargo clippy --all-targets -- -D warnings` and `cargo test`. Rebuild with `scripts/build_vo_services.py --install` and update the crate notices with `scripts/rust_licenses.py`.

## 2. Klipper module and install

- [x] 2.1 Add `installer/klipper/extras/shaketune.py` (`vo_shaketune`) with the five commands, the streaming recorder, both Klippers' move paths, the restore in `finally`, the analysis wait, the status, pruning, and `VO_SHAKETUNE_APPLY`. Add `installer/klipper/macros/shaketune.cfg`. Register them in `installer/package.yaml`. Verify with tests on fake printers for both Klippers: the capture's bytes, refusals before motion, the restore after a failure mid-test, no zero acceleration, the timeout, pruning, and the command handover when upstream's object exists.
- [x] 2.2 Add the removal of a hand install. Verify with lifecycle tests that a linked upstream install, with its Moonraker entry, `[shaketune]` section and checkout, is removed with its results kept, and that a non-upstream entry is left alone.

## 3. Valve Oil UI

- [x] 3.1 Add the Shake&Tune card with tool forms, running state, the result list (open, download, delete), and the charts for each tool, with translations. Verify with unit tests on the parsing and chart data, and against the fake Moonraker with reference results.

## 4. Docs and checks

- [x] 4.1 Document Shake&Tune in `docs/` (tools, results, what differs from upstream, the removal of a hand install), add the copyright to `THIRD_PARTY_NOTICES.md`, and add a `CHANGELOG.md` line.
- [x] 4.2 Run `.venv-thr/bin/python scripts/check_changed.py`. It must pass.

## Workflow follow-up

- The user runs each tool on the printers. Motion is theirs to start.
- Sync the spec deltas and archive after merge.
