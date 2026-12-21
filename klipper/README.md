# Valve Oil's Klipper

`klippy/` is upstream Klipper v0.14.0 (`c9559fa04`) with QIDI's Max 4 01.01.07.01 Klipper and Valve Oil's fixes on top. `printers/` holds the files that differ on the Plus 5 and Smart 5 (01.01.02.01); see [`printers/README.md`](printers/README.md). Valve Oil installs it beside QIDI's `~/klipper`, which it leaves untouched, and operators choose which one runs (see [`docs/klipper.md`](../docs/klipper.md)).

`config/` and `docs/` hold only a README pointing at upstream's example configs and documentation; they're there because Moonraker serves both to Fluidd and warns when they're missing.

QIDI's closed modules (`klippy/extras/*.so`) aren't here. The installer copies them from the printer's own `~/klipper` for firmware whose modules were checked against this tree, and uses QIDI's Klipper on any other firmware.

## How it was made

The tree was built on a branch of upstream Klipper: upstream v0.14.0, then QIDI's Max 4 01.01.07.01 `klippy/` sources (line endings normalized) merged with conflicts resolved, then the port commits. In short:

- Motion (toolhead, stepper, mcu, `motion_queuing`, chelper, kinematics, input shaping), the probe family, `led`, `neopixel`, `lis2dw`, `virtual_sdcard`, `webhooks`, `configfile` and the rest are v0.14 with QIDI's behaviour put back: Box feed and unload, the acceleration cap, the extruder enable switch, reverse Z homing, homing tolerance and retries, `static_out` pins, the boot reason query, QIDI's 3MF, plate and power-loss printing, QIDI's neopixel board protocol, TESTING_PEI and load-cell re-zeroing.
- `homing.py` keeps QIDI's homing core (with Valve Oil's homing changes); v0.14's split `home_rails` and Z homing through `[probe]` aren't merged.
- QIDI's compiled modules use the pre-0.14 interfaces, which are kept as compatibility shims: removed `MCU` methods and `register_response`, `gcode.Coord(*args)`, integer `homing_axes`, `fan.set_speed(print_time, value)`, the old `manual_home` signature, `BulkDataQueue(mcu, name, oid)`, `stepper.PrinterRail`, the 2024 `probe.ProbeSessionHelper`, and step generation for `box_stepper.so`'s own motion queue (`MCU_stepper.flush_compat_trapq`, `trapq_get_queued_end`).
- `lis2dw` sends QIDI's THR firmware its older `config_lis2dw` when the board's dictionary has it.
- Homing sends QIDI's `endstop_sync_reset` to the mainboard only when the board's dictionary has it. QIDI's mainboard firmware `02.01.01.12` added it, and QIDI's Klipper for older boards never sends it.
- Valve Oil's fixes that used to be patched in at runtime are part of the source: the stepper enable timing, the probe retry limit, the reactor timer scan, the status update savings, the Box heater settings, and the print_stats_manager reset guard. MCU code that upstream calls deprecated is logged instead of shown as a warning, because QIDI's board firmware can't be rebuilt from upstream.
- The reactor keeps its timers' due times in a heap, so a wake runs the due timers without checking every timer, in the order and at the times Klipper's scan of every timer ran them (`installer/tests/klipper/test_reactor_timers.py` compares the two).
- A status query that isn't a subscription (`objects/query`) is answered at once from the objects' status, rather than at the next pass of the subscription updates, which QIDI runs once a second. Subscriptions stay on that pass.
- In a pass of the subscription updates, an object's status is read once, and a status that reads another object's, such as Valve Oil's Box runout continue reading QIDI's Box status, gets the one the pass read.
- A subscription to a whole object follows the fields the object gains or loses later, as upstream has since `c8d9a79e5`. v0.14 kept the fields the object had at the first pass.
- An accelerometer whose samples are three little-endian 16-bit values (the LIS2DW, LIS3DH and BMI160) is read by `chelper/vo_klippy.so`, Valve Oil's Rust library, when it loads (`klippy/vo_klippy.py`). Serialqueue's thread hands the chip's `sensor_bulk_data` messages to the library without waking Python, and one call a batch decodes them with the same results as upstream's Python, which on the Max 4 held about 0.2 of a core while an LIS2DW streamed. An LIS2DW's batches also carry the samples as one `array('d')` (`samples`) beside `data`. Without the library, or with a `c_helper.so` that can't hand messages over, Klippy reads them in Python as upstream does. `VO_KLIPPY_LIB` names another build of the library, for tests.
- The resonance test's moves along X and Y are planned by `vo_klippy.so` when it loads. Upstream sends each of a sweep's tens of thousands of short moves through the toolhead's lookahead in Python, which on the Max 4 held Klippy's one core near 135 Hz until the boards ran out of steps and the motors slipped. The library appends the same motion to the toolhead's trapq itself, through the toolhead's planned motion (`begin_planned_motion`). That motion can end at speed, so whenever step generation would reach its end, or the toolhead leaves its main state, the toolhead first appends a stop, and the test ends with an error saying Klipper fell behind. A test that would leave the axis limits, counting such a stop, is refused before it moves, where upstream stops partway. Tests along Z, and tests whose acceleration the toolhead's cap would lower, run upstream's moves.
- QIDI's CoreXY kinematics retry Z homing, and the retry was indented outside the loop over the axes, so `G28 X Y` homed only Y. Here the homing runs for each axis given, as upstream.

## Testing changes

Klipper's batch mode runs this tree with QIDI's real configs and compiled modules: `klippy.py printer.cfg -i test.gcode -o out.serial -d mcu.dict` in an arm64 Debian bullseye container with Python 3.9, the printers' Python. Compare the step streams against QIDI's stock tree on the same G-code. Batch mode can't trigger endstops or probes, so homing, probing and Box flows that wait on sensors need a printer.

`chelper/` changes need a new `c_helper.so`: see [`chelper/README.md`](../chelper/README.md).
