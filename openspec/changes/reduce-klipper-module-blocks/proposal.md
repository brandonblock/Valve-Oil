## Why

Klipper sends the boards their steps from its main loop, and on the Max 4 a block of the loop has slipped the closed-loop X and Y motors (issues #454, #479). The 2026-12-08 performance review found work in Valve Oil's own Klipper modules that still holds the loop. QIDI's `SAVE_CONFIG_QD` held it for over 2 s, `VO_RS_BOX_REPORT` for 0.2 to 0.5 s, the endstop sync analysis for about 0.1 s at the end of each two-Box main load, and the Box modules' variable saves for 80 to 110 ms at a Box print start. Other module work costs CPU at idle or start-up for nothing. The block watcher's wakes take 0.78% of a core idle on the Smart 5, and the filament catalog keeps about 0.3 to 0.6 MB parsed for one read at start-up.

## What Changes

- QIDI's `SAVE_CONFIG_QD` runs as it is, `sync` included, in a thread while the command waits with reactor pauses. It finishes only once `printer.cfg` is written and on storage, and its errors still stop the macro.
- `VO_RS_BOX_REPORT` hands the module hashes, the kernel log, the JSON, and the file to the report's worker thread and waits for it, as the 10-minute report already does.
- The endstop sync figures are worked out with Klipper's clock conversions inline and, for a two-board sync, only the renewal each report can make. Every figure stays the same. A sync's start reads `/proc` but parses it only when the sync fails, and a reported sync drops its timing reports.
- Box variable saves answer an unchanged save from the last full check of the same saved variables, and every save writes the file's text directly, byte for byte what ConfigParser writes. Anything ConfigParser would treat differently still goes through it, and a lone `%` still goes to QIDI's handler.
- The Creality tag cipher uses multiplication tables and remembers recent keys and records, and an inspected tag is decoded once. The filament database lookup builds its name index once per file read.
- The filament catalog's filaments stay unparsed text until the start-up merge reads them.
- The block watcher sleeps with `time.sleep`, wakes when a block could first need sampling, and takes a sleeping loop's stack once per sleep.
- The command stall check reads the serial counters Klipper's stats pass already parsed each second.
- Among smaller items, the Box modules' `.so` hashes are kept across RESTART by file stat, the RS-485 log handler tests for its regex's text first, the RS-485 frame CRC uses a table, the report is redacted a piece at a time, the RFID status no longer deep-copies its job, a dropped move in a cancelled part reads `print_stats.state` directly, and Spoolman's twice-a-second check skips while the saved variables are unchanged.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: QIDI's `SAVE_CONFIG_QD` no longer holds Klipper's main loop, and `VO_RS_BOX_REPORT` writes its report outside it.

## Impact

- `installer/klipper/extras/`: `background_save_config.py`, `box485_monitor.py`, `klipper_health.py`, `save_variables_fast.py`, `box_rfid.py`, `filament_catalog.py`, `box_feed_motion.py`, `box_flow_recovery.py`, `spoolman.py`.
- `scripts/generate_filament_catalog.py` writes the catalog's new layout.
- The Klipper module tests for each, and `CHANGELOG.md`.
