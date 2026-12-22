# board-firmware Specification

## Purpose

Valve Oil's firmware for the THR, the mainboard, and QIDI Boxes: what each image changes, how it is built, transferred,
verified, and put back.

## Requirements

### Requirement: Board serial operations require explicit safe ownership
The Box and mainboard transfer tools SHALL refuse serial access unless the operator confirms the printer is idle and Klipper, the touchscreen client, and the automatic-update timer are stopped. They MUST NOT modify printer configuration, control heaters or motion, or flash any board other than the addressed USB Box or the mainboard.

#### Scenario: Serial ownership is unsafe
- **WHEN** idle confirmation is absent or a required service is still running
- **THEN** the tool fails before opening the board's serial port

### Requirement: Only the board scripts and installs reach the transfer tools
`box-firmware.sh`, `mainboard-firmware.sh`, `thr-firmware.sh`, and the board step of an install, update, or firmware update, including one an automatic update runs, SHALL be the only callers of the transfer tools. An install, `--yes`, and automatic updates MUST reach the tools only through that step and only to install the image pinned for the printer's target firmware.

#### Scenario: Automatic update
- **WHEN** an automatic update installs a release or finds a board that is not on its pinned image
- **THEN** the Box and mainboard transfer tools run only to install the pinned images, and never to restore or rescue

### Requirement: Transfers admit only known images and bootloaders
The tools SHALL program only the stock or patched application pinned for that board and the printer's target firmware, or QIDI's image the Box manifest lists as the one that target firmware's package carries, only through a bootloader of a validated build, and only with explicit write confirmation, using backups of that board's bootloader and application.

#### Scenario: Mainboard images per printer
- **WHEN** the tools program a mainboard
- **THEN** this project's mainboard build is offered only on the Max 4, and a Plus 5 mainboard receives only QIDI's stock image

#### Scenario: Box images per printer
- **WHEN** the Box tool programs a USB Box on a printer whose target firmware's package carries a Box image the manifest lists for it, as the Q2's carries `02.03.01.13`
- **THEN** it programs only the pinned Valve Oil Box build, QIDI's stock image that build is made from, or that listed image
- **AND** on a printer whose package carries the stock image the build is made from, the listed image is never programmed

#### Scenario: A transfer is not restarted
- **WHEN** a transfer's start command or first data packet is not acknowledged
- **THEN** the tool does not resend it, because the bootloader's write position only rewinds at reset

#### Scenario: Known image through an admitted bootloader
- **WHEN** the image, backups, and write confirmation are valid and the installed bootloader matches its backup
- **THEN** the tool resets the board into its bootloader and transfers the image in acknowledged 1 KiB packets

#### Scenario: Unknown input
- **WHEN** the image, backup, confirmation, or bootloader identity is not admitted
- **THEN** no reset or erase command is sent

#### Scenario: Bootloader differing from a validated build only in inert bytes
- **WHEN** a bootloader's SHA-256 matches no validated build, but it matches one once the bytes the manifest declares inert for that build (bytes the build never reads or runs) are put back to the build's values
- **THEN** the board is admitted, flashed, and rescued as that build, its report names the build it matched, and a bootloader with any other byte changed is not admitted

### Requirement: Earlier Box and mainboard builds are updated from QIDI's stock image
A Box or mainboard application that matches an earlier build of this project, QIDI's image of an earlier board version listed in the manifest as a predecessor, or QIDI's image the manifest lists as the one a printer's package carries, each by exact size and SHA-256, SHALL be admitted for backups and replaced with the image pinned for the printer's target firmware, made from QIDI's stock application for that board. A predecessor image MUST NOT be programmed.

#### Scenario: Where the stock application comes from
- **WHEN** an earlier build, a predecessor, or a carried image is replaced
- **THEN** the pinned image is made from QIDI's stock application found in that board's firmware backups, the printer's update folder, or, for the USB Box, the copy the installer bundle carries, each checked against the manifest's size and SHA-256

