# Design

## Context

Upstream is tetsu97/klipper-phase-correction, pinned at f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7 (plugin 0.14.0, 2026-12-07, GPL-3.0). It is a Klipper package of about 17,000 lines:
- `phase_sk.c` is a `stepper_kinematics` wrapper that adds the shift. It is compiled with gcc at start and slotted into the v0.14 syncemitter through `syncemitter_set_stepper_kinematics`, which only works because the struct layouts match.
- `stepper.py` takes the angle from `tmc.get_phase_offset()` plus an MSCNT read.
- `measure.py`, `calibrate.py`, `verify.py`, `models.py`, `profiles.py` and `metrics.py` do the measuring and fitting in numpy inside Klipper.
- The rest is web panel, KlipperScreen, report upload, and modes Valve Oil doesn't need.

The 2026-12-08 Plus 5 run (see proposal) set these facts:
- `printer.vo_klipper` was v0.14.0-valve-oil-26.12.06.1, and upstream's C helper built and attached against it.
- The LIS2DW ran at 1599 Hz, so harmonics up to 599 Hz are measurable.
- Step data on the USB link peaked at 14 kB/s.
- Klipper used about 54 % of one core during calibration.
- Measurements blocked the main loop for 0.4–0.6 s each, mostly in `get_past_mcu_position` called once per sample. Report writes blocked it for 1.3 s.
- Both TMC2240s rest at MSCNT ≡ 4 (mod 8) at 32 microsteps. Klipper's `tmc.py` rounds `mscnt/1024·128 + 0.5`, so its phase offset flips by one at every home, and upstream refused X once its sub-step tolerance was exceeded.

Valve Oil's Klipper source is this repository's `klipper/` tree. Its `c_helper.so` is prebuilt by `scripts/build_klipper_chelper.py`. Extras in `installer/klipper/extras/` are installed into both Klippers' trees. `vo-services` is the Rust program that already hosts Shake&Tune's analysis (`rust/vo-services/src/shaketune/`), and Shake&Tune's capture streaming and subprocess wait are the patterns reused here.

## Goals / Non-Goals

**Goals:**
- Upstream's correction model, calibration method (influence-coefficient probing with SNR gating and refine steps), table model and randomised verification, with upstream's numbers on the same data.
- No compiler, numpy or sample arrays in Klipper's process.
- A generic hook in our step generator instead of the struct-layout wrapper.

**Non-Goals:**
- Writing the driver's microstep table (`CALIBRATE_LUT`), motor groups, AWD, IDEX, joint and split calibration, trim, live mode, warm start, H8, Wobblescope and Shake&Tune comparisons, report upload, PNGs, the web panel and KlipperScreen.
- QIDI's Klipper. Its step generator predates v0.14.
- The Max 4 and Smart 5. Their drivers expose no microstep counter. The angle source is an interface (below) so a closed-loop encoder source can be added later.

## Decisions

### Three parts and who decides what

```
Klipper (vo_phase_correction.py)           vo-services phase-correction            Valve Oil UI
executes runs, streams samples ──> capture ──> plans the next run / fits / reports ──> Calibrate card
applies tables through the C hook  <── next action, profile, report JSON
```

The Rust program plans and Klipper executes. Upstream interleaves measuring and deciding: after each cruise it decides the next probe, refine step or retry. Here that logic lives in Rust as a session the Klipper module drives one step at a time:
- `vo-services phase-correction start <session-dir>` reads `setup.json`, which Klipper writes. It holds the mode (calibrate or verify), motors, electrical period, direction vectors, speeds, harmonics, accelerometer rate, calibration area, acceleration limit, fingerprints and the current profile. It writes `state.json` and prints the first action.
- `vo-services phase-correction next <session-dir> <capture>` analyses the capture of the run just made, updates `state.json`, and prints the next action:
  - `{"action": "run", "motor", "speed", "dir", "start": [x, y], "end": [x, y], "accel", "cruise": [t0, t1] relative, "tables": {...}}`
  - `{"action": "done", "profile": <path or null>, "report": <path>, "summary": [...]}`
  - `{"action": "fail", "message"}`

Each invocation is a short process at nice 19 with the idle I/O class, run with `subprocess.Popen` and waited for with reactor pauses, as Shake&Tune's analysis is. About 300 runs in a calibration cost a few seconds of process starts in total.

Klipper keeps only what needs the printer:
- checks before motion
- moves
- sample streaming
- MSCNT reads
- driver fingerprints
- applying tables to the C hook
- status
- the on/off choice

Every move an action asks for is checked against the axis limits and the calibration area before it is queued. A move outside them fails the session, whatever Rust planned.

