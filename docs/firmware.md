# Board firmware

[← Back to the README](../README.md)

Valve Oil puts its own firmware on the printer's boards, with fixes for QIDI's: the toolhead board (THR) on every printer, the mainboard on the Max 4, and each USB QIDI Box. Every install and update, automatic ones included, flashes each board that doesn't have it yet, without asking. A board that already has it is left alone.

| Board | QIDI Max 4 | QIDI Plus 5 | QIDI Smart 5 | QIDI Q2 |
|---|---|---|---|---|
| Toolhead board (THR) | [Valve Oil's](#toolhead-board-firmware), `open-valve-oil.4` | [Valve Oil's](#toolhead-board-firmware), `open-valve-oil.4` | [Valve Oil's](#toolhead-board-firmware), `open-valve-oil.4` | [Valve Oil's](#toolhead-board-firmware), `open-valve-oil.4` |
| Mainboard | [Valve Oil's](#mainboard-closed-loop-reply-fix), `02.01.01.12-valve-oil.1` | QIDI's, `02.01.01.12` | QIDI's, `02.01.01.110`, [left alone](#mainboard-closed-loop-reply-fix) | QIDI's, `02.01.01.09`, [left alone](#mainboard-closed-loop-reply-fix) |
| USB QIDI Box | [Valve Oil's](#qidi-box-firmware), `02.03.01.21-valve-oil.5` | [Valve Oil's](#qidi-box-firmware), `02.03.01.21-valve-oil.5` | [Valve Oil's](#qidi-box-firmware), `02.03.01.21-valve-oil.5` | [Valve Oil's](#qidi-box-firmware), `02.03.01.21-valve-oil.5` |
| Closed-loop X/Y motor drivers | [QIDI's, updated with a QIDI firmware update](#closed-loop-motor-drivers) | none | none | none |

The versions are what each board reports in Fluidd and `klippy.log`. Valve Oil's mainboard and Box firmware have QIDI's version followed by `-valve-oil.` and a revision number that goes up with each new build. Its toolhead board firmware is the same on every printer, and has `open` in place of QIDI's version.

## How boards are flashed

Each board is flashed only while the printer is idle with every heater target at zero. Klipper and the touchscreen stop for about a minute while it happens. **Keep the printer and every Box powered on until it finishes.** Closing the SSH session or pressing Ctrl-C doesn't stop it.

Valve Oil flashes only bootloaders and firmware it recognizes. It keeps a copy of QIDI's firmware under `~/printer_data/` first, and reads the result back to check it. A board it can't flash safely, for example because a heater is on, keeps its firmware. The install still finishes, says why, and the next install tries again.

The THR and mainboard firmware are built for the newest QIDI firmware Valve Oil supports. On an older QIDI firmware, they're flashed once Valve Oil has [updated the QIDI firmware](install.md#qidi-firmware-updates). USB Boxes are flashed on any supported firmware.

A board whose bootloader or firmware Valve Oil doesn't recognize is never flashed. On a new install that stops the install; on an update it gets a printer warning with a prefilled support issue. See [Boards Valve Oil doesn't support yet](install.md#boards-valve-oil-doesnt-support-yet).

[Uninstalling](install.md#uninstall) Valve Oil puts QIDI's firmware back on each board. To put it back on one board while Valve Oil stays installed, use that board's `restore` below.

<a id="toolhead-accelerometer-fix"></a>

## Toolhead board firmware

Valve Oil's toolhead board (THR) firmware is built from Klipper's source, and every printer gets the same one. It replaces QIDI's, and works with QIDI's Klipper too.

- **The accelerometer reads correctly.** QIDI's THR firmware reads it wrong on every supported printer, which affects input shaper calibration.
- **Z homing stops when the load cell under the nozzle stops giving usable readings.** Klipper reports `WEIGHT sensor error`. QIDI's firmware goes on moving toward the bed.
- **A load cell that doesn't answer can't hang the board.** Klipper shuts down with `CS1237 timeout`. QIDI's firmware hangs until the THR resets itself and Klipper loses it.
- **The Smart 5's nozzle temperature reads steadily.** Electrical noise on the toolhead board makes about one reading in 100 wrong by 1 to 6 °C with QIDI's firmware, which also makes the heater's power jump. Valve Oil's filters out nearly all of them.
- **Commands that reach the board late are shown.** The console says so, such as `THR ran 3 timed events late, by up to 4.2 ms, and carried on.`

> [!IMPORTANT]
> **After Valve Oil's THR firmware replaces QIDI's, run input shaper calibration before bed leveling or printing.** Moving from one of Valve Oil's to a newer one doesn't need it. Your saved calibration stays in use, but it was measured with QIDI's firmware. Valve Oil UI shows the warning `Run input shaper calibration again.` until a new calibration is saved. Use [Tune → Full calibration](valve-oil-ui.md) in Valve Oil UI or [Settings → Calibration](vo-screen.md#full-calibration) on the VO screen. Each runs input shaper first, then a full bed mesh, and ends with the print Z offset check. QIDI's own combined calibration page runs bed leveling first; do not use it as the first step after a THR flash. After QIDI's THR firmware is put back, the same applies the other way.

**If your board isn't supported:** see [Boards Valve Oil doesn't support yet](install.md#boards-valve-oil-doesnt-support-yet).

To check or change the THR's firmware yourself, run these over SSH from the installer folder:

```sh
cd ~/valve-oil
./thr-firmware.sh status    # which firmware the THR runs
./thr-firmware.sh install   # flash Valve Oil's THR firmware
./thr-firmware.sh restore   # put QIDI's stock THR firmware back
```

`install` and `restore` ask you to type `FLASH`, and need an idle printer with every heater target at zero. `restore` also runs while Klipper is stopped with an error, such as `mcu 'THR': Unable to connect`, as long as the THR answers it, and after an uninstall that couldn't put QIDI's firmware back. After a restore, the next install, or the next update check with automatic updates on, flashes Valve Oil's THR firmware again. If it says that it needs QIDI's THR firmware, see [Restore the stock THR firmware](../firmware/README.md#restore-the-stock-thr-firmware).

### If a THR flash is interrupted

Valve Oil finishes a THR flash that something interrupts, such as the installer being stopped, the SSH session closing, or the printer losing power.

- While the installer is still running, it finishes the flash before it goes on.
- Otherwise, turn the printer off with its power switch, wait 10 seconds, and turn it on again. Valve Oil finishes the flash before Klipper and the touchscreen start. `./install.sh` and `./thr-firmware.sh install` or `restore` finish it too. Until then, Klipper can't reach the THR, and the installer's other commands stop with `A THR firmware flash didn't finish`.
- If Valve Oil's firmware can't be put on, or the power went off just as it was finished, the THR gets QIDI's firmware back. The printer works on it. Fluidd, Valve Oil UI, and the VO screen show that the THR is waiting for its firmware, and the next install or update tries again.
- **If the THR doesn't answer with its new firmware,** the installer says to turn the printer off, wait 10 seconds, and turn it on again. That puts QIDI's firmware back. Restarting only the printer's computer doesn't. Installs and updates then leave that THR on QIDI's firmware and say why, until a release with a newer THR firmware. To try the same one again, run `./thr-firmware.sh install`.
- **If the THR still doesn't answer after that,** turn the printer off and on again. Every start tries once more, and the printer can't print until one works. A THR that never answers needs a programmer on its SWD pins. [Report it](troubleshooting.md#reporting-a-problem) first.

**Keep the printer powered on while the THR is flashed.** It takes a few seconds, once for each new THR firmware. On most printers, Valve Oil finishes the flash after a power cut. Some THR bootloaders only listen for a few seconds after power-on, and on those a power cut at the wrong moment can leave the THR needing a programmer on its SWD pins. Which bootloaders do what is in [THR-only operations](../firmware/FLASHING.md).

<a id="qidi-box-shutdown-fix"></a>

## QIDI Box firmware

QIDI's USB Box firmware turns every Klipper shutdown of the Box, such as an emergency stop or a heater safety limit, into a restart. Klipper then reports `Lost communication with MCU 'mcu_boxN'` instead of the reason, and every other Box drops too. The Valve Oil Box firmware keeps the Box connected, so Klipper shows what actually happened.

It also keeps a Box running when one of its spool tag readers stops answering partway through reading or writing a tag. QIDI's firmware waited for that reader until the Box restarted, which Klipper reports the same way. Valve Oil's gives up on the reader within 200 ms, however many exchanges with the tag the read needs, as when no tag answers.

It also keeps the Box's own filament feeding from filling the Box's move queue. QIDI's firmware could keep starting feeds while a slot motor was still busy with an earlier move, until the Box reported `Move queue overflow` and dropped Klipper's moves and its heater updates. Valve Oil's starts a feed only once the slot motor is free.

It also lets the Box [read Anycubic, Elegoo, Bambu Lab, Creality, TigerTag, OpenTag3D, OpenSpool, and Snapmaker spool tags](qidi-box.md#spool-tags) and [write spool tags](qidi-box.md#writing-spool-tags). QIDI's own spool tags read as before.

**When it's flashed:** after the rest of each install and update. A USB Box connected later is picked up by the next update check. With [automatic updates](install.md#automatic-updates) on, the check flashes it while the printer is idle. With them off, a printer warning says to run the installer. RS-485 Boxes have no firmware to flash.

A Box whose bootloader or firmware isn't supported yet is left as it is. Fluidd and Valve Oil UI show the warning `Box N can't get the Valve Oil Box firmware yet.` with a link to a prefilled [support issue](https://github.com/thelegendtubaguy/valve-oil/issues/new?template=printer-support.yml). Open it, so a release can support that Box. Attach `vo_box_firmware_box<N>.json` from **Logs** if the form says the report was too long for the link. A Box can ship with its board maker's firmware, such as `KLP_MCU_MKS_V1_1.1.1`, which QIDI's touchscreen firmware page would replace. That page is part of QIDI's touchscreen app, which doesn't run while Valve Oil is installed, so the Box keeps its firmware until a release supports it. A Box whose firmware Klipper can't use is also [left out of Klipper](qidi-box.md#connecting-disconnecting-and-moving-boxes) until then, so the printer still starts with your other Boxes.

To check or change a Box's firmware yourself, run these over SSH from the installer folder:

```sh
cd ~/valve-oil
./box-firmware.sh status    # which firmware each Box runs
./box-firmware.sh install   # flash it to every USB Box (or --box N)
./box-firmware.sh restore   # put QIDI's stock Box firmware back
```

`install` and `restore` ask you to type `FLASH`. A Box you put back on QIDI's firmware with `restore` stays on it through installs and update checks until you install the next Valve Oil release, or until you run `./box-firmware.sh install` for it.

**On the Q2,** whose QIDI firmware `01.01.03.04` carries QIDI's older Box firmware `02.03.01.13`, the Boxes get the same Valve Oil Box firmware as on the other printers, built from QIDI's newer `02.03.01.21`, which the installer brings along. `./box-firmware.sh restore` puts `02.03.01.13` back. Each Box keeps its number and slots, although its USB name changes with its firmware.

**If a flash fails:** see [Valve Oil QIDI Box firmware](../firmware/BOX_FIRMWARE.md).

## Mainboard closed-loop reply fix

On the Max 4, the mainboard passes Klipper the answers from the closed-loop X and Y motor drivers. QIDI's mainboard firmware delays most of those answers by about 70 ms. Valve Oil's passes them on straight away, about ten times faster. The [X/Y step-loss monitor](tools.md#xy-step-loss-monitor) and QIDI's own motor checks work with either. Homing takes as long as before.

**When it's flashed:** on the Max 4, by every install and update. On an older QIDI firmware, it's flashed after Valve Oil has [updated the QIDI firmware](install.md#qidi-firmware-updates).

**On the Plus 5,** whose motors aren't closed-loop, the mainboard keeps QIDI's firmware. Valve Oil flashes QIDI's image only if a QIDI firmware it delivers changes the mainboard's version.

**On the Smart 5,** the mainboard is a different chip with no closed-loop drivers. Valve Oil neither reads nor flashes it, and `./mainboard-firmware.sh` stops without touching it.

**On the Q2,** whose X and Y motors aren't closed-loop, Valve Oil neither reads nor flashes the mainboard, which keeps QIDI's `02.01.01.09`, and `./mainboard-firmware.sh` stops without touching it.

To check or change the mainboard's firmware yourself, run these over SSH from the installer folder:

```sh
cd ~/valve-oil
./mainboard-firmware.sh status    # which firmware the mainboard runs
./mainboard-firmware.sh install   # flash Valve Oil's firmware (QIDI's on the Plus 5)
./mainboard-firmware.sh restore   # put QIDI's stock mainboard firmware back
```

The script asks you to type `FLASH`. After `restore` on the Max 4, the next install, or the next update check with automatic updates on, flashes Valve Oil's mainboard firmware again.

**If a flash fails:** see [Mainboard firmware](../firmware/MAINBOARD_FIRMWARE.md).

## Closed-loop motor drivers

The Max 4's closed-loop X and Y motor drivers have their own firmware. Valve Oil has no build of its own for them. When a [QIDI firmware update](install.md#qidi-firmware-updates) changes their version, Valve Oil updates them with QIDI's driver firmware from that package, as QIDI's update does. It does them first, one at a time, about a minute each, and turns the X and Y motors off, so home the printer afterwards.

- **A driver is updated only when it reports exactly what Valve Oil expects.** If either driver reports anything else, neither is touched and the rest of the update goes ahead. The update's result and the **Valve Oil** section in Fluidd and Valve Oil UI name the driver, with a **Report this board** link. Open it if they should have been updated.
- **A driver that doesn't take its firmware after three tries stops the update** before QIDI's package is installed. See [The closed-loop motor driver update failed](troubleshooting.md#the-closed-loop-motor-driver-update-failed).
- **Keep the printer powered on.** If the power goes off during a driver update, the update tries that driver again when the printer starts.
