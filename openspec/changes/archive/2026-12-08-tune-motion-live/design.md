# Design

## Context

- **The Shake&Tune port** (`openspec/specs/shaketune/`) is in three parts:
  - The Klipper module `vo_shaketune` (`installer/klipper/extras/shaketune.py`) moves the toolhead and writes samples to a `.vost` file. It takes them from the chip's `batch_bulk.add_client`, or polls `start_internal_client` every 100 ms on a Klipper whose chip lacks the bulk helper.
  - `vo-services shaketune analyze` writes a result JSON.
  - Valve Oil UI draws the result.

  The module runs the same on QIDI's Klipper and Valve Oil's v0.14.
- **The accelerometer** is a `lis2dw` on the THR toolhead board at 1600 Hz, on a 500000-baud UART that also carries the toolhead's heater, fans and probe. While the chip measures, the THR is far busier. Issue 274's log showed `mcu_awake` at 0.735 against 0.001 idle. Issues #412 and #544 found the THR link losing packets during probing and long prints.
- **vo-status** (`rust/vo-services/src/status/`) runs on CPU 0 at nice 10 and listens on 127.0.0.1:7133. nginx proxies it at `/vo-status/`, after Moonraker authorizes the request (`installer/runtime/remote_screen.py`). Its `klipper_api` already talks to Klipper's API socket (`vo_moonraker::KLIPPER_SOCKET`).
- **The interactive mockup** the user chose is `/tmp/vo-tune-mockups/c.html`, mockup C. Its renderers (`scope.js`) are the starting point for the UI's live renderers.
- **WobbleScope** v0.4.5 (`docs/differences-from-shaketune.md`) lists its corrections against the same Shake&Tune commit, 354ee4b, that the port follows.

## Goals / Non-Goals

**Goals:**
- A live view that costs Klipper and Moonraker nearly nothing and can't run during a print or unattended.
- One stream that serves the idle live view, the tap test, holding a frequency, and running tests.
- Tests draw as they run with no change to how they record or analyze.

**Non-Goals:**
- A live view on the VO screen (touchscreen).
- More than one accelerometer, a bed-mounted chip, importing CSV recordings, and WobbleScope's angular resolution option and "Rethonance" profile.
- WobbleScope's lighter spectrum smoothing. It's a style choice that changes how many weak peaks are marked, not a correction.
- Changing `SHAPER_CALIBRATE`, which stays in the console.

## Decisions

### Data path: Klipper module → datagram socket → vo-status → WebSocket → UI

```
vo_shaketune (Klipper)  ── batch datagrams ──>  vo-status  ── binary frames ──>  Valve Oil UI (Motion)
   <── vo_shaketune/live lease, vo_shaketune/hold ── (Klipper API socket)   <── JSON commands ──
```