Alternatives considered:
- **Port the measurement loop to pure Python and only the lock-in to Rust.** This splits upstream's decision logic across two languages and loses one-place parity tests.
- **Keep upstream's numpy code in Klipper.** This blocks the main loop, as measured.
- **A long-lived analysis daemon.** It needs more lifecycle handling for a few seconds saved.

### Capture file

The capture is one file per run, in the session folder, in Shake&Tune's record format (`rust/vo-services/src/shaketune/README.md`) with format `vo-phase-correction-capture`, version 1. Its first record's `params` holds the run's motor, speed, direction, the cruise's start and end print times, and the electrical angle at the cruise start. Sample records are `time, x, y, z` f64. The streaming recorder is moved out of `vo_shaketune.py` into a shared helper both modules import.

The electrical angle of each sample comes from the commanded trajectory: angle₀ + k·v·(t − t₀) over the cruise, with k = 2π/period. Upstream instead calls `get_past_mcu_position` per sample, which is what blocked Klipper. Over a constant-speed cruise of one motor, with input shaping off, the two differ by less than half a microstep, a constant phase the probing absorbs into the measured response G. The parity tests check that the fitted corrections agree.

### Analysis port

`rust/vo-services/src/phase_correction/` ports these from upstream f1fda56:
- `measure.py`'s detrend, `harmonic_lockin` with its Hann window below `WINDOW_BELOW_HZ`, `axes_lockin`, noise estimation and axes verdict
- `calibrate.py`'s point logic: base run, three probes at m·e^(±j2πk/3) with opposite sequences for neighbouring harmonics, least squares `a = d_b + G·p`, SNR gates, the retry for rejected points, the weak-H1 retry, and up to `REFINE_MAX` refine steps kept only if better
- `models.py`'s table model with low hold, taper and interval checks
- `profiles.py`'s limits (`MAX_TOTAL_MAG`, monotonic limit, speed slope) and table identity
- `verify.py`'s randomised off/on pairs, displacement spectra, binning and pairing
- `metrics.py`'s log-ratio confidence intervals and range averages
- `speeds.py`'s default speed grids

Its constants keep upstream's names and values.

Parity: `scripts/phase_correction_reference.py` runs upstream's own Python at the pinned commit under `uv run --with numpy`, as upstream's `test_group_plant.py` does. It replaces the cruise and lock-in with a simulated plant: a motor error with known harmonics per speed, a linear frame response with a resonance, and seeded noise. It also writes upstream's lock-in results for synthetic captures. Its output is committed to `rust/vo-services/src/phase_correction/testdata/`. The Rust tests check the following:
- lock-in phasors within 1e-9 relative
- the same sequence of run actions on the simulated plant
- fitted tables within 1e-6 rad
- verification statistics within 1e-9

The commanded-angle difference above is checked on the plant with a half-microstep phase offset.

### Step-timing hook in Valve Oil's Klipper

Upstream's `docs/upstream_hooks.md` proposals 1 and 2 are built into our tree instead of the wrapper:
- **The filter.** `itersolve` gains a position filter on `struct stepper_kinematics`. It is applied after `calc_position_cb`, in stepper coordinates. Its windows extend `gen_steps_pre_active`/`post_active` by the filter's velocity window. The filter is `phase_shift.c`, upstream's `phase_sk.c` math: harmonics, per-direction speed tables, fade-in and fade-out, mute, and a 4096-entry sine table.
- **Who owns it.** The filter belongs to the stepper. `syncemitter_set_stepper_kinematics` moves it from the old `stepper_kinematics` to the new one, so `SET_KINEMATIC_POSITION`, `FORCE_MOVE` and input shaping keep it.
- **Python access.** `MCU_stepper.set_position_filter(filter)` installs it. `MCU_stepper.set_max_error(seconds)` re-runs `stepcompress_fill` with the stepper's own oid and tags. The corrected motors use 2 µs, and `None` restores the configured default.
- **Muting.** `homing.py` sends `homing:homing_move_begin` before it flushes step generation, as upstream Klipper does. The module's begin handler therefore flushes step generation itself and then sets the mute. `homing:homing_move_end` comes after homing's closing flush, so the mute is cleared there, and it covers exactly the homing or probing move's steps. Params, tables and harmonics change only after a flush too. Batch tests check this on Valve Oil's homing paths, including QIDI's `homing.py` and the Plus 5's probe.
- **Filter coordinates.** The filter's position is the stepper's MCU position times its step distance, so `origin` is the reference MCU position times the step distance. That stays valid across set-position, homing, `FORCE_MOVE` and input shaping.
- **No filter, no change.** With no filter installed, itersolve runs its existing path. Batch-mode tests show the step stream byte-identical to the tree without the hook, and with zero tables byte-identical to no filter at the 2 µs tolerance.

`scripts/build_klipper_chelper.py` builds the new source into the committed `c_helper.so`.

