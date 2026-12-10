# Design

## Context

Phase correction (archived change `2026-12-08-add-phase-correction`) takes each motor's angle from a `TmcAngle` source and refuses anywhere else. The Max 4's X/Y drivers are QIDI closed-loop drivers on the shared RS-485 bus behind `cl_interface`, polled by QIDI's `closed_loop`. Its `0x31` jump check shuts Klipper down unless `coder_zero` is set before each encoder read.

The hardware work on 2026-12-08/09 on the Max 4 established:

- **Angle.** Driver `03.01.10.15` in work mode 1 drives its coils at `theta = 8 * (TIM4 mod 128)`, the step count with no stored offset. At standstill `theta = (err39 - 3.125 * enc31) mod 1024`, where `enc31` is the raw `FA addr 31 00` count (negated by the encoder-direction flag) and `err39` is the `0x39` position error. The angle rises 8 counts per step, so the direction sign is +1.
- **When the angle changes.** It changes only when the driver re-seeds TIM4 from the encoder: while its outputs are off (motor disable), at `0x57` and at driver boot.
- **H2 and H4** stayed within a few degrees across Klipper restarts, motor enables, power cycles (one of them cold) and nine driver boots.
- **H1** changes with each driver boot. Over nine warm boots it ranged 0.56–1.98× in size and −62° to +53° in phase. After a cold power cycle, Y's was 3.3× the previous boot's, and both motors' kept growing as the printer warmed (X's at 43 mm/s 4.1 → 5.0 µm in 25 minutes). The driver measures its current-sense ADC offsets once per boot, and its current loop has no integrator, so an offset error leaves a DC current that varies by boot and drifts with temperature.
- **`00 83` and `00 84`** get no reply. The `0x47` settings dump holds the run current (data bytes 2–3, mA) and microsteps (byte 4).

**Results.** H2/H4 corrected on every boot tested. A profile averaging H1 over three boots verified at −82 % X and −69 % Y on a warm boot, then −73 % and +0 % after a cold power cycle and −65 % and +1 % once warm on that boot, with Y's H1 left uncorrected and slightly worsened. With H2/H4 only, an earlier power cycle verified at −61 % / −36 %.

## Goals / Non-Goals

**Goals**
- The Max 4 corrects after any home, enable, restart or power cycle, without measuring.
- One calibration, unattended, the same as on the Plus 5.

**Non-Goals**
- Correcting H1 on the closed-loop drivers (see Decisions).
- Rebooting the drivers from Valve Oil.
- Other closed-loop firmware versions, work modes or step filters. They are refused, as is any other closed-loop family (hardware `1.3`).
- Reading MSCNT-like counters on the Smart 5.

## Decisions

### Closed-loop angle source beside `TmcAngle`

The angle source is a `ClosedLoopAngle` with the same interface (`read`, `phases`, `dir_sign`, `fingerprint`, `has`). It is chosen when `cl_interface` maps the stepper's axis and the driver passes the firmware/mode/filter check (`0x40`, `00 82`, `00 87`). The check runs once the bus works, at Klipper ready, and retries while the drivers don't answer yet.

**Read.**
- Set `coder_zero`, then read `31 00`, `39`, `31 00`, `39`.
- Accept a pair only when both encoder reads are equal and `theta` is within 1.5 counts of a multiple of 8.
- Take the value two pairs agree on, retrying up to five pairs.
- The read stays at standstill only, as `TmcAngle`'s does.

**When.** A home, a motor disable or a position-error reset makes the angle unknown at once. It is read again after the G-code command running then ends, under the G-code lock once the moves finish, for motors that would be corrected. Klipper start and `VO_PHASE_CORRECTION_ENABLE` read too. `RESET_MOTOR_POSITION_ERROR`, which `step_loss_monitor` already wraps, sends an event for this.

**No idle polling.** The periodic idle read is off for closed-loop sources. Each read is four bus frames at about 60 ms each, and the angle can only change at the events above. Closed-loop motors are never "steps lost". A failed read leaves "no angle" with the reason in the status.

*Alternative:* a sweep over one motor turn, averaging an encoder-only formula. Rejected because it's slow and its error explained the "anchor drift" seen before.

### Fingerprint

The fingerprint holds:
- From the driver: firmware (`0x40`), work mode (`00 82`), step filter (`00 87`), and run current and microsteps from `0x47`.
- From Klipper: step distance, direction and phases.

It is read at Klipper start and kept until the next start, since the drivers are only changed through Klipper's start-up and QIDI's setters.

### H2 and H4 only on the Max 4

The Max 4's `printer_profile.cfg` sets `harmonics: 2, 4`, so calibration measures, verification checks and the correction applies only those. Nothing else in the analysis changes.

**Alternatives considered:**
- **Averaging H1 over calibration rounds with driver reboots in between, at 0.8×.** Built and tested (about 34 minutes). Very good on warm boots near the average, but a cold start put Y's H1 far outside the warm spread, and H1 kept drifting as the printer warmed, so the averaged H1 stopped helping and slightly hurt Y.
- **H1 predicted from motors-on `0xEA` DC shifts per boot.** It left about 35 % of H1 and wouldn't follow the drift within a boot.
- **Per-print re-phase or driver reboot once warm.** The user ruled out per-print steps.

### Max 4 calibration area

`calibration_center: 195, 195` and `calibration_area: 60, 40, 330, 370` were used for all hardware runs. They stay in front of the rear windows (behind Y384 only X54–337, behind Y399 only X54–189) and away from the chute. The centre's X is outside the Y399 window, so a calibration's first travel moves straight forward into the area before heading for the centre.

## Risks / Trade-offs

- **[Encoder jump shutdown]** A read without `coder_zero` set can shut Klipper down → every encoder read sets it first and refuses if it can't be set.
- **[Bus contention]** Reads compete with `closed_loop`'s 10 s status polls and with `step_loss_monitor`. `cl_interface` serialises requests with a 0.5 s timeout → reads use the same `send_command` and wait for replies by function code, and a timeout fails the read rather than guessing.
- **[Read after a re-seed pauses briefly]** The read after a home or enable waits for the moves to finish, about a second, typically right after print start's home.
- **[H1 left uncorrected]** On boots with a large H1 the headline reduction is small, even though H2/H4 are corrected → the docs state the figures as a range over boots.

## Migration Plan

New behaviour on the Max 4 only. Its section in `printer_profile.cfg` gains the harmonics and area. Plus 5/Q2 profiles and behaviour are unchanged, and their tests must pass unchanged. Rollback is the previous package.
