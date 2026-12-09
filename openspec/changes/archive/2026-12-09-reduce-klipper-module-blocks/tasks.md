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

- [x] 4.3 Any printer, idle, `printer.cfg` backed up first. `BED_MESH_PROFILE SAVE=vo_perf_test` then `SAVE_CONFIG_QD`, then `BED_MESH_PROFILE REMOVE=vo_perf_test` and `SAVE_CONFIG_QD`, 3 times, with a probe running: one connection to `~/printer_data/comms/klippy.sock` that sends `{"id":n,"method":"info"}` every 20 ms and logs replies over 40 ms. Accept no `vo_klipper_health: Klipper's main loop was blocked for` line and no probe gap over 50 ms, with the profile saved and removed in `printer.cfg`. (Plus 5 and Smart 5, 2026-12-09, after the fix that finds Klipper's own handler inside `register_command`'s lambda and holds Klipper's idle garbage collection until the save ends. Plus 5, QIDI's Klipper, two runs of three rounds: each `SAVE_CONFIG_QD` took 1.70 to 1.84 s and the slowest probe reply was 149.5 ms (largest gap 165.2 ms), against 1.41 to 1.48 s of held replies per save on dev 671f9748 the same morning. `vo_klipper_health` reported a largest timer delay of 34 ms. Before the garbage collection hold, one save in each run of six held the replies for 305 and 373 ms. Smart 5, Valve Oil's Klipper, three rounds: each `SAVE_CONFIG_QD` took 0.91 to 0.98 s, the slowest probe reply was 64.1 ms (largest gap 80.9 ms), no `main loop was blocked for` line was logged, and Klipper's own busy report named only a 62 ms garbage collection after a save, against 0.67 to 0.85 s of held replies per save and two `main loop was blocked for 0.68 to 0.81 s` lines on dev the same day. Idle, with no save, the Smart 5's probe saw a 144 ms reply from Klipper's idle garbage collection in one 40 s run, so the 50 ms bound isn't met even at rest. The profile was saved and removed in `printer.cfg` each round. Klipper's rewrite changed the indentation of the `kamp` mesh's points, so `printer.cfg` was put back byte for byte after each run (SHA-256 checked against the backup) and the test's backups removed.)
- [x] 4.4 Any printer, idle. With 4.3's probe running, run `VO_RS_BOX_REPORT` 3 times 10 s apart after a Klipper restart. Accept no probe gap over 60 ms and a report file newer than each command's start. (Plus 5, 2026-12-09, dev 671f9748, QIDI's Klipper, after a RESTART: each report was written 0.45, 0.26 and 0.26 s after its command started. The slowest probe reply took 58.3 ms. The longest stretch between two replies was 75.5 ms, once, at the first command.)