### Electrical angle from MSCNT

At `stepper:sync_mcu_position` (after homing and set-position), at motor enable, and every 5 s while the printer is idle, enabled and still, the module reads MSCNT (`mcu_tmc.get_register`). It then sets the filter's angle₀ for the stepper's current MCU position, with the driver direction applied as `tmc.py` does. It doesn't use Klipper's rounded phase offset, so a driver resting between microsteps is corrected at its true angle.

A read that fails leaves the motor uncorrected until a read succeeds. If two reads at different positions disagree with the step count by more than half a microstep, the motor counts as having lost steps and stays uncorrected until the next home.

On the Plus 5, the read taken where an endstop stopped the motor is about half the time one microstep off the steps sent. It stays off, unchanged for at least 370 ms, until the motor next moves, then follows the steps as before the home. Reads after moves always agree with each other. So a home's read is provisional. The first read after the motor has moved replaces it when it's within one and a half microsteps, and only a larger gap counts as lost steps. A print homes and then probes without standing idle, so the start of the first homing or probing move after an X/Y home waits for the toolhead to stop and takes that read, once per home, for corrected motors that have moved since. No timed read happens while a print runs, so the angle from the last standstill read stays in use. `VO_PHASE_CORRECTION_ENABLE` and `_DISABLE` may run from a print's G-code, for a test print that compares the two. Each waits for the toolhead to stop, then reads and switches as at idle. The pause is a short stop at a layer change, and the correction is zero at standstill, so switching shifts no position.

The angle source is a small interface (`read_angle() -> (mcu_position, angle)` plus a fingerprint). A Max 4 closed-loop source can implement it later.

### Fingerprint, profile and state

The fingerprint and its comparison port upstream's `profiles.fingerprint_diff`: register fields, run current within 2 %, microsteps, interpolation, rotation distance and direction. The profile keeps upstream's version 2 layout with `harmonics`, per-motor `tables[dir][h]` as `{v, mag, pha}` lists, fingerprints and provenance. It is stored in `config/vo_phase_correction/profile.json`, with `profile.prev.json` behind it. Reports are `calibration-<stamp>.json` and `verify-<stamp>.json` beside them, and the newest 10 of each are kept.

QIDI's sensorless X/Y homing lowers the run current to 0.9 A and switches the drivers' chopper while it homes, then puts both back. From a home's first homing move until the printer is next idle, the setup check keeps its answer from before the home. Otherwise every home would switch the correction off with a setup-change message and back on at the next settle point. A setup changed during a print is found at the first idle check after it.

The on/off choice is the saved variable `vo_phase_correction`. It is on after a calibration that produced tables, and otherwise as the operator set it.

`[vo_phase_correction]` is in `vo-macros/phase_correction.cfg`, with these options:
- `steppers` (`stepper_x, stepper_y`)
- `calibration_center`, `calibration_area` and `calibration_margin` (10)
- `calibration_max_speed` (250), `calibration_accel` (4000)
- `harmonics` (`1, 2, 4`)
- `analyzer` (for tests)

Per-printer values live in `installer/klipper/printers/<printer>/`. The Plus 5's area is X 10–316, Y 10–310, which stays out of the Y320 rear window, and its centre is the resonance probe point 162, 162.

On QIDI's Klipper, or without TMC drivers with MSCNT on the configured steppers, the module loads, registers its commands, and makes each refuse with the reason. Its status reports `available: false` and the reason.

### Status and commands

`printer.vo_phase_correction` holds these fields:
- `available`, `reason`, `enabled`
- `phase` (`moving`, `analyzing` or null), `progress` (`{done, total}`), `message`
- `motors`: per stepper `{corrected, why}`, where `why` is one of `not calibrated`, `setup changed`, `no angle`, `steps lost` or `off`
- `last_report`, `last_error`

For live progress, `next` also rewrites `config/vo_phase_correction/progress.json` with the session's finished points (motor, speed, direction, harmonic, before and after µm). The card fetches it when `progress.done` changes, which keeps the status object small.

The commands are:
- `VO_PHASE_CORRECTION_CALIBRATE [STEPPER=] [SPEEDS=] [MAX_SPEED=] [ACCEL=]`
- `VO_PHASE_CORRECTION_VERIFY [STEPPER=] [SPEEDS=] [REPEATS=3]`
- `VO_PHASE_CORRECTION_ENABLE`, `_DISABLE`, `_RESTORE`, `_STOP` and `_STATUS`

`_STOP` ends a session after the current run.

Every measurement saves and restores `max_accel`, `minimum_cruise_ratio`, `square_corner_velocity` and input shaping in a `finally`, as Shake&Tune's tools do.

### Valve Oil UI

