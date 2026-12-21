# Valve Oil QIDI Box firmware

`max4-box-valve-oil-v5` is built from QIDI's USB Box firmware `02.03.01.21`. It fixes how the Box handles a Klipper shutdown, adds two RFID reader commands, limits how long the Box waits for an RFID reader, and keeps the Box's auto-feed from using up the Box's move queue.

## Shutdown fix

The fix changes how the USB QIDI Box handles a Klipper shutdown. In QIDI's firmware, every shutdown of the Box's processor, whether from an emergency stop, a heater safety limit, or any other Klipper MCU error, loops in QIDI's Box feeder shutdown code until the Box's watchdog restarts it. Klipper then reports `Lost communication with MCU 'mcu_boxN'` instead of the reason, and every other Box restarts the same way. With the fix, a Box that shuts down stays connected and Klipper shows the real reason, such as `Missed scheduling of next digital out event` when a Box heater goes 5 seconds without an update from Klipper.

The fix changes two instruction bytes. RS-485 Boxes have no Klipper processor and are not affected.

## RFID commands

Each USB Box has two FM17550 RFID readers, each serving two adjacent slots. QIDI's firmware can only read MIFARE Classic tags in one fixed way. The new commands let Klipper talk to any ISO14443A tag through those readers:

- `fm17550_select oid=%c` wakes the tag in the reader's field, including one QIDI's last read put to sleep, selects it, and answers `fm17550_select_return` with status (`0` no tag, `1` selected, `2` reader not responding) and the tag's ATQA, UID bytes, and SAK.
- `fm17550_transceive oid=%c data=%*s` runs one reader exchange with the selected tag. `data` is the reader command (`0x0c` Transceive or `0x0e` MIFARE login), a timeout, and up to 32 frame bytes. It answers `fm17550_transceive_return` with the reader's error flags, its Status2 register, the number of bits received, and up to 44 received bytes.

