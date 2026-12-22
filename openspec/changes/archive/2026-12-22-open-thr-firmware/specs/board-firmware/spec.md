# Spec Delta

## ADDED Requirements

### Requirement: The open THR image is reproducible from source
The open THR firmware SHALL be built from a pinned upstream Klipper commit, the patch and sources in this repository, and pinned build packages, and the same sources SHALL give the same bytes. One image SHALL serve every supported printer. It SHALL be linked at the address QIDI's THR bootloader starts and fit the flash and RAM that QIDI's own image uses. The release bundle SHALL carry the image with its sources, and the installer SHALL write it only when its SHA-256 is the pinned one.

#### Scenario: Built twice
- **WHEN** the image is built twice from the same sources
- **THEN** both images are identical and match the recorded checksum

#### Scenario: Version
- **WHEN** a THR running the open firmware reports its version
- **THEN** it reports the open image's own version, the same on every printer

### Requirement: The open THR image works with the installed Klipper
The open THR firmware SHALL answer every command that Valve Oil's Klipper, QIDI's Klipper, and QIDI's compiled modules send the THR for each supported printer's configuration, in the formats QIDI's image uses, so that changing between the images, or uninstalling Valve Oil, needs no matching change on the printer's computer. It SHALL reset into QIDI's bootloader on the same command as QIDI's image.

#### Scenario: Klipper connects
- **WHEN** Valve Oil's or QIDI's Klipper connects to a THR running the open firmware with a supported printer's stock configuration
- **THEN** every command that configuration needs exists, and the load cell's configuration, zero, and readings have the same meaning as with QIDI's image

#### Scenario: Going back
- **WHEN** a transfer tool asks the running open firmware to reset
- **THEN** the board restarts into QIDI's bootloader, which is unchanged

### Requirement: Z homing stops when the load cell stops measuring
While the load cell is armed for homing, the open THR firmware SHALL stop the move with the host's error reason when it has had no usable reading for 10 ms, when a reading is at the chip's limit, when the chip didn't keep the configuration it was sent, or when no zero was taken. A reading that was not taken cleanly SHALL be dropped rather than compared.

#### Scenario: Load cell dies during homing
- **WHEN** the load cell stops answering while the nozzle moves toward the bed
- **THEN** the move stops within 15 ms and Klipper reports a load cell error instead of a homed axis

#### Scenario: One spoiled reading
- **WHEN** one reading is garbled while the nozzle is clear of the bed
- **THEN** homing goes on

### Requirement: The open THR firmware uses only whole load cell readings
The open THR firmware SHALL use a load cell reading, for a single reading, the zero, or homing, only when it saw the chip finish that reading just before the read began and the read ended before the chip's next update. It SHALL throw away any other and wait for the next.

#### Scenario: A reading asked for at rest
- **WHEN** Klipper asks for one reading at any moment while nothing else reads the load cell
- **THEN** the reply is a whole reading, never parts of two

#### Scenario: Homing starts
- **WHEN** homing starts at any moment with nothing on the nozzle
- **THEN** no spoiled reading ends it

### Requirement: Open THR firmware waits for the load cell have a limit
The open THR firmware SHALL shut down with `CS1237 timeout` when a load cell command has waited 150 ms without a usable reply from the chip, and SHALL go on answering Klipper and feeding its watchdog meanwhile.

#### Scenario: No load cell
- **WHEN** Klipper configures a load cell that never answers
- **THEN** Klipper reports `CS1237 timeout`, and the THR stays connected

### Requirement: The open THR image reports late events and carries on
The open THR firmware SHALL run an event that is already late, and SHALL report it instead of shutting down. It SHALL send at most one such report a second, each with the number of late events since the last and the worst lateness among them. The limits that turn a heater off or stop a homing move when Klipper's updates stop SHALL stay as upstream has them. Valve Oil's Klipper configuration SHALL show each report in the console.

#### Scenario: One late event
- **WHEN** one event reaches the THR after it was due
- **THEN** the event runs, the THR stays connected, and the console says once how many events ran late and by how much

#### Scenario: A burst of late steps
- **WHEN** late steps keep arriving for several seconds
- **THEN** no step is lost, and the THR reports at most once a second with the count and the worst lateness