`ui/src/components/tune/PhaseCorrectionCard.tsx` sits on the Calibrate tab beside the Shake&Tune card. It shows the motors' states from the status object, an on/off switch, Calibrate and Verify buttons with a confirmation (moves, area, about 12 and 8 minutes), Stop and Restore. Reports are read from `config/vo_phase_correction/` with `server.files.get_directory` and `client.fileUrl`, as Shake&Tune's are. Translations go in all three locales.

The aim is visuals that make an operator stop and look even before they know what they show, and that still read correctly to one who does. Upstream's PNG charts set the content. Upstream's web panel "How it works" tab sets the explanation. Every chart is SVG or canvas drawn from report JSON in the bed soak and Shake&Tune charts' style (`ShakeTuneCharts.tsx`), with the colours from the theme's series tokens. Before and after always differ in line style or position as well as colour. The `dataviz` skill is applied when the charts are built.

Each report has a hero row, then the detail charts.

**Hero row (calibration and verification):**
- **Motor ring.** One electrical cycle drawn as a circle whose radius carries the motor's ripple at a chosen speed, exaggerated by a stated factor. Before is a lumpy gear-like ring. After is close to a true circle. The ring morphs from one to the other once when the report opens, and a toggle replays it. The ripple comes from the profile's tables (the correction negated, as upstream's "estimated actual" curve) and the measured residuals. It is labelled as an estimate.
- **Headline number.** The vibration removed (verification) or expected (calibration) per motor, counting up once, with its confidence interval and weakest speed beneath.
- **Toolhead trace.** A short strip of simulated toolhead path at the speed with the largest vibration, built from the measured harmonic amplitudes and phases, off then on, so the ripple visibly flattens.

**Calibration detail:**
- Before and after heatmaps (harmonic and direction × speed) with a draggable wipe between them.
- Per-harmonic vibration by speed, dashed before and solid after.
- The stored correction by speed, solid for + and dotted for − direction.

**Verification detail:**
- Off and on motor-harmonic vibration by speed on a log speed axis, with the gap shaded.
- Change per speed with 95 % confidence interval bars, for motor harmonics and all vibration above 20 Hz. A bar whose interval crosses zero is faded.
- **Vibration landscape.** A 3D surface of displacement over speed × frequency, off and on, drawn with the projection code of `MeshSurface3D.tsx` and orbitable. The motor harmonics form ridges along their speed-proportional diagonals, and those ridges sink when switched to on. A 2D heatmap of the change in dB sits beside it for exact reading.
- The off and on spectrum at a speed picked by slider (default the worst), on log axes with H1, H2 and H4 marked.

**Explanation view ("How it works"), from the profile:**
- The commanded against the estimated actual position over one electrical cycle, with the gap exaggerated and the factor stated.
- The correction applied, as each harmonic and their sum, in µm and microsteps.
- An animated cycle, slowed by a stated factor, showing step pulses landing early or late, with a motor speed slider and direction switch.
- Plain figures: the largest shift in µm and in µs of step timing.

**Live progress:** while calibrating, a speed × harmonic grid fills cell by cell with the measured before and after values as runs finish, read from the status object's progress and the session's latest point. The operator sees the result build up.

Animations run once on open or on request, never loop, and are skipped under `prefers-reduced-motion`. Every chart has a one-line caption saying what better looks like.

## Risks / Trade-offs

- [Correction raises step-generation CPU and step traffic during prints on a four-core A35 host] → The corrected motors' step data is about 10× (14 kB/s peak on USB). A test print on the Plus 5 with the correction on and off compares `vo_klipper_health`, klippy CPU and MCU link stats before the feature ships enabled by calibration.
- [Wrong angle shifts steps the wrong way] → Angle only from a fresh MSCNT read at standstill. A step-count disagreement turns the motor off, and there is no correction while the angle is unknown.
- [Homing or probing with shifted steps] → Mute on homing moves, covered by batch-mode tests on Valve Oil's homing paths.
- [Upstream moves fast (195 commits in four days)] → Pinned commit. Later upstream fixes are ported deliberately, with the reference script re-run.
- [Commanded-trajectory angle differs from upstream's step-history angle] → Parity tests on the simulated plant, and the hardware calibration compared with the 2026-12-08 upstream result on the same Plus 5.
- [Q2 differences (UART or USB link, area, rear limits)] → The Q2 gets its area and is checked when Valve Oil supports it. The module works from the configured drivers, not the printer name.
- [No hardware run before merge] → The user starts motion. Calibrate and verify on the Plus 5, and print with the correction on and off.

## Migration Plan

No existing data. Upstream's plugin can't run on QIDI's Klipper, and Valve Oil's Klipper tree is rebuilt on every update, so no hand install needs removing. Uninstall removes the module and leaves `config/vo_phase_correction/`. Switching back to QIDI's Klipper leaves the correction inactive with its reason shown.