#### Scenario: A Q2 Box on QIDI's firmware
- **WHEN** an install, an update check, or `box-firmware.sh install` finds a Q2's USB Box on QIDI's `02.03.01.13` behind an admitted bootloader
- **THEN** the Box is backed up and receives the Valve Oil Box build made from QIDI's `02.03.01.21`, verified by readback
- **AND** `box-firmware.sh restore` and Box rescue on a Q2 program QIDI's `02.03.01.13`, from that Box's backups or the printer's update folder, and with no verified copy of it no service is stopped and no Box is reset

#### Scenario: Predecessors wait for the target firmware
- **WHEN** a board runs a predecessor and the printer doesn't run the target firmware yet
- **THEN** the board is not replaced, because the flash changes the board's version and the installed Klipper may not support it

#### Scenario: Earlier Valve Oil Box firmware is updated
- **WHEN** `box-firmware.sh install` finds a Box running an earlier build of this project
- **THEN** it builds the current image from QIDI's verified stock application and installs it
- **AND** with no verified stock application available it stops before any service is stopped or Box is reset

#### Scenario: Earlier mainboard fix is updated
- **WHEN** `mainboard-firmware.sh install` finds the mainboard reporting an earlier build of the closed-loop reply fix
- **THEN** it builds the current image from QIDI's verified stock mainboard application and installs it
- **AND** with no verified stock application available it stops before any service is stopped or the mainboard is reset

#### Scenario: Mainboard on QIDI's image of an earlier version
- **WHEN** the board step or `mainboard-firmware.sh` finds a Max 4 mainboard on QIDI's `02.01.01.11`, which `01.01.06.03` and the first `01.01.06.04` package carry, behind an admitted bootloader
- **THEN** while the printer runs that firmware the mainboard is not reset or programmed, and the board step reports it as waiting
- **AND** once the printer runs the target firmware it receives the pinned image built from QIDI's `02.01.01.12`, verified by readback, and with no verified copy of that stock application no reset or erase occurs

#### Scenario: Another image reporting a predecessor's version
- **WHEN** a board reports a predecessor's version but its application does not match the listed image
- **THEN** it is not admitted, and it is not reset or programmed

### Requirement: Installation evidence uses readback
A Box or mainboard flash SHALL be reported as installed only when a full application readback matches the selected image and the bootloader readback matches the pre-transfer backup. Transfer acknowledgements and the reported version string are not installation evidence.

#### Scenario: Readback differs
- **WHEN** the application readback differs from the image or the bootloader changed
- **THEN** verification fails regardless of acknowledgements or version

### Requirement: Unrecognized builds are captured without reset
When readback finds a Box or mainboard bootloader or application that is not admitted, the tool SHALL keep a private read-only capture and a shareable summary without flash binaries or MCU unique identifiers, SHALL give the operator a link to the printer-support issue form with the printer, its firmware, and that summary's hashes filled in, and MUST NOT reset, erase, or program that board. A Box SHALL be read whatever version it reports, since the reported version is not admission evidence.

#### Scenario: Unrecognized bootloader
- **WHEN** a board's bootloader matches no admitted build
- **THEN** that board is reported as not changed with the summary's location and the filled-in support issue link, and no reset, erase, or programming command is sent to it

#### Scenario: Box reporting a version no admitted image has
- **WHEN** `box-firmware.sh install` runs for a USB Box that reports a version none of the manifest's images has, such as its board maker's own build
- **THEN** the Box is read like any other and flashed only if its bootloader and application are admitted
- **AND** when they are not, the output also names the Box firmware the printer's QIDI firmware carries when the Box's version differs from it, and says the Box keeps its firmware until a release supports what it runs, since QIDI's touchscreen firmware page doesn't run while Valve Oil is installed
- **AND** `box-firmware.sh status` says to run `install` for that Box

#### Scenario: Operator's own Box install
- **WHEN** an operator's `box-firmware.sh install` flashes a Box, finds it current, or finds it not admitted on a printer with an admission record
- **THEN** the admission record, the printer warnings, and the Valve Oil status show that Box as an install would have recorded it: current and no longer waiting, or not admitted with its warning and support issue link