- **Klipper side.** `vo_shaketune` registers a Klipper API endpoint, `vo_shaketune/live`. A call with `{"lease": 5}` starts or renews a stream for 5 s. The module refuses with an error while `print_stats` is `printing` or `paused`, and when the printer lacks an accelerometer. It adds its own client to the chip, the same way a capture does, and sends each batch as one datagram to `~/printer_data/comms/vo_accel.sock` from a non-blocking `SOCK_DGRAM` socket. A full socket, a missing listener, or any send error drops the batch. When the lease runs out, or a print starts, the client unregisters on the next batch. A test that is recording keeps its own client, so a lapsed stream never stops a test.
- **Datagram layout** (little-endian, one batch):
  - magic `VOA1`
  - `u32` sequence
  - `f64` excitation frequency (NaN when none)
  - `u32` read errors and `u32` overflows (Klipper's running counts, 0 when not reported)
  - `u16` phase name length, then the name in UTF-8 (the running measurement, such as `X`, `A` or `vib_an45_00sp12_50`, empty when idle)
  - `u32` sample count, then per sample an `f64` print time and `f32` x, y and z in mm/s²

  A 0.1 s batch is about 3 KB.
- **The test's frequency** comes from the sequence the module already builds, as `(t, accel, freq)` from its start print time. The datagram carries the frequency at the batch's last sample. `vo_shaketune`'s status gains `phase`, `step` and `steps` for the stepped tools, and Motion reads those through Moonraker as it reads the rest of the status.
- **vo-status** (new `status/accel.rs`) binds the datagram socket while at least one viewer is connected. It renews the lease every 2 s and closes the socket when the last viewer leaves, so the lease lapses within 5 s.
  - It answers `GET /live` as a WebSocket (the existing `remote_screen/websocket.rs` code moved to `vo-http`). It refuses an `Origin` that doesn't match `Host`.
  - It sends a ping every 20 s, and nginx's `/vo-status/` route gains the upgrade headers and a 60 s read timeout.
  - Valve Oil UI passes a Moonraker one-shot token in the query when Moonraker needs a login, as the Printer screen card does.
- **Frames to the UI.** Binary frames, with type and layout fixed in `status/accel.rs` and `ui/src/components/tune/motion/live-protocol.ts`, are tested against each other:
  - **Spectrum, 10 a second.** Per axis, a Welch PSD of the last 1.28 s (2048 samples, Kaiser β 6, Klipper's `_psd` scaling) from 0 to 400 Hz in 0.78 Hz bins, each as `u16` of 1000 × log10 power. The frame also carries the frequency, the phase, the errors and overflows, and the measured sample rate.
  - **Traces, 10 a second.** The last 0.1 s per axis, low-pass filtered and decimated to 400 Hz, as `i16` of mm/s² ÷ 4.
  - **Peaks, twice a second.** As JSON, up to 4 local maxima in 5–200 Hz above 12 × the median, each with its axis and a half-power damping ratio.

  That is about 35 KB/s per viewer. The FFTs run on one thread with `rustfft`, already a dependency, and share the PSD code with `shaketune/dsp.rs`.
- **The UI sends** JSON text frames: `{"tap": true}`, `{"resume": true}`, `{"hold": {"axis": "x", "freq": 42.5}}`, `{"hold": null}`.

**Alternatives.**
- *Klipper's own `lis2dw/dump_lis2dw` endpoint over the API socket* JSON-encodes every batch inside Klipper. QIDI's Klipper may not have the endpoint, and it can't carry the test's frequency.
- *WobbleScope's way, Moonraker's `/klippysocket` bridge* puts every sample through Moonraker's Python, which is the process Valve Oil has been slimming.
- *Raw samples to the browser* is ten times the bandwidth, and every viewer pays for its own FFTs on a phone.

### Interfaces between the parts

These are fixed so the Klipper module, vo-status, the analysis and the UI can be built against each other.

- **Klipper endpoints** (registered through `webhooks.register_endpoint`):
  - `vo_shaketune/live` with `{"lease": 5}` starts or renews the stream and returns `{"streaming": true}`. It returns an error while `print_stats.state` is `printing` or `paused`, or with no accelerometer. `{"lease": 0}` ends the stream.
  - `vo_shaketune/hold` with `{"axis": "x"|"y", "freq": <Hz>}` sets the target and renews the hold's lease, `{"renew": true}` only renews it, and `{"stop": true}` ends it at the next period boundary. Each returns `{"running": <bool>}` and does nothing while no hold runs.
- **`vo_shaketune` status** gains `phase` (the running measurement or `""`), `step` and `steps` (0 when not stepped), `hold` (`{"axis", "freq", "remaining"}` or null) and `live` (whether a stream is leased).
- **Capture records** (`.vost`). Beside the sample records, the module writes for vibrations `{"m": "<measurement>", "cruise": [t0, t1]}`, the constant-speed window of each pass in print time (one record per pass, several per measurement), and for the axes map `{"m": "<measurement>", "rest": [[t0, t1], [t2, t3]]}`, the rest windows before and after the move. The capture's version stays 1. A capture without them analyzes as before.
- **WebSocket frames** from vo-status, little-endian:
  - **Spectrum** (binary, type 1). Header of 32 bytes: `u8` type, `u8` flags (bit 0: frequency set), `u16` bin count `n`, `f32` bin width in Hz, `f32` measured sample rate, `f32` excitation frequency (NaN when none), `u32` read errors, `u32` overflows, `u32` dropped datagrams (sequence gaps), `u32` frame sequence. Then `n` `u16` each for x, y, z and their sum, each `round(1000 × (log10(power) + 10))` clamped to 0–65535 (0 for no power), power in (mm/s²)²/Hz. Then `u8` phase length and the phase in UTF-8.
  - **Traces** (binary, type 2). Header of 16 bytes: `u8` type, `u8` axes (3), `u16` count `k`, `f32` rate (400), `f64` print time of the last sample. Then `k` `i16` each for x, y and z, in mm/s² ÷ 4.
  - **Text frames** (JSON, by `type`):
    - `{"type": "state", "state": "streaming"|"printing"|"idle"|"unavailable", "reason": "<text or null>"}`. `printing` covers a paused print, `idle` is the 10-minute pause, and `unavailable` covers no accelerometer or Klipper not ready.
    - `{"type": "peaks", "peaks": [{"axis": "x"|"y"|"z", "freq", "zeta", "power"}]}`.
    - `{"type": "tap", "state": "armed"|"recording"|"done"|"none", "peaks": [...]}`, with peaks only when `done`.
  - **From the UI**: `{"tap": true}`, `{"resume": true}`, `{"hold": {"axis", "freq"}}` and `{"hold": null}`. The viewer that sends `{"hold": {...}}` owns the hold. vo-status passes the target to `vo_shaketune/hold`, renews it every second while that viewer is connected, and sends `{"stop": true}` when it sends `{"hold": null}` or closes. Motion sends `{"hold": {...}}` just before it starts `VO_SHAKETUNE_HOLD ... LEASE=1` through Moonraker.
- **UI mount point.** `ui/src/components/tune/motion/MotionPanel.tsx` exports `MotionPanel` with no props. Tune's Motion tab renders it.

### Limits live in two places

- **vo-status.**
  - It starts no stream while Moonraker or Klipper report a print printing or paused, and it ends one when a print starts.
  - It pauses an idle stream after 10 minutes, with no test or hold running, until a viewer sends `resume`.
  - It holds the lease only while a viewer is connected.
- **Klipper.**
  - The lease runs out after 5 s.
  - The module checks `print_stats` at every renewal and at each batch.

So a stalled or dead vo-status, a lost network, or a print that starts from the touchscreen all stop the stream within seconds. A test needs none of this. It records through its own client as now, and the stream only watches it.

### Tap test

vo-status runs a small state machine on the stream. It **arms**, then a knock is detected when the 50–400 Hz band's RMS over 20 ms passes 8 × the armed baseline. It then **records** from 50 ms before the onset until 1.5 s after. It computes the record's PSD per axis (2048-point windows, zero-padded) and the peaks with half-power damping, then reports them and disarms. If no knock comes in 15 s, it reports none. The ringing isn't windowed past its decay, so the half-power width reflects the damping. A synthetic damped-sine test checks it within 10% for ζ 0.05–0.15 at 30–120 Hz.

### Holding a frequency

- **New command** `VO_SHAKETUNE_HOLD AXIS=X|Y FREQUENCY=<Hz> [DURATION=<s, ≤120>] [LEASE=1]`.
  - It needs a homed printer and refuses during a print or another tool's run.
  - It moves to the test point, as `EXCITATE_AXIS_AT_FREQ` does, and uses its `Limits` restore and acceleration per Hz.
  - It then queues static-test pulses itself, one full period at a time, and keeps at most 0.5 s of moves ahead of the MCU's print time. Waiting on `reactor.pause` keeps Klipper responsive.
  - At each period boundary it reads the frequency and axis that `vo_shaketune/hold` last set. A new axis takes effect after a return to the test point.
  - A period always ends at zero velocity, so changes never jerk.
- **Stopping.** The hold ends at the next boundary on `vo_shaketune/hold` with `null`, at `DURATION`, or, with `LEASE=1`, when vo-status hasn't renewed the hold in 3 s. vo-status renews it while the viewer that started it is connected, and sends `null` at once when that viewer closes.
- **Starting from Motion.** Motion starts the hold through Moonraker (`printer.gcode.script`), the same way other tools start. Frequency changes go over the WebSocket.
- **Why it queues its own pulses.** v0.14's `executor.run_test` runs a whole sequence and then decelerates and waits. Calling it once per chunk would stop the toolhead between chunks. QIDI's tester differs again. One loop in the module behaves the same on both Klippers. `EXCITATE_AXIS_AT_FREQ` is unchanged.

### Drawing a running test

Motion builds the live response itself from the spectrum frames. While a frame's frequency is set, it keeps, for the measured axis, the largest power within ±1.5 Hz of that frequency. It draws the result as a glowing line over the live spectrum on the same axes, scaled to the plot, as in mockup C. Nothing is saved. The analysis's result replaces it when the run ends.

### Analysis corrections

Corrections in `rust/vo-services/src/shaketune/`, from WobbleScope's list:

| Area | Correction |
|---|---|
| belts | strength imbalance: a ≥ 30 Hz stretch where one belt's median power is > 1.25 × the other's lowers the MHI, and the result names belt, ratio and range |
| belts | peaks and similarity only inside the swept range (graph still full range) |
| belts | peak detection independent of `max_freq` (a fixed smoothing width in Hz, and noise bumps on a flat stretch ignored) |
| belts | edge peaks: no wrap at the start, the last stretch searched, no duplicates |
| belts | each pair's difference read from its own belt; pairing limit exactly 10 Hz; pairs sorted by frequency |
| belts | a flat curve or a 0 score: similarity 0 % and "Mechanical issue detected" (replaces the port's null) |
| input shaper | the analysis and the shaper search run to the tested `max_freq`, even above 150 or 200 Hz, with a warning when the best shaper's frequency is the highest tried |
| input shaper | a shaper whose formula can't take the estimated damping (above 0.2 for 3hump_ei, 0.3 for 2hump_ei) is listed with a warning, not fitted. A damping the operator gives still fails as before |
| input shaper | damping width stops where the spectrum turns up by ≥ 10 % of the peak towards a second peak; with a known sweep slow enough, the width is read from a longer-window PSD |
| input shaper | spectrogram skips zeros; an all-zero recording is reported as flat |
| axes map | equal directions, or noise only: "unable to determine" or "no motion seen", no `axes_map` |
| axes map | a weak Z move on a bed-in-Z printer is treated as noise, and Z is taken from gravity when X and Y agree with it (shown as computed) |
| axes map | rest reading before and after each move; mirrored reading warned; confidence averaged over measured axes; one noise limit (Fine ≤ 30 %, High ≤ 60 %, else Too high) |
| vibrations | the speed list always includes `MAX_SPEED` |
| vibrations | only the constant-speed part of each pass is analyzed. The module records each pass's cruise window, and from 100 mm/s the stroke lengthens to one analysis window where the bed allows, with the shortened speeds listed in the result |
| vibrations | motor weighting read at each motor's angle; motor resonance is the strongest peak that falls on both sides inside the range (warning if the maximum is at the top); less smoothing on the motor profile |
| vibrations | ranges end at their last step and one-step ranges are dropped; speeds to avoid found over a fixed width in mm/s; a good angle range across 0° is one range; negative interpolated energy raised to 0; symmetry 0 % instead of n/a; no good range is reported, not an error |

- **Results.** Each result gains a `warnings` list of strings, and belts gain `imbalance`. Format version 1 stays, because the new fields are optional and the UI reads older results without them.
- **Reference.** `scripts/shaketune_reference.py` patches upstream for each correction it can express as a replaced function, so its files stay "what the port must compute". Corrections that rework a computation get their own synthetic cases with expected values worked out from the case and asserted in Rust, and the upstream comparison is dropped only for the outputs they change:
  - vibrations cruise windows
  - axes map gravity and rest readings
  - belts imbalance
- **License.** WobbleScope is GPL-3.0-or-later, so its logic can be ported into this GPL-3.0 project with credit in `THIRD_PARTY_NOTICES.md` and in the module's comments.

### Tune layout

- **Header.** `screens/Tune.tsx` shows Bed | Probe | Motion and the homing status with Home all (the Calibrate tab's `HomeCard`, made compact).
  - Bed: mesh, the soak test as a card with its past runs, and leveling.
  - Probe: probe accuracy and Z offset, the load cell, endstops, and the manual probe and screw helpers' dialogs.
  - Old links: `#/tune/calibrate` opens Probe, and `#/tune/soak` opens Bed.
- **Motion** (`components/tune/motion/`) follows mockup C. `MotionPanel` carries the `dark` class, so tokens and canvas colors resolve dark inside it.
  - `ToolRail` lists the tools with their last values.
  - `Scope` has the spectrum, waterfall, traces and the readout. These are canvas renderers ported from `scope.js` to TypeScript, run from one `requestAnimationFrame` and sized for the device pixel ratio.
  - `Inspector` shows the selected tool's options, Run, its saved values and past results, or the live tools (levels, Shake, Tap test, peaks).
  - Results open under the panel with the existing `ShakeTuneResults` and charts, plus warnings and the belt imbalance.
  - Below `lg`, the rail becomes a row of chips and the inspector moves under the scope.
- **Removed.** Klipper's input shaper card and its log parsing. The saved shaper values come from `configfile` and show in the Input shaper inspector. The pending-save notice stays.
- **Live client.** `useLiveAccel()` opens the WebSocket only while Motion is visible and the page is shown (`visibilitychange`). It reconnects with backoff, reports `printing`, `paused` and `unavailable` states from vo-status, and decodes frames into typed arrays without copying.
- **Strings.** New strings are in en, es and ru (`node scripts/check-i18n.mjs`), as bare labels without filler text.
- **Fake Moonraker.** The fake gains `dev/fake/accel.mjs`. It serves `/vo-status/live` with the same frames from the mockup's model, plus tap, hold and the test sweep, and drives `vo_shaketune`'s status during a fake run.

## Risks / Trade-offs

- **[THR link load while streaming idle]** → idle-only, the lease, and the 10-minute pause. On a printer, measure the THR's `mcu_awake` and retransmits with Motion open for 10 minutes. This involves no motion, so it can be done without the user.
- **[The hold's move loop on two Klippers]** → unit tests of the pulse queue and the boundary logic against a fake toolhead. The user then runs a hardware hold on each printer model (no-motion rule), starting at low acceleration per Hz, with E-stop at hand.
- **[Datagram drops under load]** → the UI shows a gap and the overflow and drop counts. Tests never depend on the stream.
- **[Live response is approximate]** → it's labelled live, and the analysis's result replaces it.
- **[The vibrations cruise-window change alters results]** → the changelog and `docs/tools.md` list it. Old results stay readable.
- **[WebSocket through nginx and Moonraker auth]** → interface tests for the upgrade, the `Origin` check and the token. The nginx block is replaced whole by its markers, as before.
- **[Phone rendering cost]** → about 10 frames a second, the waterfall drawn into an offscreen buffer once per frame, and nothing drawn while the page is hidden.

## Migration Plan

Ships in a normal release. The installer brings the new `vo_shaketune.py`, the rebuilt `vo-services` and the nginx block. Results already saved stay readable. Rolling back to an earlier release restores the old module, program, block and UI, and nothing on the printer needs converting.

## Open Questions

- The display range is 0–200 Hz by default with 400 Hz available. The frames carry 400 Hz either way.