#### Scenario: Heater updates stop
- **WHEN** Klipper stops sending updates for a heater that is on
- **THEN** the THR turns the heater off at its time limit and shuts down

### Requirement: A THR that doesn't answer with its new image gets QIDI's image back
From before its first erase until Klipper has connected to the THR on its new image, a THR flash SHALL stay on record for the next start of the printer. An image written whole and not read back SHALL be replaced with QIDI's at the next power-on, and one that was read back SHALL NOT be written over. The rescue MUST NOT erase a whole image until the bootloader is proved to stay for longer than it could answer on its way into the application.

#### Scenario: The image never answers
- **WHEN** a completely written image hangs, faults, keeps resetting, or never answers serial
- **THEN** the installer says that the THR doesn't answer and to turn the printer off and on, and Klipper stays stopped
- **AND** that power-on puts QIDI's stock image on the THR, verified by readback with its bootloader unchanged, and the record is gone

#### Scenario: Only the printer's computer restarts
- **WHEN** the printer's computer restarts without the THR losing power, or an install or update starts, while the record is there
- **THEN** nothing is written over a whole image, one that answers is kept, and one that doesn't is still replaced at the next power-on

#### Scenario: Power is lost during the flash
- **WHEN** power is lost before the readback
- **THEN** the next power-on finishes the image when it was partly written, and puts QIDI's back when it was whole or the reply to the erase never came
- **AND** a flash that was stopped before its first erase leaves the THR as it was, and later runs aren't held up by it
- **AND** a THR that ends on QIDI's image is shown as waiting for its firmware, and the next install or update flashes it

#### Scenario: Power is lost during the recovery
- **WHEN** power is lost while QIDI's image is being written
- **THEN** the next power-on writes it again

#### Scenario: The bootloader is reached too late
- **WHEN** a power-on finds the bootloader in its last second before it starts the application, or not at all, or it doesn't show that it stays
- **THEN** nothing is erased, and every later power-on tries again

#### Scenario: Klipper doesn't start after the flash
- **WHEN** the image was read back and Klipper then can't connect to the THR
- **THEN** the image counts as one that doesn't answer
- **AND** when Klipper doesn't start for any other reason, the THR keeps its image through every later start

#### Scenario: An image that didn't answer on this board
- **WHEN** an install or update runs on a THR that got QIDI's image back because the pinned image didn't answer
- **THEN** it leaves the THR as it is without stopping Klipper for it and says why, until a release pins another image
- **AND** `thr-firmware.sh install` tries the same image again

#### Scenario: A record from an earlier release
- **WHEN** an update finds the unfinished flash of an earlier release's THR image
- **THEN** the THR ends on QIDI's image, and the update then flashes the pinned one

### Requirement: A THR on an earlier Valve Oil image can always move on
The installer SHALL move a THR from any image this project released to the pinned one. The transfer's fallback, and `thr-firmware.sh restore`, SHALL use QIDI's image from the THR firmware backups or `~/update`, and SHALL otherwise rebuild it from an image that was made by patching QIDI's. A rebuilt image MUST NOT be used unless its SHA-256 is that of QIDI's image.

#### Scenario: No copy of QIDI's image
- **WHEN** a THR holds an earlier patched image and the printer has no copy of QIDI's
- **THEN** QIDI's image is rebuilt from what the THR holds, and the THR gets the pinned image

#### Scenario: Unknown bytes
- **WHEN** the THR holds an image that matches none the release knows
- **THEN** nothing is rebuilt from it or written to it

### Requirement: Input shaper calibration is asked for only when the THR's measurements changed
A THR that moves between QIDI's image and one of this project's SHALL raise the input shaper printer warning, whichever run moved it. One that moves between this project's images SHALL NOT, and SHALL leave a warning that is already due.

#### Scenario: From QIDI's image
- **WHEN** an install or update moves the THR from QIDI's image, or a restore puts QIDI's back
- **THEN** the printer warning asks for input shaper calibration until another one is saved

#### Scenario: From an earlier Valve Oil image
- **WHEN** an update moves the THR from any image this project released to the pinned one
- **THEN** the saved calibration stays valid with no warning, unless one was already due