### Requirement: Unverified flashes block until rescue
When programming may have begun and readback has not verified the board, the flow SHALL leave Klipper and the touchscreen stopped and keep a pending record that blocks every installer operation except that board's rescue. Rescue SHALL program QIDI's application for the printer, the image its QIDI package carries, from a verified backup or the printer's update folder through the waiting bootloader and verify it by readback before restoring services and clearing the record.

#### Scenario: Interrupted mainboard transfer
- **WHEN** a mainboard transfer fails after the application was erased
- **THEN** installs, updates, and Box operations refuse to run until `mainboard-firmware.sh rescue` restores and verifies stock firmware

#### Scenario: Interrupted Q2 Box transfer
- **WHEN** a Q2 Box's transfer fails after its application was erased
- **THEN** `box-firmware.sh rescue` programs and verifies QIDI's `02.03.01.13`, which the Q2's package carries

### Requirement: Rescue uses only admitted backups
Rescue SHALL transfer only with a backup whose bootloader and application are admitted. Without one, it MUST NOT stop services or program the board. If a pending record exists and the board enumerates as its running application, no transfer can have reached it, so rescue SHALL restore the recorded services and clear the record without programming.

#### Scenario: Rescue with only an unrecognized bootloader captured
- **WHEN** rescue runs and no backup of that board has an admitted bootloader
- **THEN** no service is stopped and no transfer is attempted
- **AND** a pending record left while the board still runs its application is cleared and its recorded services are started again

### Requirement: Box changes are limited to the shutdown fix, RFID commands, reader wait bound, tag read status, and auto-feed fixes
The Box image SHALL be generated only from the pinned stock `02.03.01.21` application. It SHALL differ from it only in the shutdown fix, the RFID commands, the reader wait bound, the tag read status, the auto-feed fixes, the handler bodies and command-table entries that hold their code, and its data dictionary. The bundle MUST NOT contain a QIDI Box image; the installer generates the patched image on the printer.

#### Scenario: Patched Box handles a shutdown
- **WHEN** a Box running the patched image shuts down
- **THEN** it completes its shutdown handlers and reports the original shutdown reason instead of re-entering shutdown

#### Scenario: Reader stops answering during an exchange
- **WHEN** a Box reader stops raising its interrupt bits at any exchange of any RFID command or of QIDI's card poll, including a tag read that runs several exchanges and a task loop pass that runs several commands or both readers
- **THEN** every reader wait in that pass ends 200 ms after the Box last reloaded its watchdog, as the reader's own timer timeout does, with error `0x20` and nothing received, and the Box keeps running instead of being reset by its watchdog
- **AND** while the reader answers, every command and the card poll behave exactly as stock, also in a pass that starts 100 ms after the reload

#### Scenario: Auto-feed with the slot motor idle
- **WHEN** the buffer signal asks for filament and the bound slot stepper has no steps to run
- **THEN** the feed runs exactly as stock, with the same messages at the same clocks and the same step clock afterwards

#### Scenario: Auto-feed behind a slot move Klipper queued ahead
- **WHEN** the buffer signal asks for filament while the bound slot stepper still has steps to run
- **THEN** no feed starts until the stepper has none left, a feed ends only once its own steps have run, and the Box's move queue holds at most one feed's chunks

#### Scenario: Auto-feed armed again or moved to another slot during a feed
- **WHEN** `mcb_auto_start` or `mcb_config_stepper` arrives while a feed runs, has all its steps queued, or is being aborted
- **THEN** the feed's queued steps are dropped, the slot's step clock and direction are put back to those saved when the feed started, and the slot motor is switched off, before the command does what it does on stock

#### Scenario: Auto-feed aborted once a feed's steps are all queued
- **WHEN** `mcb_auto_abort` arrives while a feed has all its steps queued
- **THEN** the feed is stopped and its slot's step clock put back as for a feed still queuing steps, and auto-feed is left disarmed

#### Scenario: Move queue full
- **WHEN** a step or PWM command finds no free move slot
- **THEN** the Box reports `Move queue overflow`, drops that command as stock does, and leaves interrupts masked or unmasked as they were before the command

