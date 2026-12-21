# Design

## Context

See `proposal.md` for why. These facts shape the approach. Each was read from this repository or from QIDI's images unless it says otherwise.

- All five supported printers use the same THR pins for the load cell, extruder, hotend heater, TMC2209, LIS2DW, and part fan, and the rest differ only in `printer.cfg`. The Max 4, Plus 5, Q2, and Q2C ship one image, `02.02.01.08`, and the Smart 5 ships `02.02.01.09`. Their data dictionaries differ only in the version string.
- QIDI's images are Klipper built for the STM32F103 at 72 MHz with an 8 MHz crystal, a 32 KiB bootloader offset, and USART1 on PB7 and PB6 at 500,000 baud. Their stack starts at `0x20007900`.
- QIDI's compiled `cs1237` and `air` modules are the same bytes on every printer. Run against a stand-in board, they send the load cell commands listed below and raise `WEIGHT sensor error` for every endstop reason of 4 or above.
- QIDI's THR reports a late timer and goes on, where upstream shuts down (`openspec/observations/qidi-platform.md`).
- QIDI's Klipper is upstream `ca815f52c`, from August 2024 (`chelper/README.md`), and the THR's commands have that commit's formats. Upstream v0.14.0 changed or renamed seven of them, for analog inputs, the accelerometer, I2C, and software SPI. Valve Oil's Klipper accepts both forms, and QIDI's only its own.
- QIDI's `31f8344d…` THR bootloader waits for the high-driver power mode of the GD32F30x, which an STM32F103 doesn't have, so a THR it runs on is a GD32F30x. One Q2, and Max 4s and Plus 5s, have that build. QIDI's application still runs the chip as an STM32F103 at 72 MHz.
- Outside reports, not checked here: [Klipper PR 7369](https://github.com/Klipper3d/klipper/pull/7369) says the Q2's THR is a GD32F303CBT6 that has run plain STM32F103 Klipper for months, and [Qidi_Q2_Mainline_Klipper](https://github.com/MisterSheikh/Qidi_Q2_Mainline_Klipper) runs upstream Klipper with upstream's load cell probe on a Q2 and replaces QIDI's THR bootloader through SWD.

## Goals / Non-Goals

**Goals:**

- One THR image for every printer, readable from source, that the installed Klipper can't tell from QIDI's except where it is safer.
- A THR that can go back to QIDI's image at any time with today's tools and with nothing to change on the printer's computer.

**Non-Goals:**

- Better probing accuracy. The trigger rule stays QIDI's, so `z_offset` and the first layer should not move.
- Replacing QIDI's bootloader.

## Decisions

### Keep QIDI's commands and write a new module for them

Two approaches were compared. (a) is upstream firmware with a new C module that answers QIDI's CS1237 commands. (b) is upstream's own CS1237 driver and `[load_cell_probe]` on both ends, which also replaces QIDI's compiled `cs1237` and `air`.

| | (a) QIDI's commands in a new module | (b) Upstream's CS1237 and load cell probe |
|---|---|---|
| Z homing safety | Same trigger rule as QIDI's, plus a stop when readings end, reach the chip's limit, or come at the wrong gain. Garbled readings are dropped by the chip's status bits. | The best checks. Also has a force limit, a drift filter, a tare range, and a trigger that must fit a tap. |
| Changes on the printer's computer | None, with Valve Oil's Klipper or QIDI's. | Large. New probe section and calibration, and new code for everything that uses `probe_air` now, such as homing, Z tilt, mesh, QIDI's Z offset calibration, and the touchscreen pages. `load_cell_probe.py` in Valve Oil's Klipper imports `cs1237`, which resolves to QIDI's module today. |
| Going back to QIDI's THR image | Any time, with today's tools. Klipper works with either image. | The THR image and Klipper's configuration must change together. A restored, rescued, or replaced THR, or a failed flash, leaves a printer that can't home until Klipper's side is changed back, and QIDI's own Klipper can't use the board after an uninstall that couldn't write the THR. |
| Differences between printers | None. One image, and `delta_v` stays in `printer.cfg`. | One image, but each printer model, and probably each printer, needs its own force calibration. |
| CPU on the THR | Polls DOUT every 50 µs and reads 1,280 times a second only while homing. Nothing at rest. | Reads continuously while probing, and runs a filter on every reading. PR 7369 reports an `mcu_awake` of about 0.34 while probing at 1,280 readings a second, and 0.004 at rest. |
| First layer | Unchanged. | The trigger point changes, so every saved Z offset has to be measured again. |
| Work left | Hardware tests, then installer admission. | All of (a)'s, plus the probe, calibration, migration, and touchscreen work, and tests of each on every printer. |

(a) is recommended. It ranks higher on the first safety rule, because no failure or rescue of the THR can leave a printer whose computer and board disagree. (b) is the better probe, and (a) doesn't stand in its way. The board option, pins, build, and checks carry over, so once (a) is on printers, (b) is a change of its own that moves to a newer Klipper and turns on upstream's driver. The two can't be in one image, because upstream's `config_cs1237` and `query_cs1237` have QIDI's names with other arguments.

### Build from the commit QIDI's Klipper uses

Upstream v0.14.0 was built first and also works with Valve Oil's Klipper. QIDI's Klipper can't talk to it, because of the changed formats. An uninstall puts QIDI's Klipper back even when it couldn't write QIDI's THR image, and that printer would then not start. At QIDI's own base commit every format matches, and either Klipper works with either image. The cost is two years of upstream changes the THR doesn't get. The one it needs, the LIS2DW fix `6269dda56b`, is in the patch.

### Patch only what the board needs

`klipper.patch` adds one board option, which:

- moves `spi2`'s MOSI from PB15 to PC0, as in QIDI's image. Upstream's `spi2` would take over PB15, which is the hotend heater, when the MAX6675 starts. The check fails if that ever happens.
- sets the flash and RAM sizes. RAM ends where QIDI's own stack starts, so every board that runs QIDI's image has it.
- gives the move queue all the memory that is left, as QIDI's image does. Upstream stops at 1,024 moves. With an extruder configured, QIDI's image holds 1,849 and this one the same.
- reports a late timer and runs it, as QIDI's THR does, instead of `Timer too close` and `Rescheduled timer in the past` shutdowns. Upstream's shutdown could end prints that finish today. The cost is that a stall on the printer's computer shows up as a late move rather than an error. The maintainer decides (see Open Questions).

A full move queue still shuts the board down, as upstream does. QIDI's image drops the command, and its `queue_pwm_out` then writes through a null pointer. No field log has it. The patch also carries the LIS2DW fix that Valve Oil patches into QIDI's image today. Everything else is upstream's code unchanged.

### No command waits inside the firmware

QIDI's commands wait for the chip in a loop. In the new module a command records what it wants and returns. A timer watches DOUT, a task does the exchange, and the reply goes out when the chip has answered. The rest of the board, its watchdog included, never waits for the load cell. After 150 ms without an answer the THR shuts down with `CS1237 timeout`, the limit and text of Valve Oil's patched build.

### Differences from QIDI's load cell behavior

- The zero is the median of nine readings. QIDI's takes ten and uses the last, so one garbled reading becomes the zero for the whole probe.
- A reading whose status bits say the chip and the board were out of step is dropped, as is one read too late. These are the shape of the isolated garbage values in the field readings.
- No reading for 10 ms, a reading at the chip's limit, a configuration the chip didn't keep, or homing before any zero ends homing with the error reason. QIDI's image stores that reason and never uses it. At 1,280 readings a second, 10 ms is 12 readings in a row. It is 0.1 mm of travel at the 10 mm/s of the first Z homing move and 0.05 mm at the 5 mm/s of a probe. A chip that lost power for a moment falls back to 10 readings a second and is caught the same way.
- A reading asked for before there has been one waits for it. QIDI's replies with no data, which QIDI's Klipper module turns into an internal error.
- The homing filter argument is accepted and not applied. QIDI's image skips its filter for every reading below 1 mV, and every field reading at rest is negative.

### Build and version

Debian bullseye's packages at a pinned snapshot build the image, as they do `c_helper.so`. The sources are committed to a throwaway repository with a fixed author, date, and tag, because upstream stamps the build date and host name into an image built any other way. `scripts/build_open_thr_firmware.py` records the checksum.

### Commands

QIDI's image has 89 commands. The prototype has 81 of them, with the same names and arguments, and 31 of its 34 replies. The missing ones belong to an HX711 and to an output type that no supported printer's configuration uses, on the THR or elsewhere.

| Group | QIDI's commands | Here |
|---|---|---|
| Load cell | `config_cs1237`, `query_cs1237`, `query_cs1237_begin`, `query_cs1237_config_r`, `query_cs1237_home_state`, `query_cs1237_read`, `query_cs1237_zero`, `query_cs1237_zero_read_only`, `cs1237_setup_home` | New module |
| Boot reason | `get_boot_reason` | New module |
| Core | `allocate_oids`, `clear_shutdown`, `debug_nop`, `debug_ping`, `debug_read`, `debug_write`, `emergency_stop`, `finalize_config`, `get_clock`, `get_config`, `get_uptime`, `identify`, `reset` | Upstream |
| Steppers and homing | `config_stepper`, `queue_step`, `reset_step_clock`, `set_next_step_dir`, `stepper_get_position`, `stepper_stop_on_trigger`, `config_endstop`, `endstop_home`, `endstop_query_state`, `config_trsync`, `trsync_set_timeout`, `trsync_start`, `trsync_trigger` | Upstream |
| Pins and fans | `config_digital_out`, `queue_digital_out`, `set_digital_out`, `set_digital_out_pwm_cycle`, `update_digital_out`, `config_pwm_out`, `queue_pwm_out`, `set_pwm_out`, `config_analog_in`, `query_analog_in`, `config_counter`, `query_counter`, `buttons_ack`, `buttons_add`, `buttons_query`, `config_buttons` | Upstream |
| SPI and I2C | `config_spi`, `config_spi_shutdown`, `config_spi_without_cs`, `spi_send`, `spi_set_bus`, `spi_set_software_bus`, `spi_transfer`, `config_i2c`, `i2c_modify_bits`, `i2c_read`, `i2c_set_bus`, `i2c_set_software_bus`, `i2c_write` | Upstream, with `spi2` moved |
| Sensors and drivers | `config_lis2dw`, `query_lis2dw`, `query_lis2dw_status`, `config_adxl345`, `query_adxl345`, `query_adxl345_status`, `config_hx71x`, `query_hx71x`, `query_hx71x_status`, `config_thermocouple`, `query_thermocouple`, `config_tmcuart`, `tmcuart_send`, `config_neopixel`, `neopixel_send`, `neopixel_update` | Upstream, with the LIS2DW fix |
| QIDI's HX711 | `config_hx711`, `hx711_setup_home`, `query_hx711`, `query_hx711_home_state`, `query_hx711_read`, `query_hx711_zero` | Left out |
| QIDI's static outputs | `config_static_out`, `queue_static_out` | Left out |

Upstream's drivers for displays and other sensors are in the image too. Leaving them out needs more patches and gains nothing, since the image is smaller than QIDI's with them.

## What was proved, and how far

`scripts/check_open_thr_firmware.py` runs both images from reset on an emulated STM32F103 and talks to them over the emulated serial port with Klipper's own protocol code. It shows that:

- the image is smaller than QIDI's, starts at the same address, and uses no more RAM;
- QIDI's `31f8344d…` bootloader starts it, and it then makes the same clock changes in the same order as QIDI's image and answers `identify` over serial;
- the clock, flash, serial, and watchdog registers, the converter, and SPI2 end up set as QIDI's image sets them, the heater pin stays an output, and `reset` resets the board;
- the load cell's configuration, zero, and readings are the same bytes, and a push either way triggers homing within 1 ms, as on QIDI's image;
- a load cell that dies, resets, reads only 0 or 1s, or reads its limit stops homing within 11 ms of the failure, while QIDI's image goes on;
- a load cell that never answers ends in `CS1237 timeout` at 150 ms with the board still answering.

The stock configurations of the Max 4, Plus 5, Q2, and Smart 5, without their Box sections, also load in Valve Oil's Klipper and in QIDI's Klipper against the image's data dictionary, with QIDI's compiled `air` and `cs1237` modules. The Q2 run used the Max 4's mainboard dictionary.

The emulator is not the chip. It takes interrupts between short runs of instructions, has no real bus timing or electrical behavior, and its CS1237 follows the datasheet and the exchanges QIDI's image makes.

## Risks / Trade-offs

- [The microcontroller may differ from an STM32F103 in a way emulation can't show] → QIDI's image sets up the clock, flash, serial port, and converter with the same register writes, and the hardware tests start with everything that doesn't move or heat.
- [A failed or interrupted flash leaves the THR without an application] → The same risk, tools, and recovery as today's patched image. The hardware plan proves an SWD way back before the first flash.
- [The new image is a different size from QIDI's, so a transfer has a different number of packets] → Tasks 2.1 and 2.2 run the transfer and recovery checks with it before any hardware.
- [Load cell noise that QIDI's image tolerates could end homing] → Only 12 unusable readings in a row or a reading at the chip's limit do so. QIDI's image shuts the THR down at that limit.
- [QIDI may have changed other THR code in ways its dictionary doesn't show] → Emulation compares the parts Klipper uses, and the hardware plan compares every input and output with a baseline from the patched image.

## Migration Plan

Nothing migrates in this change. A printer changes to the open image, and back, only by the hardware tests' explicit transfers.

## Open Questions

For the maintainer:

- Late timers. Report and go on, as QIDI's THR and the prototype do, or shut down, as upstream does?
- Homing triggers on one reading, as QIDI's does. Asking for two in a row would ignore a single clean but wrong reading, at the cost of 0.8 ms, or 4 µm at 5 mm/s. Is a field case needed first?
- Whether to go on with a board whose SWD can't be reached, where the bootloader is the only way back.
- The version string. The touchscreen's notice accepts a THR whose version starts with the one in QIDI's package, which is `02.02.01.08` on four printers and `02.02.01.09` on the Smart 5. One image can start with only one of them, so shipping needs either two builds that differ only in their version or a change to that notice.

Facts only a board can give:

- The exact microcontroller on the Max 4, Plus 5, and Smart 5 THR, its RAM size, and whether its flash can be read through SWD. Two THRs measured here report an STM32F103xE's device ID and 128 KiB of flash.
- Whether SWD and BOOT0 can be reached on each THR.
- Whether the load cell's DOUT has a pull-up or pull-down on the board. The prototype turns on the chip's own pull-up so that a missing load cell reads as never ready, and QIDI's turns on a pull-down.
- What the CS1237 does with DOUT and its configuration when its power dips, and how many readings after a configuration change are unsettled. The prototype drops four.
- How often garbled readings happen with the new read timing.
- The trigger's delay after contact and its effect on the Z position, compared with QIDI's image.
- `mcu_awake`, serial retransmits, and late timers during homing, resonance tests, and long prints.
