# Design

## Context

See `proposal.md` for why. These facts shape the approach. Each was read from this repository or from QIDI's images unless it says otherwise.

- All five supported printers use the same THR pins for the load cell, extruder, hotend heater, TMC2209, LIS2DW, and part fan, and the rest differ only in `printer.cfg`. The Max 4, Plus 5, Q2, and Q2C ship one image, `02.02.01.08`, and the Smart 5 ships `02.02.01.09`. Their data dictionaries differ only in the version string.
- QIDI's images are Klipper built for the STM32F103 at 72 MHz with an 8 MHz crystal, a 32 KiB bootloader offset, and USART1 on PB7 and PB6 at 500,000 baud. Their stack starts at `0x20007900`.
- QIDI's compiled `cs1237` and `air` modules are the same bytes on every printer. Run against a stand-in board, they send the load cell commands listed below and raise `WEIGHT sensor error` for every endstop reason of 4 or above.
- QIDI's THR reports a late timer and goes on, where upstream shuts down (`openspec/observations/qidi-platform.md`).
- QIDI's Klipper is upstream `ca815f52c`, from August 2024 (`chelper/README.md`), and the THR's commands have that commit's formats. Upstream v0.14.0 changed or renamed seven of them, for analog inputs, the accelerometer, I2C, and software SPI. Valve Oil's Klipper accepts both forms, and QIDI's only its own.
- The THRs read so far have the same chip identification, whichever bootloader they have.
  - Measured: CPUID `0x410fc241` (Cortex-M4 r0p1), DBGMCU_IDCODE `0x21040414`, and 128 KiB of flash on the Plus 5 (`46358f30…`), the Smart 5 (`a21a3019…`), and operators' Max 4s with `31f8344d…` and `0302f39c…` (issue #346). An STM32F103 is a Cortex-M3, so none of these is one.
  - Inferred: they are GD32F30x chips. Every captured bootloader turns on that family's high-driver power mode and waits for it, and PR 7369 (below) names a GD32F303CBT6 on a Q2. No register read here gives a vendor or part number.
  - Inferred: the open image has already run on this chip, on the Plus 5 and the Smart 5. QIDI's application also runs it as an STM32F103 at 72 MHz.