### Requirement: Box RFID commands replace QIDI's unused reader commands
The `fm17550_select` and `fm17550_transceive` handlers built from `firmware/box-rfid/` SHALL replace the bodies of QIDI's `fm17550_write_card_cb`, `fm17550_init_cb`, and `fm17550_read_regs_cb`, and commands whose old bodies hold new code MUST be dispatched to `debug_nop`. The data dictionary SHALL differ from stock only in those commands and responses, without `sdio_set_speed` and `sdio_read_data_buffer`, and the version `02.03.01.21-valve-oil.5`, with matching `identify` length constants.

#### Scenario: Select reports any ISO14443A tag
- **WHEN** the host sends `fm17550_select` for a reader with a tag in its field, including a tag halted by an earlier read
- **THEN** the Box wakes the tag with WUPA, selects it through every cascade level, and returns status 1 with its ATQA, UID bytes, and SAK
- **AND** with no tag it returns status 0, and with an unresponsive reader status 2

#### Scenario: Transceive runs one reader exchange
- **WHEN** the host sends `fm17550_transceive` with Transceive or MFAuthent and a frame of 1 to 32 bytes
- **THEN** the Box runs that exchange on the selected tag and returns the reader's error flags, Status2, the received bit count, and at most 44 received bytes
- **AND** any other reader command or frame length is refused without touching the reader

#### Scenario: QIDI's read is unchanged
- **WHEN** QIDI's host software reads a tag with `fm17550_read_card_cb` and the tag's block 4 is read
- **THEN** the Box behaves exactly as stock

#### Scenario: QIDI's read fails after the select
- **WHEN** QIDI's host software reads a tag with `fm17550_read_card_cb`, the tag is selected, and the login to block 4 or its read gets no answer
- **THEN** the Box answers status 0 with 16 zero bytes, as when no tag is selected, instead of status 1 with data from an earlier read

### Requirement: Mainboard changes are limited to the closed-loop reply fix
The Max 4 mainboard image SHALL be generated only from the pinned stock `02.01.01.12` application and SHALL differ from it only in its closed-loop reply-length lookup, the dictionary version `02.01.01.12-valve-oil.1` with matching `identify` lengths, and the lookup placed in the space the recompressed dictionary frees. The lookup MUST list only function codes whose driver replies have one fixed length. The bundle MUST NOT contain a QIDI mainboard image.

#### Scenario: Listed replies reach the host on their last byte
- **WHEN** a closed-loop driver reply with a listed function code arrives at a mainboard running the patched image
- **THEN** the mainboard forwards it to the host as soon as its last byte is parsed, instead of after 50 ms of bus silence
- **AND** the data dictionary it serves is identical to stock apart from the version

#### Scenario: Patched image comes from the board's own readback
- **WHEN** the mainboard fix is installed
- **THEN** the patched image is generated on the printer from the mainboard's verified stock readback

#### Scenario: Other replies are unchanged
- **WHEN** a reply with any other function code, malformed bytes, or noise arrives
- **THEN** the patched mainboard forwards exactly what stock forwards, at the same time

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

### Requirement: Touchscreen firmware notice accepts package board firmware
Normal install and update SHALL patch reviewed builds of QIDI's touchscreen executable so its firmware-version notices treat a board version that starts with QIDI's manifest version as current, independently of optional OS optimization policy, with the same preservation and restoration as the other guarded host patches.

#### Scenario: A reviewed touchscreen executable is patched
- **WHEN** install or update finds a touchscreen executable whose SHA-256 is a reviewed QIDI build
- **THEN** it backs up the original, replaces the executable atomically with the reviewed patched build, keeps its mode and owner, and restarts the touchscreen app once
- **AND** an executable that is already the reviewed patched build is left unchanged
- **AND** the executable is hashed and copied in pieces, never held in memory whole

#### Scenario: Other touchscreen executables are preserved
- **WHEN** the touchscreen executable is missing, is not a reviewed build, or was modified after installation
- **THEN** it is left unchanged and recorded without failing other host patches
- **AND** uninstall restores an unchanged patched executable to QIDI's original and restarts the touchscreen app

### Requirement: Box firmware operations are confirmed and restore services
`install` and `restore` SHALL default to every configured USB Box and accept `--box N` to limit them. They SHALL require an idle ready printer with every heater target at zero, show the plan, program only after the operator types `FLASH`, and restore previously active services afterwards.

