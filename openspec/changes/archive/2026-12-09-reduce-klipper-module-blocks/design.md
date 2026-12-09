## Context

The performance review of 2026-12-08 measured these costs on an idle Smart 5 (Valve Oil's Klipper) and Plus 5 (QIDI's Klipper), both on 26.12.06.1. Pure Python on the printers runs about 60 times slower than an arm64 Debian bullseye container, and 35 to 49 times slower than Apple's Python 3.9 on a Mac. Every module here runs on both Klippers.

Old and new modules timed side by side on the idle Smart 5's Python 3.9.2 with its own saved variables (89), filament database, and the last 4,000 lines of its `klippy.log` (`nice -n 19`, nothing moved, nothing written outside `/dev/shm`):

| Work | Before | After |
|---|---|---|
| Sync figures, two-Box main load (17 s, 2,266 reports), main loop | 93.1 ms | 38.0 ms |
| Sync figures, load-cell probe tap (1 s, two boards) | 5.3 ms | 2.1 ms |
| Host snapshot at each sync start | 5.2 ms | 2.7 ms, plus 1.7 ms only for a failed sync |
| Box save, unchanged value | 1.63 ms | 0.026 ms |
| Box save, changed value | 9.8 ms | 5.7 ms |
| `SAVE_VARIABLE`, changed value | 9.2 ms | 4.8 ms |
| Creality record decrypt, a tag's first poll | 32.4 ms | 2.6 ms |
| Creality record, the Box's repeat polls | 32.4 ms | 0.015 ms |
| Creality key from the UID | 5.0 ms | 0.8 ms |
| Filament database lookup, hit / miss | 3.3 / 5.8 ms | 0.08 / 1.4 ms |
| Filament catalog import, and merge plan, at Klipper start | 85 + 120 ms | 24 + 124 ms |
| Filament catalog held after start (tracemalloc) | 529 kB | 231 kB |
| Block watcher thread, idle loop passing every 0.25 s | 0.78% of a core | 0.36% of a core |
| RS-485 log handler, per `klippy.log` line | 78 µs | 39 µs |
| RS-485 frame CRC, 20 bytes | 0.24 ms | 0.04 ms |
| `box_stepper.so` hash after RESTART | 36 ms | 0.1 ms |

The old block watcher's 0.78% matches the 0.78% the review measured on the live thread. Two changes weren't timed on a printer, because they write printer files. QIDI's `SAVE_CONFIG_QD` held the main loop for over 2 s by QIDI's own header and the review, and now leaves only reactor waits in it. `VO_RS_BOX_REPORT`'s hashing of 27 MB (154 to 190 ms measured for QIDI's Box modules) and `dmesg` (37 ms) leave the main loop, which only reads the printer's state for it.

## Goals / Non-Goals

**Goals:**
- Take the work that holds Klipper's main loop for 50 ms or more out of it, or make it short, without changing any file, status, log line, or error a module produces.
- Lower idle CPU and start-up memory where the work is wasted.

**Non-Goals:**
- Anything that changes timing operators see, such as the Box auto-feed stop wait, the link monitor's log lines and switch, Box MCU temperature report rates, and the slower polls of `box_humidity`, `box_spool_roll`, `box_watch`, and `box_link_monitor`. Each would change when something is noticed or reported.
- Persisting the `.so` hashes across Klipper processes. It would add a state file to `printer_data` for about 75 ms at boot.

## Decisions

### QIDI's `SAVE_CONFIG_QD` runs as it is, in a thread

The review proposed writing the file with the module's own background writer. Running QIDI's handler itself keeps its checks, error messages, file contents, backup naming, and its `sync` exactly, on QIDI's Klipper and on Valve Oil's, whose `SAVE_CONFIG_QD` differ. The handler only reads the config objects and writes files, and while the command waits it holds Klipper's G-code mutex, so no command can change the pending values meanwhile. The thread is the module's save thread, so `SAVE_CONFIG`, `VO_SAVE_CONFIG_QD`, and a RESTART wait for it as they wait for a background save. A wrapper some other module put on `SAVE_CONFIG_QD` might do more, so only Klipper's own bound handler runs in the thread. Both Klippers' `register_command` keep that handler inside the lambda that parses its parameters, so the module reads the handler from the lambda's closure and compares it with the configfile's `cmd_SAVE_CONFIG_QD` (on `PrinterConfig` in QIDI's Klipper, on `ConfigAutoSave` in Valve Oil's). Klipper collects garbage when its main loop is idle, which it is while the command waits, and the save makes objects all the while, so a full collection could land mid-save and hold the loop for 0.3 s on the Plus 5. The command holds that collection until the save ends, as the save did when it held the loop.

### `VO_RS_BOX_REPORT` waits with reactor pauses

The command builds the report's printer state in the main loop, waits for a worker still writing an earlier report, starts its own worker, and waits for it, pausing 50 ms at a time. Between the first wait's end and the start nothing yields, so no 10-minute sample can start a worker in between, and samples during the wait see the command's worker running and leave it. Shutdown and disconnect still write inline, since the reactor may not run then.

### Sync figures with the same numbers for less

For two boards, each report only renews the other board's deadline. The sender's own deadline depends on the other board's last report, which this report doesn't move, and it was already worked out when that report came. The general loop stays for one and three boards. Klipper's `clock32_to_clock64` and `estimate_clock_systime` run inline when the MCU's clock sync uses Klipper's own `ClockSync` methods, reading `last_clock` and `clock_est` per report as the methods do. A test checks the figures against Klipper's renewal rule over random syncs of one to three boards.

### Box saves answered from one full check

A Box save of the value already saved returns at once when the saved variables are the same dict object, of the same size, as the last save that checked them whole, the name is lowercase and saved, and the value is exact and of the same type with the same text. A full check that found them sorted, lowercase, and exact remembers them, and so does a write whose result is sorted. A name with capitals sorts before the rest, so a full check of one doesn't prove the order and isn't remembered. The new value is copied with the rest, so a Box module that changes a list it saved and saves it again still writes it.

### The file's text, written directly

ConfigParser writes `[Variables]`, `name = value` per line, and a blank line, lowercasing names and refusing values that fail its `%` interpolation check. The direct text is used only for names of letters, digits, and underscores and values without `%` or a line break, where those rules can't apply. Anything else still goes through ConfigParser, so `SAVE_VARIABLE` with a lone `%` in a saved value still falls back to QIDI's handler.

### The filament catalog's filaments as text

`CATALOG["filaments"]` parses them each time it's read and keeps nothing. Only the start-up merge reads them, once per plan. Start-up time stays about the same, since the parse moves from import into the merge.

### Command stalls from Klipper's own stats

Klipper's stats pass parses every board's serial counters into `last_stats` once a second. Reading that dict skips a second parse. A dict the pass hasn't replaced since the last reading is skipped, so a reading is never counted twice and a run of resends isn't split. A shutdown still reads the counters at once.