- Outside reports, not checked here: [Klipper PR 7369](https://github.com/Klipper3d/klipper/pull/7369) says the Q2's THR is a GD32F303CBT6 that has run plain STM32F103 Klipper for months, and [Qidi_Q2_Mainline_Klipper](https://github.com/MisterSheikh/Qidi_Q2_Mainline_Klipper) runs upstream Klipper with upstream's load cell probe on a Q2 and replaces QIDI's THR bootloader through SWD.

## Goals / Non-Goals

**Goals:**

- One THR image for every printer, readable from source, that the installed Klipper can't tell from QIDI's except where it is safer.
- A THR that can go back to QIDI's image by software alone, even from an image that never answers, with nothing to change in Klipper's configuration.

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
| Going back to QIDI's THR image | Any time, through the bootloader. Klipper works with either image. | The THR image and Klipper's configuration must change together. A restored, rescued, or replaced THR, or a failed flash, leaves a printer that can't home until Klipper's side is changed back, and QIDI's own Klipper can't use the board after an uninstall that couldn't write the THR. |
| Differences between printers | None. One image, and `delta_v` stays in `printer.cfg`. | One image, but each printer model, and probably each printer, needs its own force calibration. |
| CPU on the THR | Polls DOUT every 50 µs and reads 1,280 times a second only while homing. Nothing at rest. | Reads continuously while probing, and runs a filter on every reading. PR 7369 reports an `mcu_awake` of about 0.34 while probing at 1,280 readings a second, and 0.004 at rest. |
| First layer | Unchanged. | The trigger point changes, so every saved Z offset has to be measured again. |
| Work left | Hardware tests. | All of (a)'s, plus the probe, calibration, migration, and touchscreen work, and tests of each on every printer. |

(a) is recommended. It ranks higher on the first safety rule, because no failure or rescue of the THR can leave a printer whose computer and board disagree. (b) is the better probe, and (a) doesn't stand in its way. The board option, pins, build, and checks carry over, so once (a) is on printers, (b) is a change of its own that moves to a newer Klipper and turns on upstream's driver. The two can't be in one image, because upstream's `config_cs1237` and `query_cs1237` have QIDI's names with other arguments.

### Build from the commit QIDI's Klipper uses

Upstream v0.14.0 was built first and also works with Valve Oil's Klipper. QIDI's Klipper can't talk to it, because of the changed formats. An uninstall puts QIDI's Klipper back even when it couldn't write QIDI's THR image, and that printer would then not start. At QIDI's own base commit every format matches, and either Klipper works with either image. The cost is two years of upstream changes the THR doesn't get. The one it needs, the LIS2DW fix `6269dda56b`, is in the patch.

### Patch only what the board needs

`klipper.patch` adds one board option, which:

- moves `spi2`'s MOSI from PB15 to PC0, as in QIDI's image. Upstream's `spi2` would take over PB15, which is the hotend heater, when the MAX6675 starts. The check fails if that ever happens.
- sets the flash and RAM sizes. RAM ends where QIDI's own stack starts, so every board that runs QIDI's image has it.
- gives the move queue all the memory that is left, as QIDI's image does. Upstream stops at 1,024 moves. With an extruder configured, QIDI's image holds 1,849 and this one the same.
- runs a late timer and reports it, instead of the `Timer too close` and `Rescheduled timer in the past` shutdowns (see "Late timers carry on and are always reported").

A full move queue still shuts the board down, as upstream does. QIDI's image drops the command, and its `queue_pwm_out` then writes through a null pointer. No field log has it. The patch also carries the LIS2DW fix that Valve Oil patched into QIDI's image. Everything else is upstream's code unchanged.

### Late timers carry on and are always reported

The maintainer decided that a late event never stops a print, and that none passes in silence. Upstream's shutdowns could end prints that finish today on QIDI's image.

QIDI's image runs a late event too, but reports only a timer more than about 1 ms behind its own repeats, as `armcm_timer: timer_dispatch_many(), diff=…` and `Rescheduled timer in the past`. In emulation one late event, or five in a row, sends nothing, and neither THR image holds the text `Timer too close`. Only QIDI's mainboard has a report with that name. So the open image uses upstream's own words:

- `Timer too close, events=… worst_late_us=…` when an event was already due when it was scheduled.
- `Rescheduled timer in the past, events=… worst_late_us=…` when the only late events were timers more than 1 ms behind their own repeats.

A stall usually causes both, and is reported once, under the first text.

- **At most one report a second.** Each gives the number of late events since the last report and the worst lateness among them, so a burst of late steps costs one short line a second.
- **Recorded in the interrupt, sent from a task.** Both places can run in the timer interrupt. `output()` there is dropped when the main loop is in the middle of a message, so the interrupt only counts, and a task sends. As with any message, a report is lost if the serial transmit buffer is full at that moment.
- **Upstream's time limits stay.** The heater's `max_duration`, `Missed scheduling of next digital out event`, and the trsync timeouts are upstream's code. After a late heater update QIDI's image counts the limit from when the update ran, and upstream from when it was due, so the open image turns the heater off no later than QIDI's.

Klipper writes a board's `output()` lines to `klippy.log` only. `installer/klipper/extras/klipper_health.py`, which already tells the operator when the boards ran out of steps or a command stalled Klipper, shows these in the console too, one line for each report.

### No command waits inside the firmware

QIDI's commands wait for the chip in a loop. In the new module a command records what it wants and returns. A timer watches DOUT, a task does the exchange, and the reply goes out when the chip has answered. The rest of the board, its watchdog included, never waits for the load cell. After 150 ms without an answer the THR shuts down with `CS1237 timeout`, the limit and text of Valve Oil's patched builds.

### Differences from QIDI's load cell behavior

- The zero is the median of nine readings. QIDI's takes ten and uses the last, so one garbled reading becomes the zero for the whole probe.
- A reading counts only when DOUT was seen high and then low just before it, and the read ended with DOUT high (see "A reading counts only right after the chip has it").
- A reading whose status bits say the chip and the board were out of step is dropped, as is one read too late.
- No reading for 10 ms, a reading at the chip's limit, a configuration the chip didn't keep, or homing before any zero ends homing with the error reason. QIDI's image stores that reason and never uses it. At 1,280 readings a second, 10 ms is 12 readings in a row. It is 0.1 mm of travel at the 10 mm/s of the first Z homing move and 0.05 mm at the 5 mm/s of a probe. A chip that lost power for a moment falls back to 10 readings a second and is caught the same way. This stop has only run in emulation. The maintainer dropped the printer tests that would take the load cell away.
- A reading asked for before there has been one waits for it. QIDI's replies with no data, which QIDI's Klipper module turns into an internal error.
- Homing triggers on one reading, as QIDI's does. The maintainer decided to keep that.
- The homing filter argument is accepted and not applied. QIDI's image skips its filter for every reading below 1 mV, and every field reading at rest is negative.

### A reading counts only right after the chip has it

The CS1237 has a new reading every 781 µs whether or not the last one was read, or is being read. Its datasheet forbids reads for the 26.13 µs before each one. DOUT is high then, clocks do nothing, and the next clock after that shifts out the first bit of the new reading. Nothing marks a read that ran into this.

`open-valve-oil.1` took DOUT low to mean a reading had just finished. At rest nothing reads the chip, so DOUT is low nearly all the time and the waiting reading can be up to 781 µs old. On a Plus 5, 4 of 200 single readings were spoiled that way. `0xed7fff` is ten bits of the reading of about `0xed4a..`, then ones. `0xfffed4` is twelve ones, then the new reading from its first bit. `0xffffb5` is the same with two bits of the old reading in front, which are also ones. All three fit an update that lasts twelve clocks. The status bit check misses them because bit 26 falls on a 0 of the new reading.

- **An edge comes first.** After polling starts, a low DOUT is read and thrown away, which leaves DOUT high, and the next low is a new reading. The read then starts within about one poll of the chip finishing, and the chip's next update is 700 µs away.
- **A read that is cut short leaves DOUT on a data bit.** If that bit is 1, DOUT going low still means a new reading, because only an update can change it. If it is 0, the board waits 900 µs, reads and throws away again, and looks for the edge again. The wait puts that read far from an update, and avoids clocking a chip that is part way through a reading, where more than 27 clocks would start a register command.
- **The read must end with DOUT high.** The datasheet's clock 27 leaves it high, so a low there means the read was cut short.
- **The limits stay.** Reads that are thrown away don't count as progress, so homing still ends after 10 ms without a reading, and any other wait after 150 ms.

In `open-valve-oil.1` the first reading after polling starts could be a spoiled one. A single reading had nothing to protect it. The zero is a median of nine, which one spoiled reading can't move. Homing polls from before the clock it counts from, so the spoiled reading came too early to count unless homing began within a millisecond or so, or the board's main loop was held up for most of the chip's period. In emulation both gave false contacts, and neither does now.

QIDI's image, and so Valve Oil's patched one, reads whenever DOUT is low, and has the same fault. At rest, 74 of 3,000 readings on the same Plus 5 were spoiled on QIDI's image and none on `open-valve-oil.2`. What that means for homing, from emulation and Klipper's code:

- **The first reading of a move doesn't count.** Klipper flushes its step queue before every homing or probing move, which puts the move's start, and the clock homing counts from, at least 0.25 s ahead. Polling starts when the command arrives. In emulation homing that counts from 5 ms or more after polling gives no false contact. Homing that counts from the first reading does in about 2% of starts, which would take a printer's computer that held the command up for a quarter of a second.
- **Later readings are read within about a poll of the chip finishing.** One is spoiled only when the board holds a read up for about half a millisecond or more. Nothing found in the image takes that long while homing.
- **The zero depends on the chip's clock.** QIDI's code takes ten readings 700 µs apart plus the time of a read, about 750 µs, and keeps the last. That misses the chip's updates at its nominal 781 µs. In emulation a chip that runs 4% fast or more spoils up to one zero in ten, and one more than 34,000 counts off gives contact as soon as homing counts. None of 1,600 zeros in 20 operator logs is near 0 mV, which many spoiled values are, so such a chip hasn't been seen. How fast the chip on a printer runs hasn't been measured.

`open-valve-oil.2` has none of these at any chip speed tried, 10% fast to 8% slow. 

### Accelerometer load

`mcu_awake` on a Plus 5 was 1.06 to 1.17 s in a 5 s period while measuring the accelerometer, against 0.37 to 0.73 on the patched image. That is expected. The LIS2DW is on software SPI, 1,600 samples a second at 72 bits each. For one sample this image runs 4,030 instructions and QIDI's 2,480, because Klipper's build calls a function for each pin change and QIDI's has them inline. It is 23% of the processor and only while measuring, so nothing is changed for it.

### Build and version

Debian bullseye's packages at a pinned snapshot build the image, as they do `c_helper.so`. The sources are committed to a throwaway repository with a fixed author, date, and tag, because upstream stamps the build date and host name into an image built any other way. The THR manifests hold the size and checksum, and the build fails on any other image.

The maintainer decided that Valve Oil has one THR firmware, this image, on every supported printer and every admitted bootloader, `0302f39c…` included. The patched QIDI images go away with their manifests, builder, and checker.

The image has a version of its own. It is `open-valve-oil.2`, named as `patched_version` is, with `open` where the patched images have QIDI's version. QIDI's touchscreen app, whose notice compares THR versions, doesn't run once Valve Oil is installed. Nothing in the installer needs a THR version to start with QIDI's. It compares the version Klipper reports with the exact strings in the printer's manifest, and decides what to write from the SHA-256 it reads back.

The image is committed, as the C helper libraries are, and the bundle carries it with the patch, the module, and the configuration it is built from. CI checks the committed image against the hash in both manifests and runs it in emulation. It doesn't rebuild it, which needs Docker and Debian's snapshot server.

### Moving off the patched images

Each manifest names one of QIDI's images, the open image, and every image a printer may still hold. A transfer needs QIDI's image to fall back to. A printer whose backups are gone would otherwise be stuck on a patched image. The manifests therefore keep QIDI's original bytes wherever any of the patches changed them, about 3 KB for each image, most of it the recompressed data dictionary. Putting them back into what the THR holds gives QIDI's image, and it is used only when its SHA-256 is right.

### An image that was written completely and never answers

The maintainer decided that the bootloader is the way back. It therefore has to work by software from an image that does nothing at all.

The rescue for the patched images didn't. It was built for transfers that stop partway. Once every packet is acknowledged, the journal shows the application as whole. Run in emulation against each captured bootloader with a complete image that never answers, it left an `31f8344d…` board to start that image again, and sent a `46358f30…` or `a21a3019…` board the same image again.

The installer's pending record already exists from before the first erase, and the generator, catch, and boot rescue act on it at every power-on. So the record now says enough to choose between three things, and nothing has to be armed:

- **Finish** a transfer the journal shows as partly written, as before.
- **Overwrite** with QIDI's image, only at boot, when the image was written whole and nothing read it back, when the reply to the erase never came, or when the flash had already turned back to QIDI's image. An image that did not answer once isn't written again by a rescue.
- **Keep** an image that was read back. The rescue reads it again and writes nothing, so a leftover record can't replace a good image.

The record goes from `programming` to `verified` with the readback, and is removed once Klipper is ready, or has connected to the THR and reports its new version. A Klipper that stops with an error naming the THR sends it back to `programming`. Any other failure to start leaves it `verified`. A QIDI firmware update starts Klipper itself after the boards, so there the readback, which runs through Klipper's own serial code, is the proof.

| Power is cut | The next power-on |
|---|---|
| While the THR is read | Changes nothing and removes the record |
| Just before the erase | Keeps the image the THR has, or flashes the new one |
| Between the erase and its reply | Writes QIDI's image |
| During the packets | Finishes the image |
| Between the last packet and the readback | Writes QIDI's image, and the next install or update flashes the open one |
| After the readback | Reads the THR and keeps it |

- **An erase needs proof that the bootloader stays.** An identity reply isn't that proof. In the last 1,000 ticks before it starts the application, each captured build answers identity, takes a start, erases, and then starts the application anyway. So after the reply the tool goes on asking for longer than that takes at the slowest clock. A held bootloader ignores further identity requests, and answers one with a wrong checksum with an error, which erases nothing. Only then does the tool send start. A bootloader that restarted in between answers identity again, and the wait begins again.
- **It takes a power-on.** Restarting the printer's computer doesn't restart the THR, so the installer tells the operator to turn the printer off and on.
- **An image isn't tried twice by itself.** One that was written whole and didn't answer is noted beside the backups, and installs and updates leave that board alone until a release pins another image. Otherwise every hourly update could stop the printer and ask for a power cycle.
- **`0302f39c…` is handled like the others.** It halts when a session goes quiet, so the recovery uses the transfer that never lets one go quiet. A flash interrupted there can leave the board halted until the next power-on, as with the patched image, and the maintainer accepts that.

### Input shaper calibration

QIDI's image reads the accelerometer wrong, and every image Valve Oil released reads it right, from the first one on (`max4-thr-lis2dw-fifo-v1`, `max4-thr-valve-oil-v1` and `v2`, `smart5-thr-valve-oil-v1` and `v2`). So the calibration is out of date only when the THR moves between QIDI's image and one of those. The notice is raised for that move alone, and no other move clears one that is due.

### What software can't recover

- A board whose bootloader itself is damaged. No tool here writes to it.
- A board whose power-on the catch always misses. Without a watchdog that restarts it, a board is reached only in its startup window, which is 4 s for `31f8344d…` and `0302f39c…`, 5 s for `a21a3019…`, and 10 s for `46358f30…`. The compiled catch's first request was measured 3.3 s after power-on on a Max 4 and a Smart 5, and 3.9 s on a Plus 5. A miss erases nothing and the next power-on tries again, but a Plus 5 with one of the 4 s builds has only 0.1 s to spare, and one whose bootloader clock runs 3% fast would miss every time.
- A printer whose computer doesn't start, or a THR that keeps power when the printer is turned off.
- Damage to the hardware. Recovery replaces firmware, and someone at the power switch protects the rest.

Such a board needs the THR's SWD pins (`firmware/FLASHING.md`).

### Commands

QIDI's image has 89 commands. The open image has 81 of them, with the same names and arguments, and 31 of its 34 replies. The missing ones belong to an HX711 and to an output type that no supported printer's configuration uses, on the THR or elsewhere.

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
- each of the four captured bootloaders starts it, and it then makes the same clock changes in the same order as QIDI's image and answers `identify` over serial. All four hand over the same clock source, PLL, high-driver mode, flash, and serial settings. `46358f30…` and `a21a3019…` also leave the serial interrupt enabled, and `31f8344d…` and `0302f39c…` leave the stack pointer 8 bytes higher. The image clears the interrupts and sets the stack itself, and ends with the same registers after each. Emulation can't show how long the chip's clock and power modes take to settle or how much margin its flash has;
- the clock, flash, serial, and watchdog registers, the converter, and SPI2 end up set as QIDI's image sets them, the heater pin stays an output, and `reset` resets the board;
- the load cell's configuration, zero, and readings are the same bytes, and a push either way triggers homing within 1 ms, as on QIDI's image;
- a load cell that dies, resets, reads only 0 or 1s, or reads its limit stops homing within 11 ms of the failure, while QIDI's image goes on;
- a load cell that never answers ends in `CS1237 timeout` at 150 ms with the board still answering;
- no single reading, zero, or homing start at any phase of the chip's period uses a spoiled reading, with a chip that updates as a Plus 5's does, while QIDI's image gives the values that board sent;
- a single late event, a burst of late steps, and a late event during homing run and are reported, at most once a second, and no step is lost;
- the hotend heater turns off at its limit when its updates stop, also after a late one, and a homing move whose renewals stop ends at its limit.

`scripts/check_thr_flashing.py` and `scripts/check_thr_recovery.py` run the transfer tool against captured `46358f30…`, `31f8344d…`, `0302f39c…`, and `a21a3019…` bootloaders with this image:

- Snapshot, transfer, verify, and rescue work with an image shorter than QIDI's, and refuse every other image. The bootloaders compare what they received with the length start named, so this had to be shown.
- An interrupted transfer ends in the open image or QIDI's wherever it does for the patched image.
- A power-on ends in QIDI's image from an open image changed to hang at its first instruction, fault there, reset in a loop through its watchdog, or run without ever answering serial. Each of those was first run in emulation to show that it does so.
- That holds at every measured catch time inside the build's startup window, with the bootloader's clock 8% slow to 10% fast, with power lost twice during the recovery, with a dead link, and when the recovery's process dies.
- A catch that comes too late erases nothing, and the next power-on recovers the board.
- A power-on leaves an image that was read back as it is.
- Power cut just after the board took a packet, the erase included, ends in the open image or QIDI's wherever the bootloader is caught in time.

The stock configurations of the Max 4, Plus 5, Q2, and Smart 5, without their Box sections, also load in Valve Oil's Klipper and in QIDI's Klipper against the image's data dictionary, with QIDI's compiled `air` and `cs1237` modules. The Q2 run used the Max 4's mainboard dictionary.

A Plus 5 with the `46358f30…` bootloader has been through the stock round trip, armed recovery three times, and a power cut during the recovery, which the next power-on finished. It ran `open-valve-oil.1` and `open-valve-oil.2` with Klipper connected and the accelerometer working, and `open-valve-oil.2` gave 3,000 load cell readings with none spoiled. It then homed, probed, and measured a mesh and resonances like Valve Oil's patched image, and finished a three-colour print. A Smart 5 with the `a21a3019…` bootloader ran the same image through a short pass and a 54.5 min print. No Max 4, Q2, or Q2C has run it, nor any board with the `31f8344d…` or `0302f39c…` bootloader. `tasks.md` has the results.

The homing stop for a load cell that goes quiet has only run in emulation, never on a printer. The maintainer dropped the tests with an unplugged load cell and a line disconnected during a move, along with a power cut during a transfer of the open image. QIDI's Z offset calibration hasn't been run on it either.

The emulator is not the chip. It takes interrupts between short runs of instructions, has no real bus timing or electrical behavior, and its CS1237 follows the datasheet and the exchanges QIDI's image makes.

## Risks / Trade-offs

- [The microcontroller may differ from an STM32F103 in a way emulation can't show] → QIDI's image sets up the clock, flash, serial port, and converter with the same register writes, and the hardware tests start with everything that doesn't move or heat.
- [A failed or interrupted flash leaves the THR without an application] → The same risk, tools, and recovery as the patched images.
- [The open image is written completely and never answers] → The next power-on writes QIDI's image back.
- [A real bootloader may not answer a request with a wrong checksum, which was only seen in emulation] → Recovery then erases nothing, every power-on tries again, and the docs say that such a board needs its SWD pins if none works.
- [Load cell noise that QIDI's image tolerates could end homing] → Only 12 unusable readings in a row or a reading at the chip's limit do so. QIDI's image shuts the THR down at that limit.
- [QIDI may have changed other THR code in ways its dictionary doesn't show] → Emulation compares the parts Klipper uses, and the hardware plan compares every input and output with a baseline from the patched image.

## Migration Plan

Every install and update flashes the open image to a THR that doesn't hold it, under the rules and consent of the patched images. `thr-firmware.sh restore` and an uninstall put QIDI's image back. An unfinished flash left by an earlier release ends on QIDI's image and then moves on.

## Open Questions

The maintainer has answered every question so far. These are facts only a board can give:

- The THR microcontroller's exact part number and its RAM size.
- Whether a held `a21a3019…`, `31f8344d…`, or `0302f39c…` bootloader answers a request with a wrong checksum as its code does in emulation, as `46358f30…` does on a Plus 5. None of the test printers has the last two. Shipping doesn't wait for this. A board that doesn't answer it is left as it is, with nothing erased.
- Whether the load cell's DOUT has a pull-up or pull-down on the board. The open image turns on the chip's own pull-up so that a missing load cell reads as never ready, and QIDI's turns on a pull-down.
- What the CS1237 does with DOUT and its configuration when its power dips, and how many readings after a configuration change are unsettled. The open image drops four.
- How fast the CS1237 on a printer runs, which decides whether QIDI's image can spoil a zero.
- The trigger's delay after contact and its effect on the Z position, compared with QIDI's image.
- `mcu_awake`, serial retransmits, and late event reports during homing, resonance tests, and long prints.