#### Scenario: Operator flashes Boxes
- **WHEN** the operator runs `box-firmware.sh install`, confirms with `FLASH`, and the printer is idle with zero heater targets
- **THEN** each Box with stock firmware is backed up, flashed with the fix, and verified by readback, Boxes already fixed or not recognized are left unchanged, and previously active services are restored

#### Scenario: Unsafe state or no confirmation
- **WHEN** the printer is printing, a heater target is nonzero, or the operator types anything other than `FLASH`
- **THEN** no service is stopped and no Box is touched

#### Scenario: A Box flash fails
- **WHEN** a Box transfer or readback fails after programming may have started
- **THEN** Klipper and the touchscreen stay stopped, a pending Box firmware record blocks other installer operations, and the output names the `rescue` command
- **AND** `box-firmware.sh rescue --box N` flashes and verifies QIDI's stock Box firmware, restores the recorded services, and clears the record

### Requirement: Box firmware script actions
The installer bundle SHALL provide `box-firmware.sh` with `status`, `install`, `restore`, and `rescue` actions, and `status` SHALL be read-only.

#### Scenario: Status
- **WHEN** the operator runs `box-firmware.sh status`
- **THEN** each configured USB Box's firmware is reported and no Box serial session, service change, or programming occurs
- **AND** each USB Box left out of `box.cfg` because Klipper can't use its firmware is listed after them, by the number its printer warning gives it, with its USB product and the `install` command to run for it

#### Scenario: A Box left out of box.cfg
- **WHEN** `box-firmware.sh install`, `restore`, or `rescue`, an install, or an enrolled printer's update check runs while a USB Box is left out of `box.cfg` because Klipper can't use its firmware
- **THEN** that Box is selected by that number and read with Klipper stopped, whatever Klipper reports under that name, and flashed only if its bootloader and application are admitted
- **AND** once it is flashed, `box.cfg` lists it before Klipper starts again
- **AND** when it is not admitted, it gets its warning and support issue link as a Box in `box.cfg` does, and later automatic updates and update checks don't read it again until a release admits what the read found

### Requirement: Installs bring USB Boxes to the bundled Box firmware
After the rest of an install or update, including one run with `--yes` and the install an automatic update runs for a new release, the installer SHALL run the `box-firmware.sh install` flow for every USB Box, configured or left out of `box.cfg`, without the `FLASH` prompt. An enrolled printer's update check SHALL run the same flow when such a Box is not on the bundled firmware. Dry runs, uninstall, restore, and update checks on a printer that is not enrolled MUST NOT flash Box firmware.

#### Scenario: Install flashes Boxes that need it
- **WHEN** an install finishes on an idle printer with zero heater targets and a USB Box on QIDI's stock firmware or an earlier build of this project
- **THEN** that Box is backed up, flashed with the bundled firmware, and verified by readback without a question, Boxes already current are not flashed again, and previously active services are restored

#### Scenario: Automatic update installs a release
- **WHEN** an automatic update installs a new release on an idle printer with a USB Box that needs the bundled firmware
- **THEN** that Box is flashed and verified as for an install, and the automatic-update timer is running again afterward

#### Scenario: Update check finds a Box connected since the last release
- **WHEN** an enrolled printer's update check finds the release already installed and a configured USB Box on QIDI's stock firmware that `box-firmware.sh restore` did not put there
- **THEN** that Box is flashed and verified as for an install
- **AND** when that attempt stops before any write, later checks don't stop services for that Box again until it reports another version or another release is installed, and the waiting work says the next install tries again

#### Scenario: Automatic update finds a Box captured as unsupported
- **WHEN** an automatic update installs a release and the newest capture of a USB Box found a bootloader or application that release still does not admit
- **THEN** that Box is skipped without stopping services or capturing it again, and the output names the earlier capture's summary and where to open a support issue
- **AND** once a release admits what the capture found, the next automatic update that installs it flashes that Box

#### Scenario: Automatic updates and dry runs
- **WHEN** an update check finds the release already installed and every configured USB Box current or restored by the operator, or the printer is not enrolled, or the installer runs with `--dry-run`
- **THEN** no Box serial session, reset, or programming occurs

