# Tasks

Start from `origin/dev` once PR #857 is merged.

## 1. The unit interface, with the QIDI Box behind it

- [ ] 1.1 Update design.md's D2 table to the names in `box_motion*.py` as merged, and verify `openspec validate anycubic-ace --strict` passes
- [ ] 1.2 Move the Box's slot moves, inlet and hub reads, feed, and firmware check behind the unit interface (D2), and verify the existing Box, `gcode_flow`, and safety ordering tests pass with no test changed
- [ ] 1.3 Make `box_runout_continue`, `box_loaded_slot`, `box_flow_recovery`, `macro_status`, and `spoolman` read slots, inlets, and the shared tube from the unit, and verify their existing tests pass
- [ ] 1.4 Publish the unit's kind, name, connection, slot count, inlets, and climate from `vo_box_motion` (D12), make `filament.cfg` count slots from it instead of `box_count`, update the G-code path contracts, and verify the contract checks pass

## 2. Protocols and the connection

- [ ] 2.1 Add `ace_protocol.py` for both units, adapted from Kobra-S1/ACEPRO with its notices and an entry in `THIRD_PARTY_NOTICES.md`, and verify unit tests cover frames, checksums, split and damaged data, and that no command outside the spec's list can be built
- [ ] 2.2 Add an ACE stand-in to `installer/tests/` that speaks both protocols over a pseudo-terminal (D13), and verify tests cover identification, slot states, feeds, assist, the dryer, tags, resets, and coming back under a new name
- [ ] 2.3 Add `ace_link.py`'s thread to find, open, poll, and reopen the port (D7), and verify tests cover an adapter that isn't an ACE, unplugging during each kind of command, damaged answers, no answer, a klippy disconnect, and no port work on the reactor
- [ ] 2.4 Make `box485_monitor.py` skip the ACE's adapter, and verify tests cover an ACE and QIDI's own adapter

## 3. Flows on an ACE

- [ ] 3.1 Add `ace_unit.py` with slots, inlets, and the settling time after a connection, chosen at Klipper start by `vo_ace` and the absence of a Box (D8), and verify tests cover the setting off, no unit, a Box and an ACE, and two ACEs
- [ ] 3.2 Add the shared-tube record (D3), and verify tests cover a restart at each point of a load and an unload, the external spool, a runout's purge, and a pull that empties the slot
- [ ] 3.3 Add the load with learned lengths, confirmed stops, recovery, and the load-cell check (D4), and verify `gcode_flow` scenarios for a first load, a later load, a missed switch, a stop the unit ignores, and a feed the unit ends early
- [ ] 3.4 Add the unload with the ACE 2 Pro's rollback assist, the pull back, and the eject (D5), and verify `gcode_flow` scenarios for both units, caught filament, a pull that stops short, an eject during a print, and **Splitter to toolhead** unset, set, changed, and longer than the learned length
- [ ] 3.5 Add the feed during a print and tangle detection (D6), and verify tests cover pause, cancel, resume, print end, Klipper start, an assist that ends by itself, a spool inserted during a print, and a tangle with the inlet full and clear
- [ ] 3.6 Pause a print for an ACE that is gone too long and hold its resume until the unit answers, record the maintainer's exception to S2.6 for it, and verify tests cover a return in time, no return, a loss while paused, a loss between prints, and a loss while printing from the external spool
- [ ] 3.7 Run prints of several filaments with Valve Oil's and QIDI's slicer G-code on the stand-in for every printer, including a runout that continues from another slot, and verify the `gcode_flow` checks pass
- [ ] 3.8 Add the ACE's actors and failures to the safety ordering check, and verify it finds no counterexample on any printer

## 4. Dryer and tags

- [ ] 4.1 Run the ACE's dryer from `box_heat` with each unit's limit (D10), and verify tests cover the limit, a refusal, a fault, the time running out, a print's start and end, and a Klipper restart
- [ ] 4.2 Set a slot's filament from the ACE's tag data (D11), and verify tests cover a known tag, an unknown SKU, no tag, tag reads off, and a read during a print

## 5. Installer

- [ ] 5.1 List the new modules in `installer/package.yaml`, and verify the install, update, and uninstall lifecycle tests pass
- [ ] 5.2 Handle a change of unit and an uninstall with an ACE in use (D9), and verify tests start QIDI's stand-ins on the saved state each leaves

## 6. Valve Oil UI and the VO screen

- [ ] 6.1 Read slots, inlets, climate, connection, and the unit's name from the shared status in `ui/src/state/box-model.ts` and `ui/src/qidi/`, hide what an ACE doesn't have, translate the new text into every language, add an ACE to the fake printer, and verify the UI tests cover both units, a lost unit, and a Box unchanged
- [ ] 6.2 Do the same in the VO screen's Box data and Box tab, and verify its tests cover the same states with the same wording
- [ ] 6.3 Add the **Anycubic ACE** row to both screens' printer settings with its restart prompt, hidden while a QIDI Box is attached, and the **Splitter to toolhead** row shown only with an ACE in use, and verify a test on each covers it

## 7. Docs

- [ ] 7.1 Add `docs/anycubic-ace.md` on cables and leaving USB 5 V unconnected, the splitter with QIDI's hub or another, at least 600 mm of tube between it and the ACE, what to measure for **Splitter to toolhead**, inserting spools between prints, turning it on, the first load, drying, and what differs from a QIDI Box, link it from `docs/README.md`, `docs/qidi-box.md`, and `README.md`, add both settings to `docs/settings.md` and the modules to `docs/under-the-hood.md`, and verify `scripts/check_docs.py` passes
- [ ] 7.2 Add the `CHANGELOG.md` section with links to Open Creator and Kobra-S1/ACEPRO, and verify `scripts/check_docs.py` passes

## 8. Integration

- [ ] 8.1 Merge the latest `origin/dev`, run `python3 scripts/check_changed.py`, and verify every check passes

## Workflow follow-up

- Sync this change's specs into `openspec/specs/` and archive it in the same branch before the PR.
- Put the checks worth doing with a real ACE in the PR description.
