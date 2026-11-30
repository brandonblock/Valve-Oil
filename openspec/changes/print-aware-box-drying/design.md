## Scope and product contract

Implement for reviewed USB QIDI Box stacks on Max 4, Plus 5, and Smart 5. Gate support on verified command and status contracts, not only the printer name. RS-485 support, new Box firmware, and a replacement touchscreen are outside this change.

The central scenario is: a drying job is running; the operator starts printing from slot 1; an unthreaded spool in selected slot 4 keeps drying and can turn without interfering with the print. The Box remains one thermal chamber. Selecting rotation slots does not select which materials are exposed to heat.

## Delivery order

Stage 0 exposes the existing `vo_box_spool_roll` switch directly in `HeaterDialog` before and during Heat. Reuse the command and printer-reported state used by `BoxSettingsDialog`; both entry points remain synchronized, including across Boxes because the current preference is printer-wide. This is a UI-only convenience: no new setting, scheduler, heater action, or timer behavior. Preserve module availability and Klipper readiness checks, report write errors, and do not imply that the switch controls QIDI timed Dry rotation.

Next deliver rotation-slot selection as an independently usable extension of existing Heat and `box_spool_roll.py`, with its own UI, persistence, safety tests, and acceptance. This stage must not wait for a new timed drying owner or change QIDI's timed Dry, material-temperature policy, or print/dry guard. It only narrows which otherwise eligible motors the existing safe scheduler may turn. Preserve legacy enable/disable controls without allowing them to overwrite the slot selection.

Then implement the print-aware drying job and unified material/feed-safe ceiling on top of that same selection policy and scheduler. Stage 1 settings and controls carry forward unchanged; there is no second slot-selection implementation or migration. The remaining sections describe the full target, not additional prerequisites for stage 1.

## Current owners and callers

- `installer/klipper/extras/box_dry_guard.py` wraps print and drying starts and currently rejects concurrency. Keep this protection until the replacement owns the applicable vendor timer and feeding gates.
- `installer/klipper/extras/box_spool_roll.py` owns non-blocking motor turns and their handoff. Reuse its motion scheduling, sensor checks, and busy-state exclusions; do not introduce another motor scheduler or copy QIDI's `RUN_STEPPER`/`G4` sequence.
- QIDI's Box drying implementation owns the existing start/stop commands and published drying state. Inventory each reviewed firmware's commands, aliases, callbacks, heater writes, saved records, and restart behavior before intercepting it.
- `ui/src/state/box-dry.ts` stores a client-created run record in Moonraker. Its timer requires an exact match with the heater target, so material-limit target changes cannot be layered onto it. Replace this record as the active authority with printer-reported job status; remove the obsolete reconstruction path.
- `ui/src/components/box/HeaterDialog.tsx`, `BoxSettingsDialog.tsx`, and `ui/src/state/box-model.ts` own the visible controls and command generation. Trace their Fluidd and stock-screen counterparts separately.
- Existing Box circulation and heater modules remain the physical owners. The drying job supplies policy through their supported interfaces instead of creating a parallel fan or heater controller.

## One drying job per Box

The printer owns the requested temperature, duration, deadline, effective target, requested rotation selection, current eligible slots, and reason for any restriction. Start is atomic: validate and acquire the existing owners before publishing a running job. A rejected start leaves no timer or misleading running state. Stop is idempotent and terminates only that Box's job, its pending turns, and its drying-owned heat.

A supported legacy start command creates the same job; a legacy stop command stops it. Preserve the vendor status semantics needed by QIDI's screen while exposing richer status for Valve Oil clients. Verify a per-firmware field mapping, including constant versus countdown `end_time` and `end_timestamp`; an unverified screen/firmware combination remains outside managed support with its existing protections. No browser heartbeat is required to keep or finish a job. There is no period in which the stock timed roller and Valve Oil's roller both own a motor.

Manual heating remains a separate untimed operator action, not a second timed drying implementation. It uses the same material, hardware, and feed-safety limits, including direct console heater writes; the UI is not the enforcement boundary. During a drying job, a direct nonzero target change must be rejected with a route to editing/stopping the job; setting the heater off cancels the job. Internal writes from the owner must not trigger that cancellation. Inventory all direct target writers before choosing the interception point.

## Temperature and feed admission

Use the existing QIDI filament catalog as the sole source of material limits: each selected profile supplies `box_max_temp` (exposed as `boxMaxTemp` in the UI). Reuse the minimum-across-materials rule already implemented by `boxHeaterMax` and `boxHeatLimiters`, including the heater configuration cap, for both drying and manual heating. Extend its inventory coverage to declared unthreaded spools and enforce the same rule through the printer-owned command boundary. Do not introduce a second material table, Tg-derived limits, additional margins, or a separate feed-temperature policy. Reject above-limit targets at every entry point. A profile value of zero means heating is disabled, not that filament must cool to zero before feeding. An unresolved profile must be selected from the existing catalog rather than assigned an invented limit. There is no hotter drying-only mode or automatic return to a hotter target after printing.