#### Scenario: A printer whose Box firmware isn't managed
- **WHEN** `box-firmware.sh` runs on a printer whose target firmware no Box manifest pins, identified by its SOC file name on any firmware version or, without a readable firmware manifest, by the firmware recorded at install
- **THEN** it stops before any Box serial session or service change and says Valve Oil doesn't read or flash that printer's Box
- **AND** an install's dry run says the same when Boxes are configured, and the USB installer's time estimate adds no time for Boxes

### Requirement: An install's Box flash never hides a failure
When the install's Box flow stops before any Box write, the install SHALL still succeed and SHALL report why the Boxes were not updated. When a Box write cannot be verified, the install SHALL fail with the rescue instructions.

#### Scenario: Install can't flash safely
- **WHEN** an install finishes while a heater target is nonzero, Klipper is not ready, or an earlier build needs QIDI's stock image and none is found
- **THEN** no Box is touched, the install succeeds, and the output says the Box firmware was not updated and why

#### Scenario: Install finds a Box it doesn't support yet
- **WHEN** an update of an existing installation leaves a USB Box unchanged because its bootloader or firmware is not admitted, or an automatic update skips it for an earlier such capture
- **THEN** the capture's shareable summary is copied to Klipper's log folder as `vo_box_firmware_box<N>.json`, and from Klipper's next start `vo_printer_warnings.warnings` lists a `warning` entry for that Box that names the file and where to open a support issue
- **AND** the copy, and with it the warning, is removed once an install finds that Box on the bundled firmware or the Box is no longer in `box.cfg`

#### Scenario: Install's Box flash fails
- **WHEN** a Box transfer or readback fails during an install or an automatic update's install after programming may have started
- **THEN** the install fails, Klipper, the touchscreen, and the automatic-update timer stay stopped, and the output names the `rescue` command

### Requirement: UART operations require explicit safe ownership
The tool SHALL refuse serial access unless the operator confirms the printer is idle and the serial-owning services and update timer are stopped. It MUST NOT modify printer configuration, control heaters or motion, or flash other boards.

#### Scenario: Serial ownership is unsafe
- **WHEN** idle confirmation is absent or a required service is not stopped
- **THEN** the tool fails before opening the UART

### Requirement: Erasing transfers require known images and recovery artifacts
The tool SHALL write only the pinned THR image and QIDI's stock one and a bootloader identity whose transfer behavior has been validated. An erasing transfer MUST require explicit write confirmation and validated application/bootloader backups, and MUST use the transfer behavior validated for the bootloader identified by readback. Unknown inputs MUST fail before serial access.

#### Scenario: Confirmed known-image transfer
- **WHEN** an operator supplies a supported image, valid backups, explicit write confirmation, and readback identifies an admitted bootloader that returns its expected reply
- **THEN** the tool transfers only the THR application through bounded, acknowledgement-checked packets using that bootloader's validated behavior

#### Scenario: Unsafe transfer input
- **WHEN** an image, backup, confirmation, or bootloader identity is invalid
- **THEN** the tool issues no erase command

### Requirement: Probes do not erase and installation evidence uses readback
The tool SHALL distinguish non-erasing probes, completed transfers, and verified installations. A verified installation MUST match complete application readback and preserve the bootloader hash. Failed or incomplete transfers MUST report failure without claiming installation success.

#### Scenario: Non-erasing probe
- **WHEN** the operator probes an admitted bootloader
- **THEN** no application-start, data-programming, or erase command is sent

#### Scenario: Installation readback differs
- **WHEN** application readback differs from the selected image or bootloader readback changes
- **THEN** verification fails regardless of the vendor version string or transfer acknowledgements

### Requirement: Transfer recovery is limited to validated bootloader timing
For a bootloader whose session, exit, and startup timing, and what it does when a data session goes quiet, have been validated, a transfer MAY run in recovery mode with the backup's stock application as the fallback. Recovery mode and rescue MUST be refused before serial access for any other bootloader. The outcome SHALL distinguish the requested image, the fallback image, data acknowledged without an end acknowledgement, and failure; none of them is installation evidence.

