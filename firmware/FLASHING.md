# THR-only operations

`scripts/flash_thr_firmware.py` operates only on `/dev/ttyS4`, using a known THR application and an admitted bootloader profile. `--manifest` names the THR manifest in `firmware/` for the printer's THR image: `thr-02.02.01.08.json` (the default) for the Max 4, Plus 5, and Q2, `thr-02.02.01.09.json` for the Smart 5. Pass it to every operation on a Smart 5; the installer always passes the printer's. It does not manage services, change printer configuration, run motion or heater commands, or update other boards. Run hardware operations on the printer with its existing `/home/qidi/klippy-env/bin/python`; retain the repository layout so the script can read its firmware manifest.

**Erase only through `transfer --recover-to-stock`, or the installer, which uses it.** What a bootloader does when a transfer stops partway, and how long it listens after power-on, differs between builds (see [Interrupted transfers](#interrupted-transfers)); with the board's power cut partway, only the `46358f30…` build can still be reached by software. Stock-image and bootloader backups do not by themselves establish physical recovery access.

## Installer

Every install and update, including `--yes` installs, automatic updates, and the QIDI firmware update the installer runs, brings the THR to the image pinned for the printer's target QIDI firmware (`targets` in the [THR manifests](README.md#the-manifests)), without a question. `--flash-thr-fifo` is accepted and ignored. On an older QIDI firmware the THR is left unchanged until the printer runs the target firmware. After a THR moved between QIDI's image and one of Valve Oil's, rerun input shaper calibration before bed leveling or printing; the installer keeps the saved calibration, does not run calibration, and raises a printer warning until a new calibration is saved. A move from one of Valve Oil's images to another raises none, and leaves one that is already due. `--dry-run` reports the proposed THR work without UART access or service changes.

The installer reads the actual application and bootloader before deciding whether to program. A new installation reads every board first and is refused, before any change, when the THR bootloader or application is not admitted. A THR that already holds the pinned image is verified without resetting or reflashing it. Otherwise the installer preserves recovery files, transfers the bundle's image, checked against its pinned SHA-256, and verifies complete readback. The transfer's stock backup is QIDI's image. When the THR holds one of Valve Oil's earlier images, it comes from the THR firmware backups or `~/update`, or is rebuilt from the readback ([the manifests](README.md#the-manifests)), and is kept with the readback bootloader in the run's `stock/` folder. Every transfer runs in recovery mode with a journal (`progress.json`); a bootloader without validated recovery timing is never erased. If the transfer falls back to the stock application, the installer verifies the stock readback, restores previous services without a firmware blocker, and reports that Valve Oil's THR firmware was not applied. Private evidence stays under `~/printer_data/.vo_thr_firmware_backups/`; configuration restore does not revert MCU firmware, and [uninstall](../docs/install.md#uninstall) restores QIDI's THR firmware before anything else. On an existing installation, an unrecognized bootloader is captured without reset or programming, then previously active services are restored and readiness is checked. It does not leave a firmware blocker or invalidate the configuration install; the THR and mainboard keep their firmware, and a printer warning links to a prefilled support issue. Attach only the capture's `report.json` to a GitHub issue; keep the flash binaries private.

Once the installer has stopped services for THR work, the terminal's hangup and Ctrl-C no longer stop it, and the transfer tool ignores both from the reset to the end of the transfer.

From before the first erase until Klipper has connected to the new image, `~/printer_data/.vo_thr_firmware_pending.json` records the run's recovery directory, the previous service states, the phase, and what a rescue needs: the image, the stock backup, the journal, the image the THR held, and the target firmware. The installer also installs and enables `vo-thr-firmware.service` before the first erase. Until the record is settled, every other installer operation finishes it first or stops at it. Do not use the configuration recovery-sentinel command to bypass it.

What the record's rescue does depends on what is known (`rescue_plan` in `scripts/flash_thr_firmware.py`):

| What is known | In the same start of the printer | At a power-on |
|---|---|---|
| The flash was stopped while it read the THR (phase `stopping_services`) | Starts the services it stopped, and removes the record | Removes the record |
| Nothing was erased, or the image is partly written | Finishes the image, or falls back to QIDI's | The same |
| The erase was requested and its reply never came | The same | Writes QIDI's image |
| The image was written whole and not read back | Reads it, or asks for a power cycle | Writes QIDI's image |
| The image was read back (phase `verified`) | Reads it and writes nothing | Reads it and writes nothing |
| The record is a restore's, or an earlier release's | Finishes QIDI's image | Finishes QIDI's image, or writes it over the other |

- When a transfer fails, or its readback doesn't verify, the installer runs the rescue at once. When the installer itself is stopped, the printer restarts, or power is lost, the unit runs it at the next boot, before Klipper and the touchscreen start, and the next install or update runs it first if the record is still there.
- An image that was written whole and doesn't answer can only be reached from its bootloader, which restarts with the board's power and not with the printer's computer. The installer then says to turn the printer off and on, and the power-on puts QIDI's image back. The image's SHA-256 is kept in `~/printer_data/.vo_thr_firmware_backups/unanswered.json`, and installs and updates don't write it to that board again. `./thr-firmware.sh install` does, and a later success clears the note.
- After the readback, the installer starts Klipper. The record goes once Klipper is ready, or has connected to the THR on its new image and stopped for another reason. When Klipper can't connect to the THR, the image counts as not answering. When Klipper doesn't start for any other reason, the record stays `verified`, and the next start or install reads the THR and settles it without writing.
- If a `verified` THR doesn't answer that read, the record goes back to `programming`, and the next power-on writes QIDI's image.
- A power cut between the last packet and the readback puts QIDI's image back too, since nothing then shows whether the image answers. The THR waits for its firmware, and the next install or update flashes it.
- A record from a release before the rescue existed has nothing to finish it with; recover such a board by hand as below.

## Ownership and backups

Before contacting the printer, query its print state. Stop if the state is unavailable or indicates an active or paused print. After confirming idle, check Klipper readiness and all heater targets, including the chamber heater; all targets must be zero.

Record which services are active. Stop Valve Oil's update timer, the touchscreen app, and Klipper before opening the UART. The touchscreen app is `vo-screen.service` while Valve Oil is installed, and QIDI's `qidi-client.service` otherwise:

```bash
sudo systemctl stop vo-auto-update.timer  # tltg-optimized-auto-update.timer before 26.11.22.3
sudo systemctl stop vo-screen.service  # qidi-client.service without Valve Oil
sudo systemctl stop klipper.service
```

The tool refuses UART access unless they're all inactive, `qidi-client.service` included. `--printer-idle-confirmed` is an operator assertion of the preceding checks, not an API check by the tool. Keep the printer attended and do not start a job during these operations.

From the repository root on the printer, create a new backup directory:

```bash
/home/qidi/klippy-env/bin/python scripts/flash_thr_firmware.py snapshot \
  --output-dir dist/thr-before --printer-idle-confirmed
```

Snapshot reads the bootloader and complete 35,056-byte application through the installed Klipper transport, several words at a time. When the bootloader or application it reads isn't one Valve Oil admits, it reads the THR again one word at a time and reports what that read found, which takes up to about a minute and a half more. It does not reset or write the MCU. Copy the directory to a separate computer before proceeding. The stock recovery directory must contain:

- `bootloader.bin`: 32,768 bytes, SHA-256 `46358f306156edbdee1822dcca17206f78241b01a7e96587215860c4b0d34fc6`, `31f8344db7b091df5429960bc9cd06065e2188c3b8092e43fb65eb3f2833723c`, or `0302f39c204e13a63fdc5c917085afee1f1b5354467c23f8ae2b9eca0dade3f0` (Max 4 and Plus 5; one Q2 measured had `31f8344d…`), or `a21a3019004a4a3e50ec2e07882b8b39b7ff028161e692e83191144c14da7342` (Smart 5).
- `application.bin`: stock THR SHA-256 `1d34b4b0142f2a2047f08c2fae59d827bcee0adbd1563b4bd1de311dff8b2d62` (`02.02.01.08`, 35,056 bytes) or `4bcc5dea3fec9d114dc444c0b9b24933eca901adf0051932a9c5b6afca144b54` (Smart 5 `02.02.01.09`, 35,072 bytes).
- `snapshot.json`: the captured hashes.

The snapshot command also accepts Valve Oil's images for post-transfer readback. Erasing operations admit only the exact validated bootloader hashes above, not identity replies alone.

Snapshot of an unrecognized bootloader saves `bootloader.bin`, `application.bin`, the complete `application-region.bin`, and a shareable `report.json`, then exits with status `3`. Files have mode `0600`; the summary contains hashes, per-page bootloader hashes, Klipper build information, and non-unique MCU ID registers, but no flash binaries or unique-device-ID reads. No reset, erase, or programming command is sent. The manual tool does not restore services; restore the recorded active services and confirm readiness after this no-change outcome. Unknown application bytes never authorize a transfer. Keep private backups out of Git.

## Non-erasing bootloader probe

With services still stopped and the stock backup preserved:

```bash
/home/qidi/klippy-env/bin/python scripts/flash_thr_firmware.py probe \
  --backup-dir dist/thr-before --reset --printer-idle-confirmed
```

`--reset` first reads and admits the installed application and bootloader, then sends only the THR application's `reset` command. Probe sends the basic identity request at 115,200 baud; it does not send the erasing start command or any firmware data. The expected response payload is `01020102` (model `02`, bootloader `1.2`) for the `46358f30…` build, `0102` for the `31f8344d…` and `0302f39c…` builds, and `01020103` (bootloader `1.3`) for the Smart 5's `a21a3019…` build. The `a21a3019…` build is the `46358f30…` code with one more call at startup, which sends that identity reply once without being asked; the tool accepts a reply only by its kind and payload, so the extra frame can't stand in for a start, data, or end acknowledgement.

After a successful probe, allow at least twelve seconds for the bootloader to return to the application. Take another snapshot in a new directory and verify it against the stock image to establish unchanged flash bytes. Do not resume normal service if the application does not return.

## Confirmed transfer and readback

Only after verifying non-erasing entry, application return, and independent recovery access, transfer an admitted image:

```bash
/home/qidi/klippy-env/bin/python scripts/flash_thr_firmware.py transfer \
  --image firmware/thr-open/open-valve-oil.4.bin \
  --backup-dir dist/thr-before --reset \
  --printer-idle-confirmed --confirm-write
```

Add `--firmware <version>`, the printer's target QIDI firmware, to have `transfer` refuse any image other than the one the manifest pins for that firmware or QIDI's stock image; the installer always passes it.

The start command erases the entire application region `0x08008000`–`0x0801ffff`, including bytes beyond the supplied image. The bootloader region is not an update target. The tool transfers only the pinned image and QIDI's stock image and validates acknowledgements against each packet's index and byte count. It stops rather than blindly retrying an ambiguous packet-zero acknowledgement: every admitted bootloader writes data at a running position, so packet zero sent again is written after itself, while any later packet sent again is skipped.

A successful transfer reports `transfer_acknowledged: true` and `verified: false`. After allowing the application to return, take and verify a complete readback:

```bash
/home/qidi/klippy-env/bin/python scripts/flash_thr_firmware.py snapshot \
  --output-dir dist/thr-after --printer-idle-confirmed
/home/qidi/klippy-env/bin/python scripts/flash_thr_firmware.py verify \
  --image firmware/thr-open/open-valve-oil.4.bin \
  --backup-dir dist/thr-after --original-backup-dir dist/thr-before
```

Verification is offline and requires the selected application bytes and an admitted bootloader. `--original-backup-dir` additionally compares the bootloader byte-for-byte with its pre-transfer backup; the installer always makes this comparison. Bytes beyond the application image are not installation evidence: different bootloaders can leave different final-packet padding. The version string the THR reports is not installation evidence.

Add `--recover-to-stock` to `transfer`, and `--progress <file>` for a journal a rescue can resume from. On a failed exchange the tool then resumes the requested image when the failed packet can be sent again; otherwise it lets the bootloader's session expire and programs the backup's stock application only after a new session is confirmed, except on the `0302f39c…` build (below). It stops with status `1` rather than send start into a session that may still hold data. Exit status `0` means the requested image was acknowledged, `4` that the stock fallback was programmed instead, `5` that every data packet was acknowledged but end was not, and `1` that recovery failed and the board state is unknown. Every status still needs the twelve-second wait, a snapshot, and `verify` against the image it names. The installer uses this mode for every build and treats status `4` as an unchanged board. Recovery mode is refused for a bootloader without validated timing. Its recovery paths run in emulation (`scripts/check_thr_recovery.py`). On a Max 4 with the `46358f30…` build they have also run on hardware, with a patched image: a transfer whose process was killed partway was resumed by the installer's rescue; transfers stopped partway by an immediate SoC reboot were finished by `vo-thr-firmware.service` at boot, before Klipper started; and a session left with a cut-off packet and a journal one packet behind was waited out and transferred again. On a Plus 5 with the same build, power was cut while QIDI's image was being written over another, and the next power-on finished it.

The journal records the image being written and the data packet about to be sent; each change reaches storage, its rename included, before that packet is sent, so after any crash the board holds the journal's packet or the one before it. Any other packet would be wrong to resume from: `46358f30…` and `a21a3019…` reject a packet older than the last, but `31f8344d…` and `0302f39c…` write it at the running position. Beside it, `progress.json.sent` records when the board last heard from the transfer, by boot, at most every half second and never synced, since only a rescue in the same boot uses it.

## Interrupted transfers

When a data session goes quiet for 10,000 bootloader ticks (about ten seconds), every admitted bootloader erases the first application page. Then:

- `46358f30…` and `a21a3019…` stay in the bootloader until power is lost, answering identity and start, so the stock image or the requested one can be sent again at any time;
- `31f8344d…` resets into its startup window and stays only for an identity and start that arrive in the first four seconds;
- `0302f39c…`, `31f8344d…` with one byte different, faults in its reset code and stays halted until power is lost. For this build, transfers never let a session go quiet: a session is kept open with identity requests, which a session neither answers nor writes, and a packet-zero acknowledgement that never arrives ends the transfer with the board state unknown, since nothing then tells whether packet zero was written.

After power-on, a bootloader stays only for an identity and start that arrive within its startup window: ten seconds for `46358f30…`, five for `a21a3019…`, and four for `31f8344d…` and `0302f39c…`; otherwise it jumps to whatever the application region holds. A data packet outside a session is ignored, and so is start without an identity.

`rescue` finishes a transfer another process started:

```bash
/home/qidi/klippy-env/bin/python scripts/flash_thr_firmware.py rescue \
  --image patched-thr.bin --backup-dir dist/thr-before --progress progress.json \
  --output-dir dist/thr-rescue --printer-idle-confirmed
```

With a journal from this boot, it resumes a session that is still open from the journal's packet, unless that is packet zero, or waits the session out and takes the bootloader's next session. Otherwise it sends identity first: a `46358f30…` or `a21a3019…` board that answers gets start only while its startup window must still be open (from the time since boot, allowing 2.5 s from power-on to the kernel's start; a Max 4's THR powers up 1.4 s ahead of it), or once any window must have ended, when only a board waiting after a quiet session answers. A `31f8344d…` or `0302f39c…` board that answers is left to jump. With no bootloader answering, a running application is read as it is; with none, it waits out any session and tries again, except on the `0302f39c…` build. After a transfer it waits twelve seconds and reads the board back into `--output-dir`. Exit status `0` means the board verifiably holds the requested image, `4` another admitted image, such as QIDI's stock image, and `1` that the board state is unknown. `--record <pending record>` takes the image, backup, journal, manifest, and firmware from the installer's record and writes the outcome to `rescue-result.json` in its recovery directory; that is how the installer and `vo-thr-firmware.service` run it.

At boot, a root-owned systemd generator, `/etc/systemd/system-generators/vo-thr-catch`, starts a catch before any unit: `/usr/local/lib/vo_thr_catch --early`, which the installer compiles on the printer with its own `gcc` from `installer/system/vo_thr_catch.c` before the first erase, or, where that can't be built, `/usr/local/lib/vo_thr_catch.py --early` (from `installer/system/vo_thr_catch.py`, Python's standard library only), which does the same about 0.4 s later. After a power cut, the compiled catch's first identity request went out about 3.3 s after power-on on a Max 4 and a Smart 5 (1.8 to 1.95 s after the kernel started) and 3.9 s after it on a Plus 5, whose kernel starts later; the Python catch's went out about 0.5 s later on each (3.7, 3.8, and 4.5 s after power-on). The installed build reports the SHA-256 of its source (`--check`); the installer rebuilds it when the bundle's source differs and removes it when a build fails, so the generator never starts a catch built from other source. The generator acts only while the pending record exists, only in a boot's first 30 seconds, and once per boot, since systemd also runs generators at every `daemon-reload`, when Klipper may own the port. The catch gives `/dev/ttyS4` the `dialout` group udev gives it later, sends identity requests for up to 1.5 seconds, and records any reply and when it came in `/run/vo-thr-catch.json`; a bootloader that answered is held with an identity request every two seconds until `vo-thr-firmware.service` stops the catch and runs the THR tool. It sends nothing else. Without the generator's catch, the unit catches by itself. A packet that reaches a bootloader inside its startup window keeps it there for as long as identity requests follow, in every admitted build. `rescue --at-boot` then treats that reply as its own. When the journal shows the application erased and not yet whole again (a start acknowledged, not every data packet), any build that answered gets start, since a bootloader that isn't resident jumps into the erased application either way; otherwise only a `46358f30…` or `a21a3019…` board does, and only if the reply came while its startup window must still have been open. `--at-boot` asks systemd nothing, since the unit is ordered before every service that could open the port.

What software can't recover: a board whose power is lost after its application was erased, when the catch's first identity request doesn't reach it inside its startup window (four seconds after power-on for `31f8344d…` and `0302f39c…`, five for `a21a3019…`, ten for `46358f30…`); a `0302f39c…` board whose session went quiet or whose packet-zero acknowledgement was lost; and a `31f8344d…` board whose transfer stopped and wasn't resumed or caught in its next startup window. Such a board needs the THR's SWD pins.

## Writing over an image that never answers

`rescue --mode overwrite` writes QIDI's image over whatever the THR holds, and `--mode keep` only reads it. `--record` picks the mode from the installer's record, as in the table above.

- It works only through a power-on, or while a watchdog keeps restarting the board. Restarting the printer's computer alone doesn't restart the THR.
- It sends start only once the bootloader is proved to stay. In the last second before a bootloader starts the application, it answers identity, takes a start, erases, and leaves anyway. So the tool repeats the identity request for longer than that, which a held bootloader ignores, and sends one with a wrong CRC, which it answers with an error (`a5fe000101630e`).
- A power-on whose catch comes too late, or a bootloader that doesn't answer the wrong CRC, erases nothing. The record stays, and the next power-on tries again. Klipper can't start with a THR that doesn't answer, so a board that never gets through needs its SWD pins.
- On `0302f39c…`, a write that is interrupted can leave the board halted until the next power-on, which tries again.

On a failure outside the installer, keep the serial-owning services stopped and run `rescue` with the same stock backup and journal. Do not resend a start or data packet from another program.

## Restore normal service

Restore only services that were active before the operation. After verified application return:

```bash
sudo systemctl start klipper.service
sudo systemctl start vo-screen.service  # qidi-client.service without Valve Oil
sudo systemctl start vo-auto-update.timer
```

Confirm printer readiness and zero heater targets before any measurement. If print state cannot be determined, stop printer access and confirm idle state locally. A stationary accelerometer capture can then compare delivered sample rate and error counters; it requires no homing, heating, motion, or resonance sweep.

## Offline transfer checks

On a development computer, install `firmware/check-requirements.txt`, then run:

```bash
python3 scripts/check_thr_flashing.py \
  --stock-image stock-thr.bin \
  --patched-image firmware/thr-open/open-valve-oil.4.bin
```

Add `--bootloader-backup bootloader.bin` to execute a captured bootloader's actual parser, erase loop, programming bounds, and reply construction. Repeat that option to check each exact profile in `scripts/thr_bootloaders.py`; pass `--manifest thr-02.02.01.09.json` with the Smart 5's images for `a21a3019…`. Every profile is checked for full transfers, what a quiet session does, duplicate packets, lost acknowledgements, non-erasing identity sessions, and admission boundaries. `46358f30…` leaves short-packet padding erased; `31f8344d…` programs zeros. UART output, flash-controller register operations, application jumps, and system resets are emulated; these checks do not validate electrical behavior or physical recovery access. No bootloader binary is shipped in the repository.

For a build with validated recovery timing, `scripts/check_thr_recovery.py` takes the same options, `--bootloader-backup` required and repeatable. It drives the captured bootloader's SysTick from the tool's clock and injects a dead link or lost replies at start, packets 0, 1, 17, and the last, and end, for 0.5 to 40 seconds. Each fault runs both `transfer` and `transfer_recovering`. It also runs the 3 s and 12 s faults with the bootloader's clock 8% and 3% slow and 3% and 10% fast, because the bootloader's oscillator has been timed only on a Max 4 (`46358f30…`) and a Smart 5 (`a21a3019…`), at 1.0 ms a tick. At the same points it kills the transferring process and runs a rescue 0.5 to 40 seconds later, and cuts power, before the packet is sent and after the board took it, and runs the rescue the journal calls for at boot, with the catch's first identity request at the measured times after power-on of the compiled and the Python catch on a Max 4, a Smart 5, and a Plus 5 (3.3 to 4.5 s), at 4.8 s (the unit's own catch), and at 8 s and 20 s. It also turns on boards that hold images made from the patched one that hang, fault, keep resetting, and never answer serial, at the same catch times and one in the bootloader's last second, and loses power, the link, or the process during that recovery, and checks that a board whose image was read back is left alone; `--silent-only` runs only that part. The check fails if a board is left with an unusable application in any case the build allows recovering from, and counts the others, listed under [Interrupted transfers](#interrupted-transfers), separately; it also fails if flash that was not erased is programmed. `--quick` runs only the 3 s and 12 s link faults. A full run takes up to half an hour for each build.
