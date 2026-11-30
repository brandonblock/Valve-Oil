## 0. Expose the existing rotation switch in the heater dialog

Deliver this UI-only convenience before slot selection, so users can change existing rotation behavior without opening Box settings.

- [ ] 0.1 Add the existing rotation enable/disable control directly to `HeaterDialog`, accessible before starting Heat and while Heat is running. Reuse `box.spoolRoll.enabled`, `boxCommands.setting`, and the existing `vo_box_spool_roll` preference; do not add a separate setting or motor path.
- [ ] 0.2 Keep the heater dialog and Box settings synchronized through printer-reported state, including reconnects and command errors. Preserve the current printer-wide scope across Boxes; do not imply a per-Box preference. Hide the control when the module is unavailable and disable writes when Klipper is not ready.
- [ ] 0.3 Make clear that this switch controls rotation during Heat, not QIDI timed Dry. Do not present it as a way to stop timed Dry's own rotation. Changing the preference must not start heating or drying, change temperature/duration, or reset an active run.
- [ ] 0.4 Add UI coverage for both entry points, idle/running Heat, timed Dry semantics, unavailable modules, reconnect/error handling, and multiple Boxes. Reuse existing localized strings where accurate; limit necessary additions to en/es/ru. Run applicable UI checks, identifier and OpenSpec checks.

Acceptance boundary: users can toggle the existing rotation preference from the heater dialog without visiting another window. Existing scheduling, motor safety, timed Dry, and print/dry guards remain unchanged. Slot selection is not part of this stage.

## 1. Select rotation slots independently of the drying redesign

This is the next independently deliverable stage after the existing-switch UI convenience. It extends existing manual Box heating and safe spool rotation; it does not require the new drying job, temperature policy, or feed-cooling controller.

- [ ] 1.1 Trace the existing spool scheduler, motor handoff, slot eligibility, settings writers, and status consumers; retain all existing sensor and busy-state protections.
- [ ] 1.2 Add printer-owned rotation-slot selection per Box to the existing scheduler, with no second motor loop. Deselecting or inserting filament withdraws pending turns before the motor is handed to feeding.
- [ ] 1.3 Add Valve Oil UI selection and selected-but-ineligible reasons, persistence, en/es/ru strings, and fake Moonraker fixtures. Preserve the existing enabled/disabled preference through one policy; legacy toggles must not reset the selected slots.
- [ ] 1.4 Verify independently: with Heat on, printing from slot 1 and selecting slot 4 turns only eligible slot 4, even when slots 2 and 3 are also unthreaded. Cover no slots selected, multiple Boxes, reconnects, deselection, insertion, and competing motor operations.
- [ ] 1.5 Run applicable scheduler/settings/UI tests, typecheck/build, identifier and OpenSpec checks; update rotation documentation and verify motor behavior on separately authorized hardware before declaring this stage ready.

Acceptance boundary: selected-slot rotation works with existing Heat before the later drying stages. QIDI timed Dry, its timer, temperature behavior, and the existing print/dry guard remain unchanged. Rich Fluidd selection controls are a separately coordinated fork change, not a prerequisite for the Valve Oil UI/backend stage.

## 2. Verify drying ownership and existing profile integration

- [ ] 2.1 Inventory drying start/stop aliases, callbacks, status, saved state, and all heater writers on each claimed USB Box firmware; include stock screen, Fluidd, console, and Valve Oil UI callers.
- [ ] 2.2 Trace the shared feed admission boundary for print start, manual load, tool change, runout replacement, resume, and automatic insertion; prove cancellable cooling and motor handoff.
- [ ] 2.3 Trace the existing filament catalog `box_max_temp` through slot state and `boxHeaterMax`/`boxHeatLimiters`. Reuse that minimum rule and heater cap for all declared spools, including unthreaded ones. Preserve zero as heating-disabled; add no second catalog, threshold calculation, or margin.

## 3. Replace drying ownership

- [ ] 3.1 Implement a printer-owned per-Box job with atomic start, idempotent stop, requested/effective targets, wall-clock countdown, and a durable active-job recovery record written before outputs start.
- [ ] 3.2 Route supported legacy commands and status through the owner; retire the vendor timed roller and superseded UI timer record for managed jobs.
- [ ] 3.3 Replace blanket print/dry refusal with the existing QIDI profile-limit rule shared by drying and Heat. Reject above-ceiling targets through UI and direct commands; retain measured-temperature admission as a protective backstop and preserve unsupported-path and installer/firmware protections.
- [ ] 3.4 Reuse the existing heater/circulation owners and the selection policy and spool scheduler delivered in stage 1. Preserve saved slot selection rather than migrating or implementing it again.
- [ ] 3.5 Cover print end/cancel/pause/resume, manual heater writes, material changes, disconnects, and restart. Print lifecycle and active-slot changes must not change the ceiling for unchanged contents or restore a hotter target.

## 4. Drying controls and lifecycle

- [ ] 4.1 Update Valve Oil UI for job controls, unthreaded material declarations, actual limits, and interruption reasons; reuse stage 1 rotation controls and update en/es/ru strings and fake Moonraker.
- [ ] 4.2 Verify legacy Fluidd and QIDI screen operation/status; coordinate richer Fluidd controls in the separate fork and pin only a verified release.
- [ ] 4.3 Wire drying install/update/uninstall; remove obsolete active guards/timer records only where the replacement owns the behavior.
- [ ] 4.4 Update operator docs and the release version/changelog when implementation is ready.

## 5. Integrated drying acceptance

- [ ] 5.1 Add automated transition and concurrency tests for dry-to-print, print-to-dry, tool changes, runout, resume, cancellation, the same ceiling before/during/after printing, rejection of above-ceiling requests, protective hot-chamber feed waiting after overshoot or inventory changes, invalid sensors/materials, and selected-slot eligibility changes.
- [ ] 5.2 Test multiple Boxes, cross-client starts/stops, restart/disconnect/fault recovery, legacy firmware routing, and installation locks; add G-code contract coverage for changed feed paths.
- [ ] 5.3 Run identifier and OpenSpec checks, installer core/G-code tests, UI typecheck/tests/build, and bundle smoke for the final implementation.
- [ ] 5.4 On separately authorized hardware, verify existing profile limits are applied unchanged, normal dry-to-print without target reduction or a cooling phase, protective cooling before feed when actual temperature exceeds the limit, uninterrupted printing, selected-slot rotation, and safe interruption on each claimed printer/firmware. Record measured evidence before leaving draft.