#### Scenario: A failed update
- **WHEN** an update from an earlier Valve Oil image ends on QIDI's image
- **THEN** the printer warning asks for input shaper calibration

## MODIFIED Requirements

### Requirement: THR transfer is admitted and byte-verified
The THR transfer SHALL require supported firmware, idle ready state with zero heater targets (or, for `thr-firmware.sh restore`, a Klipper stopped in error or shutdown), exclusive service ownership, and exact known THR application/bootloader identities with validated recovery timing. It MUST preserve stock recovery files before erase, run in recovery mode with a journal, and verify the complete resulting application and unchanged bootloader before success. It MUST NOT change `printer.cfg`.

#### Scenario: Known stock or patched application is detected
- **WHEN** safe preconditions hold and readback matches an admitted image
- **THEN** stock firmware receives only the THR image pinned for the target firmware with retained recovery files
- **AND** a board already on it is verified without another erase or transfer
- **AND** a board with an earlier image of this project's receives it with QIDI's stock THR image as the transfer's recovery backup, and without one no erase or transfer occurs
- **AND** only previously active services are restored and printer readiness is checked

#### Scenario: Klipper is still restarting
- **WHEN** the operation starts while Klipper is restarting or Moonraker cannot yet report its state
- **THEN** the installer waits for Klipper to become ready before admission, allowing at least 60 seconds
- **AND** an active or paused print or a nonzero heater target fails admission without waiting
- **AND** if Klipper does not become ready in time, no service is stopped and no THR serial session or programming occurs

#### Scenario: Installed bootloader is unrecognized
- **WHEN** an update of an existing installation reads a THR bootloader that matches no admitted identity
- **THEN** the installer reports that this project's THR firmware is unavailable for this bootloader and THR firmware was not changed
- **AND** it asks the operator to attach the capture's shareable summary to a GitHub issue
- **AND** the read-only capture stays with the recovery files, only previously active services are restored, and no firmware blocker remains
- **AND** the configuration installation result is unaffected

#### Scenario: Interrupted transfer falls back to stock firmware
- **WHEN** a recovery-mode transfer reports that the stock fallback image was programmed
- **THEN** the installer verifies complete readback against the stock application, restores previous service states without a firmware blocker, and reports that this project's THR firmware was not applied

#### Scenario: Admission fails or firmware work is interrupted
- **WHEN** firmware admission fails or firmware work does not reach verified readback
- **THEN** no unknown image is programmed and verified configuration installation is preserved
- **AND** potentially changed or unverified firmware retains recovery evidence, stopped serial-owning services, and a durable record against later installer operations until a rescue verifies the THR
- **AND** configuration restore never claims to revert MCU firmware

#### Scenario: A transfer that doesn't reach verified readback is rescued
- **WHEN** the transfer fails or its readback doesn't verify
- **THEN** the installer runs the THR tool's rescue of the record before anything else
- **AND** a rescue that verifies the pinned image counts as flashed, and one that verifies another admitted image counts as not applied; either restores previous service states and removes the record once Klipper has connected to the THR

#### Scenario: A flash the installer didn't finish is finished later
- **WHEN** the record remains because the installer was stopped, the printer restarted or lost power, or a rescue couldn't finish
- **THEN** a unit the installer enabled before the first erase runs the rescue at boot, before Klipper and the touchscreen start, and settles the record when the rescue verifies the THR
- **AND** the next install, update, or enrolled automatic update runs the rescue first, after any running rescue unit ends, and otherwise stops at the record
- **AND** a record without the rescue's inputs, from an earlier release, is left for manual recovery

#### Scenario: Bootloader without validated recovery timing
- **WHEN** an admitted bootloader has no validated recovery timing
- **THEN** no erase or transfer occurs and previous service states are restored

#### Scenario: Dry run
- **WHEN** the installer runs with `--dry-run`
- **THEN** it reports the proposed THR work without service changes, serial access, or firmware backup creation

### Requirement: Erasing transfers require known images and recovery artifacts
The tool SHALL write only the pinned THR image and QIDI's stock one and a bootloader identity whose transfer behavior has been validated. An erasing transfer MUST require explicit write confirmation and validated application/bootloader backups, and MUST use the transfer behavior validated for the bootloader identified by readback. Unknown inputs MUST fail before serial access.

