## 1. Verify ownership and material evidence

- [ ] 1.1 Inventory drying start/stop aliases, callbacks, status, saved state, and all heater writers on each claimed USB Box firmware; include stock screen, Fluidd, console, and Valve Oil UI callers.
- [ ] 1.2 Trace the shared feed admission boundary for print start, manual load, tool change, runout replacement, resume, and automatic insertion; prove cancellable cooling and motor handoff.
- [ ] 1.3 Establish reviewed QIDI drying and feed-temperature limits, unknown-material handling, temperature freshness, and cooling timeouts. Do not copy Bambu temperatures.

## 2. Replace drying ownership

- [ ] 2.1 Implement a printer-owned per-Box job with atomic start, idempotent stop, requested/effective targets, wall-clock countdown, and a durable active-job recovery record written before outputs start.
- [ ] 2.2 Route supported legacy commands and status through the owner; retire the vendor timed roller and superseded UI timer record for managed jobs.
- [ ] 2.3 Replace blanket print/dry refusal with common material and measured-temperature gates; preserve unsupported-path and installer/firmware protections.
- [ ] 2.4 Reuse the existing heater/circulation owners and safe spool scheduler; add slot selection and dynamic eligibility without another motor loop.
- [ ] 2.5 Cover print end/cancel/pause/resume, manual heater writes, material changes, disconnects, and restart. A completed print must not blindly restore a hotter target.

## 3. User controls and lifecycle

- [ ] 3.1 Update Valve Oil UI for job controls, unthreaded material declarations, selected rotation slots, actual limits, and interruption reasons; update en/es/ru strings and fake Moonraker.
- [ ] 3.2 Verify legacy Fluidd and QIDI screen operation/status; coordinate richer Fluidd controls in the separate fork and pin only a verified release.
- [ ] 3.3 Wire install/update/uninstall and one-time rotation preference migration; remove obsolete active guards/timer records only where the replacement owns the behavior.
- [ ] 3.4 Update operator docs and the release version/changelog when implementation is ready.

## 4. Acceptance

- [ ] 4.1 Add automated transition and concurrency tests for dry-to-print, print-to-dry, tool changes, runout, resume, cancellation, hot-chamber feed waiting, invalid sensors/materials, and selected-slot eligibility changes.
- [ ] 4.2 Test multiple Boxes, cross-client starts/stops, restart/disconnect/fault recovery, legacy firmware routing, and installation locks; add G-code contract coverage for changed feed paths.
- [ ] 4.3 Run identifier and OpenSpec checks, installer core/G-code tests, UI typecheck/tests/build, and bundle smoke for the final implementation.
- [ ] 4.4 On separately authorized hardware, verify actual cooling before feed, uninterrupted printing, selected-slot rotation, and safe interruption on each claimed printer/firmware. Record measured evidence before leaving draft.