#### Scenario: Recovery mode on an unvalidated bootloader
- **WHEN** recovery mode is requested and the backup's bootloader has no validated timing
- **THEN** the tool fails before opening the UART

### Requirement: Transfer recovery never programs into an uncertain session
In recovery mode the tool SHALL resume the requested image when the failed exchange is idempotent, and SHALL otherwise let the bootloader's session expire and program the fallback in a new session, unless the bootloader halts when a session goes quiet. It MUST NOT send start into a session that may already hold programmed data, MUST NOT repeat an unacknowledged first data packet, and while the session state is uncertain MUST send only identity requests and idempotent data packets.

#### Scenario: Later data packet is interrupted
- **WHEN** a data packet after the first goes unacknowledged and the bootloader answers again within its session
- **THEN** the tool resumes from that packet and reports the requested image

#### Scenario: First data packet is ambiguous
- **WHEN** the first data packet is unacknowledged
- **THEN** the tool sends only identity requests until a new session is confirmed, then programs the fallback image

#### Scenario: New session is not confirmed
- **WHEN** repeated waits for any session to end never confirm a new session
- **THEN** the tool sends no start command and reports failure with the THR state unknown

### Requirement: Unrecognized bootloaders are captured without reset
When readback finds an unrecognized bootloader, the tool SHALL retain a private read-only capture of the bootloader and application region and MUST NOT reset, erase, or program the THR. The capture MUST NOT include the MCU unique device identifier, and SHALL include a shareable summary that contains no flash binaries.

#### Scenario: Unrecognized bootloader readback
- **WHEN** application readback succeeds and the bootloader matches no admitted identity
- **THEN** the capture is retained, no reset, erase, or programming command is sent, and the operation reports the bootloader as unsupported

### Requirement: Sessions never go quiet on a bootloader that halts after one
For a bootloader that halts when a data session goes quiet, a transfer or rescue MUST keep a session it may reach open while it waits, and MUST report failure rather than let that session expire or guess whether an unacknowledged first data packet was written.

#### Scenario: First data packet is ambiguous on a bootloader that halts after a quiet session
- **WHEN** the first data packet stays unacknowledged on such a bootloader
- **THEN** the tool keeps the session open with identity requests while it waits for a late acknowledgement, and without one reports failure with the THR state unknown, sending no start or data packet

### Requirement: Interrupted transfers are resumable by another process
A recovery-mode transfer SHALL keep a journal of the image being written, the data packet about to be sent, and, by boot, when the board last heard from it. A rescue SHALL finish an interrupted transfer from whatever state the board is in, then read the board back and report whether it holds the requested image, another admitted image, or an unknown state. A rescue MUST NOT resend the first data packet.

#### Scenario: The transferring process died moments ago
- **WHEN** a rescue in the same boot finds the journal's session still open and the journal's next packet is not the first
- **THEN** it resumes the transfer from that packet, which an open session skips if it already holds it

#### Scenario: The session can't be resumed
- **WHEN** a rescue in the same boot can't resume the session
- **THEN** it waits the session out and transfers in the bootloader's next session, or, on a bootloader that halts after a quiet session, reports failure

#### Scenario: Nothing in a bootloader answers
- **WHEN** no bootloader answers a rescue
- **THEN** a running application is read back as it is, and otherwise the rescue waits out any session and tries a new one, except on a bootloader that halts after a quiet session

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

### Requirement: Noise spikes on a thermistor don't reach its temperature
The open THR firmware SHALL leave a spike that reaches only one conversion of an analog pin out of the reading Klipper gets. A sensor that is shorted, open, or out of range SHALL shut the THR down at the same reading as with QIDI's image, less than 1 ms later. The chip's own temperature SHALL be read as QIDI's image reads it.

#### Scenario: A spike
- **WHEN** electrical noise reaches one conversion of the Smart 5's hotend thermistor
- **THEN** the nozzle temperature Klipper reports doesn't change

#### Scenario: The thermistor fails
- **WHEN** the hotend thermistor is shorted or comes loose
- **THEN** Klipper shuts down with `ADC out of range` as soon as it would with QIDI's image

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