#### Scenario: Confirmed known-image transfer
- **WHEN** an operator supplies a supported image, valid backups, explicit write confirmation, and readback identifies an admitted bootloader that returns its expected reply
- **THEN** the tool transfers only the THR application through bounded, acknowledgement-checked packets using that bootloader's validated behavior

#### Scenario: Unsafe transfer input
- **WHEN** an image, backup, confirmation, or bootloader identity is invalid
- **THEN** the tool issues no erase command

### Requirement: A rescue sends start only into a session that must be new
A rescue MUST NOT send start to a bootloader unless no session from the interrupted transfer can still be open, and either the bootloader's startup window, if it is in one, must still be open or the transfer's journal shows the application erased and not yet whole again. A rescue that writes QIDI's image over a whole one instead needs the bootloader's own proof that it stays.

#### Scenario: A bootloader answers after a restart of unknown time
- **WHEN** a bootloader answers a rescue with no journal from this boot
- **THEN** a bootloader that waits after a quiet session gets start only while time since boot shows its startup window must still be open, or after any window must have ended, and any other bootloader is left to jump, unless the journal shows the application erased and not yet whole again, when any build that answered gets start

### Requirement: thr-firmware.sh puts QIDI's THR firmware back
The installer bundle SHALL provide `thr-firmware.sh` with a read-only `status`, and `install` and `restore` actions that write only after the operator types `FLASH`, never inside an automatic update. `restore` SHALL write QIDI's stock THR image, from the THR firmware backups or `~/update`, or rebuilt from the patched image the THR holds, with the same recovery, rescue record, and readback verification as an install, including on a printer Valve Oil was uninstalled from.

#### Scenario: Restore after an uninstall
- **WHEN** the operator runs `thr-firmware.sh restore` on a printer whose THR runs Valve Oil's firmware and confirms with `FLASH`
- **THEN** the THR holds QIDI's stock image, verified by readback with its bootloader unchanged, and the services that were running are running again
- **AND** where Valve Oil isn't installed, its boot rescue unit, generator, and catch are removed

#### Scenario: No copy of QIDI's image
- **WHEN** neither the THR firmware backups nor `~/update` hold QIDI's stock THR image, and it can't be rebuilt from the THR's
- **THEN** `restore` stops before writing to the THR, says which image it needs, and starts the services that were running

#### Scenario: A restore that didn't finish
- **WHEN** a restore is interrupted after the THR was erased
- **THEN** the next boot, or the next `thr-firmware.sh install` or `restore`, finishes it as a restore before anything else

#### Scenario: Restore while Klipper is stopped
- **WHEN** the operator runs `thr-firmware.sh restore` while Klipper has stopped in error or shutdown, such as `mcu 'THR': Unable to connect`, and confirms with `FLASH`
- **THEN** the restore says Klipper is stopped and why, writes QIDI's stock image if the THR answers, verifies it by readback, and starts the services that were running
- **AND** it says so if Klipper stops again after the restore, and leaves no record behind
- **AND** while Klipper is still starting, the restore waits until Klipper is ready or stopped

#### Scenario: Restore while Klipper is stopped and the THR doesn't answer
- **WHEN** the THR answers no read during a restore that went ahead with Klipper stopped
- **THEN** nothing is written to the THR, the services that were running start again, and the restore says the THR firmware was not changed

## REMOVED Requirements

### Requirement: Firmware generation is bound to a known release
**Reason**: The THR firmware is built from source, and no THR image or vendor package is generated from QIDI's anymore.
**Migration**: None. The build and its checks are in `firmware/thr-open/README.md`.

### Requirement: THR changes are limited to the FIFO correction, CS1237 fixes, and its version
**Reason**: The patched THR images are no longer built. The open image has each of their fixes.
**Migration**: Installs and updates move a THR on a patched image to the open one.

### Requirement: Each THR image has its own patch manifest
**Reason**: One THR image serves every printer. The manifests name QIDI's image each printer goes back to.
**Migration**: None.
