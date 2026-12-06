## 1. Klipper

- [x] 1.1 Add `vo_start_stages` with `_VO_START_STAGE` (plan, stage) and its clearing, ending at `vo_prime_handoff`'s retract and at the first layer after a pause; verify with Klipper module tests.
- [x] 1.2 Plan and report the stages from print start's homing, the staggered heating macros, the filament prep's three branches, and the mesh step, with no slicer pack change; update the start-print path contracts and generated views per `openspec/contracts/README.md`, and verify with the G-code flow harness for all three printers (no Box, Box load, kept filament, staggered heating with a chamber, a pause and resume during the start, a failed start, and a cancel during the mesh).
- [x] 1.3 Keep QIDI's start sub status to values it takes, mapping or leaving out the rest; verify with Klipper module tests and no `not valid for main status` line in any flow start on the three printers.

## 2. VO UI

- [x] 2.1 List the stages on Home's print card during the start, with en, es, and ru strings, and run them in the fake Moonraker; verify with `ui` tests, typecheck, and build.
- [x] 2.2 Document the stages in `docs/print-start.md` and add the `CHANGELOG.md` lines; verify with the docs and changelog checks.

## 3. Hardware

- [ ] 3.1 On a Max 4, a Plus 5, and a Smart 5, start a print with the Box and one from the external spool, from VO UI and from a slicer upload with a file sliced before this change, and check the card's stages against what the printer does, the console for `not valid for main status` lines, and a cancel during the start. Operator only; agents never run prints.