Consider every declared material in the common chamber, including unthreaded drying spools. Slot sensor absence does not establish that the chamber contains no spool: the UI must let the operator identify those spools using the existing filament catalog and profile data, not a separate drying-material database. Before admitting heating, require a compatible declared inventory. Confirming removal updates that inventory and recomputes the limit; acknowledgement must never override an incompatible or unknown material limit. A newly inserted or changed material immediately re-evaluates the same limit. If it falls below an active target, reduce that target without resetting the drying timer and do not automatically restore the earlier hotter request if the inventory later changes again.

Feed admission applies at the common loading boundary, including print start, manual loading, tool changes, runout replacement, resume, and automatic insertion feeding. With unchanged inventory and valid temperature within the common ceiling, starting a print or changing the active slot requires neither a new target nor a routine cooling phase. Measured-temperature admission uses that same positive profile limit, not another calculated threshold, as a backstop for residual heat, overshoot, or a newly declared lower-limit material: reduce the target as needed and use the existing circulation owner; do not move the filament until a valid measured temperature is safe. Waiting remains cancellable and does not block the reactor. Missing/stale temperature or a bounded cooling timeout leaves the feed stopped with a specific reason.

Print start/end, cancel, pause, resume, and slot selection do not change the material ceiling for unchanged Box contents. Do not unload filament automatically to raise the ceiling. The trade-off is intentional: some materials may dry more slowly or not reach their recommended drying conditions at a feed-safe temperature; do not claim equivalent drying performance.

## Time and interruption policy

Proposed Valve Oil behavior, not an assertion about Bambu firmware:

- Duration is a wall-clock session duration starting after successful admission. Heating, protective cooling, and material-limited operation remain part of the same countdown; target changes do not reset it.
- Do not silently extend the job or claim equivalent drying performance at a reduced temperature. Show the effective target and limitation; completion means the scheduled session ended, not that moisture content was measured dry.
- A print ending or being cancelled does not cancel an independent drying job. A paused print retains feed restrictions; pending drying turns stay suppressed as in the existing motor safety policy.
- Browser reconnects retain the same job. Persist a minimal active-job recovery record atomically before enabling heat or turns; clear the active marker only after outputs stop on normal completion or cancellation. On startup, neutralize legacy callbacks and verify outputs are off before converting an active record to a durable interrupted result. Klipper restart, power loss, Box disconnect, and thermal faults must never silently resume heating or motor motion. A new explicit start is required.

## Rotation selection

Offer no rotation or an explicit set of slots in the selected Box. Selection expresses user intent, never permission to bypass a sensor or filament-path check. Display selected-but-ineligible slots with a concrete reason. A newly detected inlet filament cancels pending drying turns for that slot before automatic feeding takes the motor. Loading, unloading, RFID motion, tool changes, homing/probing, and pause transitions need an audited ownership handoff and concurrency tests.

Preserve existing safe movement distances and timing until measured on the target hardware; Bambu's angular rotation is not a QIDI calibration. In stage 1, migrate the existing `vo_box_spool_roll` preference once to an explicit compatible selection policy; legacy enable/disable entry points must use that same policy without resetting selection. Keep manual-heat rotation usable through the same policy and scheduler.

## Surfaces and replacement boundaries

One Box control presents duration, requested/effective temperature, remaining time, material restrictions, rotation selection, and stop. Display only information needed to operate or resolve a restriction. Idle/static/rotating/material-limited/protective-cooling/interrupted behavior should not require the user to understand vendor timers.

Update Valve Oil UI and its en/es/ru strings, fake Moonraker, and tests. Keep legacy clients safe through backend routing and accurate status. Rich Fluidd controls need a separate fork change and version pin; do not claim they are delivered by this repository-only draft. Install/update/uninstall must remove the superseded active timer/guard/record ownership without weakening installer locks or leaving callbacks alive.

## Evidence and unresolved implementation gates

- [Bambu drying workflow](https://wiki.bambulab.com/en/ams-2-pro/manual/drying-function): rotating/static drying, temperature reduction on print start, cooling before feeding, firmware and power restrictions.
- [Bambu Studio drying command](https://github.com/bambulab/BambuStudio/blob/23a33758933e712c6041e1f8f135f7d6b50004aa/src/slic3r/GUI/DeviceCore/DevDryer.cpp): timed job and a single rotation boolean; not evidence of per-slot rotation selection or exact device timer behavior.
- [QIDI drying while printing](https://wiki.qidi3d.com/en/QIDIBOX/drying-while-printing): use the preset maximum from the filament profile. The existing catalog and `boxHeaterMax`/`boxHeatLimiters` are the source and aggregation rule to reuse.
- `docs/qidi-box.md` and `openspec/observations/qidi-box/state-and-commands.md`: current guard, safe empty-slot motion, vendor drying timer failure, sensor polarity, and material-limit gaps.

Before implementation can be declared ready: identify the common pre-feed boundary including autonomous insertion; prove reliable temperature freshness and cooling bounds; verify catalog-to-slot limit propagation; reconcile stock-screen status and direct heater writers; exercise the motor handoff on each claimed firmware. These are validation gates, not reasons to remove the existing guard early.
