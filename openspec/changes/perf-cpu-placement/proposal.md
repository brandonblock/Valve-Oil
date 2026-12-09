# Proposal

## Why

Valve Oil keeps Klipper on CPUs 1 and 2 and everything else on CPUs 0 and 3, but some work still lands in the wrong place:

- On the Smart 5 the mainboard is on a UART (`ttyS1`), not USB, and its interrupt was left to irqbalance. All 7 M of its interrupts sat on CPU 0 with the touchscreen and the camera.
- irqbalance places every interrupt it isn't told to leave alone over all four CPUs. It had put an eMMC or Wi-Fi interrupt (`dw-mci`) on Klipper's CPU 2 on the Smart 5 (1.9 M) and the Plus 5 (9.8 M).
- The hourly update check, 15 to 25 s of Python on the printer, runs at nice 0 on any CPU, including Klipper's.
- Every program Moonraker starts inherits Moonraker's nice -5. A timelapse render (ffmpeg, two threads, minutes after a print) and the G-code metadata extractor then take CPUs 0 and 3 from Moonraker itself, and nearly all of them from the VO screen and Valve Oil's services at nice 10.
- Moonraker runs without the malloc settings Valve Oil's add-ons have, so each worker thread gets its own glibc arena.
- The interrupt pin's wait checks every second for as long as Klipper hasn't opened the port.

Changing a priority or CPU tuning drop-in makes the next install or automatic update reboot the printer, so these ship together and reboot each printer once.

## What Changes

- The mainboard's serial interrupt is pinned to CPU 1 and banned from irqbalance when the installed printer's `[mcu] serial:` names a UART. The port is read from `printer.cfg` and the files it includes, as Klipper reads them. A printer whose mainboard is on USB pins nothing more.
- irqbalance balances only over CPUs 0 and 3 (`IRQBALANCE_BANNED_CPULIST=1-2`). The pinned interrupts keep their CPUs.
- The interrupt pin's wait checks every second for a minute, then every 30 s, until the port opens.
- `vo-auto-update.service` runs the check at nice 10 on CPUs 0 and 3. An install, a board read or flash, or a QIDI firmware update it starts runs at nice 0 on every CPU, as before.
- Moonraker's metadata extractor runs at nice 0 instead of -5, and an ffmpeg Moonraker starts runs at nice 10. Their output is unchanged.
- Moonraker runs with `MALLOC_ARENA_MAX=2` and `MALLOC_TRIM_THRESHOLD_=65536`.

## Capabilities

### Modified Capabilities

- `installer-lifecycle`: the "Print-critical services get the CPU first" requirement covers the mainboard UART pin, irqbalance's banned CPUs, the wait's backoff, the update check's priority, and the priority of programs Moonraker starts.

## Impact

- `installer/runtime/cpu_tuning.py` and `system_optimizations.py` (the drop-ins take the port from the installed `printer.cfg`), `service_priority.py`, `auto_update.py`, `bootstrap.py`, `moonraker_file_manager.py`, and `installer/system/vo_moonraker_fixes.py`.
- `docs/under-the-hood.md`, `docs/fixes.md`, and `CHANGELOG.md`.
- The next install or automatic update reboots every printer once, as any change to these drop-ins does.