They replace QIDI's `fm17550_write_card_cb`, `fm17550_init_cb`, `fm17550_read_regs_cb`, and `fm17550_read_fifo_cb` test commands, which no QIDI software sends. QIDI's own tag read, `fm17550_read_card_cb`, stays, with the fix [below](#qidi-tag-read). The handlers are C in [`box-rfid/`](box-rfid/), compiled into the bodies of the replaced commands, so the firmware size doesn't change.

## RFID reader wait

QIDI's reader exchange waits for the FM17550 to raise one of its interrupt bits and has no time limit of its own. A reader that stops answering partway through an exchange held the Box in that loop, with USB unserviced, until its watchdog reset it, and Klipper reported `Lost communication with MCU 'mcu_boxN'`. Every exchange runs through that routine, QIDI's tag read and both new commands alike.

A limit on each exchange isn't enough. The Box reloads its watchdog in one place, once per pass of its task loop, and a pass can run several exchanges in a row. QIDI's tag read runs its authentication or block read and then its halt even when the first went unanswered. Its card poll runs a select for each of the Box's two readers, and the USB task runs every command waiting in its buffer. With 200 ms for each exchange, a reader falling silent partway through QIDI's own tag read still held the Box for about 400 ms, past the watchdog's shortest period of about 350 ms.

So the task loop records the cycle counter Klipper's timers use each time it reloads the watchdog, and every reader wait ends once 200 ms have passed since then. A wait that runs out ends as the reader's own timer does when no tag answers: error `0x20` and nothing received. Every later wait in the same pass ends at its first check, so a pass with a silent reader ends about 200 ms after the reload, however many exchanges it holds. A pass starts at most about 100 ms after the reload, when Klipper's periodic timer wakes the task loop, which leaves a reader that answers at least about 100 ms. The longest exchange Klipper asks for is about 10 ms. The task loop's read of the cycle counter after the reload and QIDI's wait each call a helper, which is C in [`box-rfid/transceive.c`](box-rfid/transceive.c) placed after `fm17550_transceive`. The recorded time is kept in 4 bytes of RAM that QIDI's firmware leaves unused.

<a id="qidi-tag-read"></a>

## QIDI's tag read

QIDI's `fm17550_read_card_cb` selects the tag, logs in to block 4 with QIDI's key, reads it, and halts the tag. It set status 1 as soon as the select succeeded and never checked the login or the read. A tag that refused the login, such as any tag that isn't a MIFARE Classic with QIDI's key, or a reader that stopped answering, left status 1 with the 16 bytes an earlier read had left in its buffer, which QIDI's host takes for the tag's filament. Before the reader wait limit the Box restarted instead.

With the fix, a failed login or read clears the data and answers status 0, as when the select fails, so QIDI's host keeps looking for a tag. A read that succeeds is unchanged. Valve Oil's tag reader answers QIDI's reads itself and sends `fm17550_read_card_cb` only when its own read raises an error. One instruction of QIDI's handler calls the check, which is C in [`box-rfid/transceive.c`](box-rfid/transceive.c).

## Auto-feed

Each USB Box feeds filament on its own when Klipper tells it the buffer wants more. That auto-feed queues its steps in the slot motor's step queue, which Klipper's slot moves use too, and Klipper doesn't know about them. QIDI's auto-feed moved on by the time it had planned, not by whether its steps had run. A feed that started behind a slot move Klipper had queued seconds ahead waited behind it. With the buffer still asking, the next feed started at once behind that one, about 118 queue slots a second, until the Box's move queue of about 3,400 slots was full. The Box then reported `Move queue overflow` and dropped Klipper's moves and its own heater updates.

With the fix, a feed starts only once the slot motor has no steps left to run. It ends, putting the slot's step clock back and switching the motor off, only once its own steps have run. A feed with the slot motor idle runs exactly as before.

Arming auto-feed again or moving it to another slot during a feed dropped the feed without putting the slot's step clock back, so Klipper's later moves of that slot ran seconds late. Both now stop the feed first and put the clock back. Stopping auto-feed while a feed's last steps ran left it armed, and the next feed started anyway. It now stops it. And a full move queue left the Box's interrupts off until its main loop turned them on again. It now leaves them as they were.

The code is C in [`box-rfid/feed.c`](box-rfid/feed.c) and [`box-rfid/rearm.c`](box-rfid/rearm.c), placed in the bodies of QIDI's `fm17550_read_fifo_cb` test command and its `sdio_set_speed` and `sdio_read_data_buffer` handlers. The Box has no SD card, and both sdio commands are gone from the data dictionary.

## Version

The firmware reports its version as `02.03.01.21-valve-oil.5`, which is QIDI's version, the project name, and a revision that goes up with each new Box firmware. You can see it in `klippy.log` (`Loaded MCU 'mcu_boxN' … (02.03.01.21-valve-oil.5 …`), in Fluidd's system information, and with `./box-firmware.sh status`. Earlier builds, `02.03.01.21-valve-oil.4` without the tag read fix, `02.03.01.21-valve-oil.3` with 200 ms for each reader exchange instead of for the task loop pass, `02.03.01.21-valve-oil.2` without the auto-feed changes, `02.03.01.21-valve-oil.1` without the reader wait limit, `02.03.01.21-tltg-shutdownfix1` with only the shutdown fix, and the development build `02.03.01.21-vo-rfid1`, are replaced by the installer and by `install`.

## Commands

Every install and update, including one run with `--yes` and each release an automatic update installs, flashes each USB Box that needs it after the rest of the install finishes, without asking. It does what `install` below does, except for the `FLASH` prompt. If it can't flash a Box safely, for example because a heater is on, it leaves that Box as it is, says why, and the install still succeeds.

The hourly update check also notices a USB Box that isn't on this firmware, such as one connected since the last install, from the version Klipper reports, without stopping anything. With automatic updates on and the printer idle, it reads that Box, which stops Klipper and the touchscreen, and flashes it in the same run. With them off, a printer warning says new firmware is waiting for it. A Box the check tried and couldn't flash isn't tried again by later checks until it reports another version; the next install tries again. A QIDI firmware update the installer runs doesn't flash Boxes: QIDI's package resets the Box list in `box.cfg`, and the next install or update check flashes them once the touchscreen has found them again.

The manifest's `targets` pin this image for the Max 4 `01.01.07.02`, the Plus 5 `01.01.02.02`, the Smart 5 `01.01.02.01`, and the Q2 `01.01.03.04`. The Box is the same on all four. The Q2's package carries QIDI's older Box firmware `02.03.01.13`, which the manifest lists as `carried` for it. That image serves no command the `02.03.01.21` image doesn't serve in the same way, and both have the same pins and build constants (see `openspec/observations/qidi-box/mcu-firmware.md`). On a Q2 the image is built from QIDI's `02.03.01.21`, taken from the backups, `~/update`, or the copy the installer bundle carries, and `restore` and `rescue` put `02.03.01.13` back. The scripts tell the printer from QIDI's firmware manifest, or without a readable one, by the firmware Valve Oil recorded when it installed. On a printer with neither, they run as on the Max 4 and restore QIDI's `02.03.01.21`.

The Box's name on USB comes from its firmware. It is `QIDI_BOX_V2_1.1.3` on `02.03.01.13` and `QIDI_BOX_V2_1.2.1` on `02.03.01.21` and this image, so a Q2 Box's `/dev/serial/by-id` path changes when it is flashed or restored. Each Box keeps its number through that, since Valve Oil tells Boxes apart by the USB serial number in the path. After flashing a Box whose path changed, the scripts write `box.cfg` with the new path before Klipper starts again. If the new path hasn't appeared within 15 seconds, the Box monitor writes it and restarts Klipper once it does.

Run these from the unpacked installer folder (`~/valve-oil`) over SSH:

```sh
./box-firmware.sh status               # read-only: each USB Box and its firmware
./box-firmware.sh install              # flash the fix to every USB Box that needs it
./box-firmware.sh install --box 1      # only Box 1 (repeat --box for more)
./box-firmware.sh restore              # put QIDI's firmware back (02.03.01.13 on the Q2)
./box-firmware.sh rescue --box 1       # recover a Box that is stuck in its bootloader
```

`install` and `restore` show each Box's firmware and what they will do, then ask you to type `FLASH`. They need an idle, ready printer with every heater target at zero. Klipper and the touchscreen stop for about four minutes per Box. Keep the printer and every Box powered on until the script finishes.

For each Box the script:

1. Reads the Box's bootloader and firmware through Klipper's connection to it, and admits them only if both match a validated build exactly. When they don't match, it reads the Box again one word at a time, which is slower, and decides from that read.
2. Saves the read-back under `~/printer_data/.vo_box_firmware_backups/`.
3. Builds the patched image from the Box's own stock firmware, or for a Box on other admitted firmware, such as a Q2 Box on `02.03.01.13`, from a verified copy of QIDI's `02.03.01.21`. It then flashes it, reads it back, and checks it matches exactly, with the bootloader unchanged.

A Box that already has the requested firmware is skipped. A Box with the earlier shutdown fix is reflashed with a new image built from QIDI's stock firmware, taken from the script's earlier backups, `~/update`, or the copy the installer bundle carries. Without one, `install` stops before changing anything. A Box is read whatever version it reports, since admission is by hash, and so is a USB Box the Box monitor left out of `box.cfg` because Klipper can't use its firmware. `status` lists that Box after the others, and once `install` flashes it, `box.cfg` lists it before Klipper starts again. A Box whose bootloader or firmware the script does not recognize is not changed: the script saves a read-only capture with a shareable `report.json`, and prints a link to a [support issue](https://github.com/thelegendtubaguy/valve-oil/issues/new?template=printer-support.yml) with the printer, its QIDI firmware, and that report filled in; the `.bin` files stay private. When the Box reports a version other than the one the printer's QIDI firmware carries, it also says so. QIDI's touchscreen app, whose firmware page would update the Box, doesn't run while Valve Oil is installed, so the Box keeps its firmware until a release supports it. `status` points a Box reporting a version no image in the manifest has to `install`. `install` and an install also copy the report to `~/printer_data/logs/vo_box_firmware_box<N>.json`, where the **Logs** of Fluidd and Valve Oil UI offer it for download, and both show a warning for that Box, with the link, until it has the Valve Oil firmware. `install` also records what it found for the update check and Valve Oil UI's **Updates** screen, as an install does: a Box it flashed is up to date, and one it can't flash is no longer listed as waiting. A new Valve Oil install is refused in that case. Update checks and automatic updates don't read that Box again until it reports another version or a release supports what the capture found, and then they flash it.

## If a flash fails

The Box's bootloader is never erased or written. If a transfer stops part way, the Box erases the start of its firmware and stays in its bootloader, waiting for a new transfer. The script then leaves Klipper and the touchscreen stopped, keeps `~/printer_data/.vo_box_firmware_pending.json`, and prints the command to run:

```sh
./box-firmware.sh rescue --box N
```

During a QIDI firmware update, rescue can run once the update has stopped with that failure; then run `./install.sh` to finish the update.

Rescue waits for the Box's bootloader, flashes QIDI's firmware for the printer (`02.03.01.13` on the Q2, `02.03.01.21` on the others) from the backup or from `~/update`, verifies it, and starts the services again. If the Box is not already waiting, turn that Box off and on again when the script asks. Until the pending record is cleared, the installer refuses other operations.

Rescue flashes only with a backup of a validated bootloader. If every backup of that Box is from a bootloader the script doesn't recognize, rescue changes nothing. If a pending record exists and the Box is still running its firmware, rescue starts Klipper and the touchscreen again and clears the record.

[Uninstall](../docs/install.md#uninstall) runs `./box-firmware.sh restore` first for each Box on Valve Oil's firmware. `restore.sh` does not change Box firmware. A Box restored with `./box-firmware.sh restore` while Valve Oil stays installed stays on QIDI's firmware through installs and update checks until the next Valve Oil release is installed, which flashes it again, or until `./box-firmware.sh install` runs for it.

## Checks for developers

The scripts run the transfer tool, `scripts/flash_box_firmware.py`, with `transfer --firmware <version>`, the printer's target QIDI firmware, so the tool refuses any image other than the one the manifest pins for it, QIDI's stock image, or the image the manifest lists as carried for that firmware. It never programs a carried image without `--firmware`.

The installer bundle carries QIDI's `02.03.01.21` application as `firmware/qidi/box-02.03.01.21.bin`. `scripts/build_installer_bundle.py` reads it from the restore set in `installer/package.yaml` that pins it, the same copy the USB drive image carries, and checks it against the manifest's size and SHA-256.

`scripts/generate_box_firmware_manifest.py` rebuilds [`max4-box-valve-oil-v5.json`](max4-box-valve-oil-v5.json) from QIDI's stock image and the sources in `box-rfid/`. It needs `clang` with the Thumb target and the `zopfli` Python package; `--check` compares instead of writing. Installs use only the manifest.

`scripts/check_box_firmware.py` checks the patch against QIDI's stock image, including the data dictionary the Box serves to Klipper, which it runs in emulation. It also runs the RFID handlers in emulation, with QIDI's reader routines replaced by a model of an NTAG tag, a MIFARE Classic tag, no tag, and a reader that doesn't respond. And it runs QIDI's tag read, its card poll, and the new commands, with QIDI's reader routines, against FM17550 readers modelled at register level. While the reader answers, each must send the same frames and replies as stock, or as the patched image without its wait limit for the new commands, also when the pass starts 100 ms after the watchdog reload. With a reader that stops answering at any frame, the image without the limit must still be waiting when the watchdog would fire, and the patched image must return within 200 ms of the reload. A pass running both readers' card polls, QIDI's tag read on each, and the new commands, with both readers silent, must end within about 205 ms. It also checks that the task loop records the reload's time and that nothing in QIDI's image uses that RAM. After a good read, QIDI's tag read of a tag that refuses the login must answer status 1 with the earlier tag's data on stock and status 0 with cleared data patched, and a reader silent from the login or the read must leave stock waiting and answer status 0 patched. It runs QIDI's auto-feed from both images, with their command handlers and timers, on a slot motor set up as QIDI's host sets it up. A feed with the slot motor idle must send the same messages at the same clocks. Behind a step Klipper queued seconds ahead, stock must pile up feeds and patched must wait. Arming auto-feed again during a feed must put the slot's clock back. Stopping it while a feed's last steps run must leave it off. And a full move queue must leave interrupts as they were. Install `firmware/check-requirements.txt` first.

With `--carried-image`, it checks a carried image against the stock image. The image must match its manifest entry, and its data dictionary must report the entry's `reports` version. Its build constants and pin and bus lists must equal the stock image's, and the stock image must serve every command and response it serves, in the same format. `scripts/check_firmware.py` passes it the Q2's `02.03.01.13`, read from the Q2's restore set.

```sh
python3 scripts/check_box_firmware.py --stock-image QD_MAX4_BOX_02.03.01.21_20260124.bin \
  [--carried-image QD_Q2_BOX_02.03.01.13_20251127.bin] [--bootloader-backup bootloader.bin [--ram-dump ram.bin]]
```

With a captured bootloader, it runs the transfer tool against that bootloader's own code: stock and patched transfers, lost acknowledgements, an unacknowledged first packet, a non-erasing identity probe, and a bootloader already waiting. With a RAM dump read from a configured Box, it runs the firmware's shutdown handlers: stock must re-enter shutdown, the patched image must report the original reason. No bootloader or RAM binary is shipped in the repository.
