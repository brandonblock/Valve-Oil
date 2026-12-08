# Tasks

## 1. Analysis corrections (Rust)

- [x] 1.1 Belts corrections from the design's table (imbalance, swept range only, peak detection independent of `max_freq`, edge peaks, own-belt differences, the 10 Hz pairing limit, sorted pairs, a dead sensor reading 0 %), with `warnings` and `imbalance` in the result. Patch `scripts/shaketune_reference.py` for the function-level corrections and regenerate `testdata/`. Add synthetic cases for the imbalance and edge peaks. Verify with `cargo test` and `scripts/shaketune_reference.py --check`.
- [x] 1.2 Input shaper corrections (search and analysis to the tested `max_freq` with the top-of-range warning, unfittable shapers listed with a warning, the damping width stopping at a valley and read from the longer window for slow sweeps, a spectrogram with zeros). Verify with reference cases and new cases: a resonance at 170 Hz, ζ 0.35, two close peaks, and an all-zero recording.
- [x] 1.3 Axes map corrections ("unable to determine", "no motion seen", a weak Z on a bed-in-Z printer, Z from gravity, rest readings before and after, the mirrored warning, confidence over measured axes, one noise limit). Verify with synthetic cases for each, including a QIDI-like `y,z,-x` mount.
- [x] 1.4 Vibrations corrections (`MAX_SPEED` included, cruise-window analysis with the shortened speeds listed, motor weighting at each motor's angle, the in-range motor peak, less motor-profile smoothing, range ends and one-step ranges, speeds to avoid over a fixed width, the 0° wrap, energy clamped at 0, symmetry 0 %, no good range reported). Verify with reference and synthetic cases, and that a capture without cruise windows (an older `.vost`) still analyzes as before.
- [x] 1.5 Document every new result field and correction in `rust/vo-services/src/shaketune/README.md`. Run `cargo fmt`, `cargo clippy --all-targets -- -D warnings` and `cargo test`, and they must be clean.

## 2. Klipper module: stream, phase, hold, capture changes

- [x] 2.1 Add the `vo_shaketune/live` lease endpoint, the chip client that sends `VOA1` datagrams non-blocking to `comms/vo_accel.sock`, and the refusal and stop on `printing` or `paused`. Verify with tests on fake printers for both Klippers (bulk client and polled internal client):
  - the datagram bytes
  - lease expiry unregisters the client
  - a missing or full socket drops batches without raising or growing memory
  - a print starting stops the stream
  - a running test's own capture is unaffected by the stream ending
- [x] 2.2 Tag the stream with the running measurement and the sweep frequency, and add `phase`, `step` and `steps` to the status. Verify that a fake input shaper run's datagrams carry the sequence's frequency at each batch's last sample, and that vibrations and axes map runs step the status.
- [x] 2.3 Add `VO_SHAKETUNE_HOLD` and the `vo_shaketune/hold` endpoint: the one-period pulse queue at most 0.5 s ahead, changes at period boundaries, a return to the test point on an axis change, `DURATION` at most 120, the `LEASE=1` expiry, refusals before motion, and `Limits` restored in `finally`. Verify with fake-toolhead tests of the queued moves (continuity across a frequency change, the bounded lookahead, a stop within one period plus 0.5 s, the restore after an error), and add the command to `docs/tools.md`.
- [x] 2.4 Record each vibrations pass's cruise window and lengthen strokes from 100 mm/s within the bed. Record each axes map move's rest windows before and after. Write both to the capture's params or measurements as the design describes. Verify with capture-byte tests, and that the analysis from group 1 reads them.

## 3. vo-status live service

- [x] 3.1 Move the WebSocket code from `remote_screen/websocket.rs` to `vo-http`, and keep the remote screen's interface tests green.
- [x] 3.2 Add `status/accel.rs`:
  - `GET /live` with the `Origin` check
  - the datagram socket bound only while viewers are connected
  - lease renewal, the print check, and the 10-minute idle pause with `resume`
  - spectrum, trace and peak frames
  - hold renewal, and an immediate stop when the starting viewer closes

  Verify with interface tests against `FakeKlipper` feeding datagrams:
  - frames decode to the expected PSD for a synthetic sine within 1 bin and 5 % power
  - no socket and no lease without a viewer
  - lease calls stop within 5 s of the last close
  - a print state ends the stream
  - the 10-minute pause, using the test time scale
  - a bad `Origin` is refused
- [x] 3.3 Add the tap-test state machine. Verify with synthetic knocks (damped sines at ζ 0.05–0.15, 30–120 Hz, on noise): peaks within 1 Hz and ζ within 10 %, and a 15 s timeout with no knock.
- [x] 3.4 Measure vo-status's CPU with one and with three viewers on a host build fed 1600 Hz datagrams, and note it in `rust/README.md`'s service notes. One viewer must stay under 3 % of one core on the printers' target estimate.
- [x] 3.5 Rebuild the printers' program with `scripts/build_vo_services.py --install` and update the crate notices with `scripts/rust_licenses.py` if dependencies changed.

## 4. nginx route

- [x] 4.1 Give `/vo-status/` in `installer/runtime/remote_screen.py` the upgrade headers and a 60 s read timeout. Verify with `installer/tests/host/test_system_optimization_flow.py` updated for the new block, replacing earlier forms whole and keeping CRLF sites intact.

## 5. Valve Oil UI

- [x] 5.1 Rework `screens/Tune.tsx` into Bed, Probe and Motion with the homing status in the header and the old links mapped. Move the bed, soak and leveling cards to Bed, and probe, load cell, endstops and helpers to Probe. Remove Klipper's input shaper card and its log parsing. Verify with unit tests of tab selection and the old links, the homing-header scenarios from the spec, and screenshots of each tab at 1600 px, 1024 px and 390 px against the fake Moonraker.
- [x] 5.2 Add `components/tune/motion/live-protocol.ts` and `useLiveAccel()`, which decode frames, reconnect, and pause while hidden. Verify with tests that decode frames written by the Rust tests' fixtures, and that the socket closes when Motion is left or the page is hidden.
- [x] 5.3 Port the mockup's spectrum, waterfall, traces, meters and readout to TypeScript canvas renderers in `components/tune/motion/`. Verify with unit tests of the scales and peak labels, and a screenshot comparison against mockup C in dark and light themes.
- [x] 5.4 Build `MotionPanel`, `ToolRail` and `Inspector` per mockup C:
  - live tools: levels, Shake with its confirmation and slider, Tap test, peaks, and the paused and printing states
  - each tool's options, Run with confirmation, saved values and past results
  - the running test's live response overlay and step progress
  - results under the panel with warnings and belt imbalance
  - the stacked layout below `lg`

  Verify against the fake Moonraker: run each tool, a hold with slider changes, a tap, and a print starting mid-stream. Check screenshots at the three widths.
- [x] 5.5 Add `dev/fake/accel.mjs`, which serves `/vo-status/live` from the mockup's model, with tap, hold, sweeps tagged with frequency, and `vo_shaketune` status stepping. Document it in `ui/README.md`'s fake table and `dev/fake/README.md`. Verify that `npm run dev:fake` shows each scenario.
- [x] 5.6 Add en, es and ru strings as bare labels. Verify with `node scripts/check-i18n.mjs`, and check that Russian labels fit the inspector at 1024 px.

## 6. Docs, credits, version

- [x] 6.1 Update `docs/tools.md`:
  - Shake&Tune now runs from Tune → Motion
  - the live view and its limits
  - tap test and Shake
  - the corrections, replacing the old "different from installing Shake&Tune" list with the full one
  - the input shaper card's removal, with `SHAPER_CALIBRATE` still in the console

  Update `docs/valve-oil-ui.md` for Tune's tabs. Verify the docs against `DEVELOPMENT.md` "Writing docs".
- [x] 6.2 Add WobbleScope's credit and license to `THIRD_PARTY_NOTICES.md`, after checking its copyright line in its repository.
- [x] 6.3 Bump the version with `python3 scripts/bump_installer_version.py <version>`, and add a `CHANGELOG.md` section listing what operators see.

## 7. Integration

- [x] 7.1 Run `.venv-thr/bin/python scripts/check_changed.py`. It must pass.
- [x] 7.2 Install the branch on one printer of each model with `scripts/build_copy_dry_run.sh --host <ip> --install`, coordinating with other sessions. With no motion:
  - open Motion and see the live view
  - check that it refuses during a print
  - check that it stops within 10 s of closing the page
  - check that it pauses at 10 minutes
  - record the THR's `mcu_awake` and retransmits over those 10 minutes against idle
- [x] 7.3 The user runs the motion tests, and the results are recorded in the PR: a hold with slider changes and Stop, a tap test, and an input shaper and belt run drawing live, with results matching the analysis. Run on the Max 4 only, by the user's choice.

## Workflow follow-up

- Sync the spec deltas into `openspec/specs/` and archive the change before opening the PR, as the user asked.
- Open one PR to `dev` for the whole change.
