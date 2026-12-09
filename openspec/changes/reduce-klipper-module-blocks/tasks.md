## 1. Main-loop blocks

- [x] 1.1 `background_save_config.py`: run Klipper's own `SAVE_CONFIG_QD` handler in the save thread and wait with reactor pauses, raising its error to the caller. Leave any other handler, such as another module's wrapper, on the main thread.
- [x] 1.2 `box485_monitor.py`: `VO_RS_BOX_REPORT` waits for a report the worker is writing, then starts its own in the worker and waits for it. Shutdown and disconnect stay inline.
- [x] 1.3 `klipper_health.py`: the sync figures with inline clock conversions and the two-board renewal; `/proc` parsed only for a failed sync; timing reports dropped once reported.
- [x] 1.4 `save_variables_fast.py`: direct file text, the unchanged Box save shortcut, and a plain deep copy of the saved values, the Box module's value included.
- [x] 1.5 `box_rfid.py`: table AES with cached round keys, recent Creality keys and records remembered, one decode in `inspect`, the `find` index per file read, and the job status without a deep copy.

## 2. Idle and start-up

- [x] 2.1 `klipper_health.py`: the block watcher's `time.sleep`, its wake at the first possible sample, and one stack per sleep; the command stall check from Klipper's `last_stats`.
- [x] 2.2 `filament_catalog.py` and `scripts/generate_filament_catalog.py`: filaments kept as text and parsed by the merge.
- [x] 2.3 `box_feed_motion.py` and `box_flow_recovery.py`: `.so` hashes kept by file stat across RESTART.
- [x] 2.4 Smaller items: the RS-485 log line pre-check, CRC table, and redaction in pieces; `print_stats.state` read directly; Spoolman's check skipped while the saved variables are unchanged.

## 3. Tests

- [x] 3.1 Equivalence: sync figures against Klipper's renewal rule for one to three boards; random Box and `SAVE_VARIABLE` saves against QIDI's saves; AES against FIPS-197; the RS-485 pre-check and piecewise redaction against the whole regexes.
- [x] 3.2 Behaviour: `VO_RS_BOX_REPORT` and `SAVE_CONFIG_QD` run their work while the command waits and keep their results and errors; a stats reading Klipper hasn't renewed counts once; a replaced `box_stepper.so` is hashed again; a failed sync still logs preemptions and interrupts.
- [x] 3.3 Idle benchmarks on the Smart 5 of the old and new modules (design.md).

## 4. On printers (owner)

- [ ] 4.1 Two-Box printer, idle, user-run Box loads (Box motors move). Load and unload one slot 5 times before and after, holding one connection to `~/printer_data/comms/klippy.sock` that sends `{"id":n,"method":"info"}` every 20 ms and logs replies over 40 ms. Match the spikes with `vo_klipper_health: N endstop syncs from HH:MM:SS passed`. Accept when the median spike at a main-load end is under 25 ms after (60 to 125 ms before).
- [ ] 4.2 Same printer and probe, around a user-run Box print start (`BOX_PRINT_START`'s saves). Accept one spike under 30 ms after (80 to 110 ms before).
- [ ] 4.3 Any printer, idle, `printer.cfg` backed up first. `BED_MESH_PROFILE SAVE=vo_perf_test` then `SAVE_CONFIG_QD`, then `BED_MESH_PROFILE REMOVE=vo_perf_test` and `SAVE_CONFIG_QD`, 3 times, with the probe above running. Accept no `vo_klipper_health: Klipper's main loop was blocked for` line and no probe gap over 50 ms, with the profile saved and removed in `printer.cfg`.
- [ ] 4.4 Any printer, idle. With the probe above, run `VO_RS_BOX_REPORT` 3 times 10 s apart after a Klipper restart. Accept no probe gap over 60 ms and a report file newer than each command's start.
- [ ] 4.5 A Box on Valve Oil's Box firmware with a Creality tag, a Bambu tag, and a blank MIFARE Classic tag in turn, inserted or read with `READ_RFID` (slot motor moves, user-run). Each reads as before.
