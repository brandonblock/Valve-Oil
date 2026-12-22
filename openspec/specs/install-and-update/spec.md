# install-and-update Specification

## Purpose

Getting Valve Oil and QIDI firmware onto the printer: unattended and asked-for updates, USB installs, install progress
on the touchscreen and in the browser, the boot screen, uninstall, and QIDI's firmware updates.

## Requirements

### Requirement: Safe unattended updates
The update check SHALL be scheduled on every installation. Installing a release, starting a firmware update, or flashing a board unattended SHALL require durable operator enrollment; without it the check only publishes what is waiting. Unattended work SHALL use the same admission, ownership, recovery, activation, and persisted host-policy rules as direct installation, and advance release state only after successful activation.

#### Scenario: Enrolled release installation is idle and integrity checked
- **WHEN** an enrolled updater observes a new release checksum, a published release newer than the installed one, or missing or drifted Valve Oil installation state
- **THEN** update proceeds only while the printer is idle, with Klipper ready, no print running or paused, no command such as a calibration running, no by-hand probe or bed screw adjustment waiting on the operator, and every heater target 0, and after archive integrity and path safety are verified
- **AND** missing or drifted state runs the current release installer even when its checksum is unchanged
- **AND** the release is downloaded and unpacked under the installer's cache in the printer user's home, never `/tmp`, and nothing of the download is left once the bundle is in place or the attempt fails
- **AND** the bundled noninteractive installer performs the change
- **AND** release state advances only after install and required Klipper activation succeed
- **AND** any host reboot is considered only after that state is durable and printer idleness is revalidated

#### Scenario: No-op and failure paths preserve release state
- **WHEN** release discovery fails, durable enrollment is absent, activation remains pending, or child installation fails
- **THEN** no release is falsely recorded as installed and no reboot is scheduled
- **AND** absent enrollment records the fetched checksum without installing whether checksum state is missing or changed
- **AND** a matching enrolled release reports current only after critical Valve Oil installation state passes verification
- **AND** an already-current release reconciles the OS optimizations while idle

#### Scenario: Update plumbing is ownership-bound
- **WHEN** Valve Oil is installed, repaired, or uninstalled
- **THEN** only installer-owned scheduling, durable enrollment, and checksum state is created, repaired, or removed
- **AND** enrollment is recorded outside firmware-cleaned configuration
- **AND** an earlier release's automatic-update units, which it wrote only when automatic updates were turned on, keep the printer enrolled when an install replaces them
- **AND** uninstall removes enrollment before privileged timer cleanup so a surviving service cannot install or reconcile
- **AND** plumbing failure is reported separately from successful configuration or uninstall work

#### Scenario: Nothing is updated onto a Klipper that isn't ready
- **WHEN** an enrolled update check, Update now, or a QIDI firmware update finds Klipper halted on an error or shut down
- **THEN** it installs no release, starts no firmware update, reconciles nothing, flashes no board, and completes no pending Klipper activation
- **AND** what is waiting is published with the `klipper_not_ready` reason, which the printer warnings, Fluidd, and Valve Oil UI show

#### Scenario: An update that didn't finish is installed once more over a halted Klipper
- **WHEN** an enrolled update check inside its window finds Klipper halted on an error, or Valve Oil's Klipper failing to start with three or more starts in a row through its launcher without becoming ready and nothing answering, nothing else stops the update, and the last recorded run was an automatic update's or Update now's install that failed or stopped without finishing, as a power cut stops it
- **THEN** it installs the waiting release once more, as an install over an existing installation does with a halted Klipper, so the release ends installed with Klipper ready or every file is put back
- **AND** it doesn't try again after that run fails, and a Klipper shut down, one whose last update finished, or one that doesn't answer for any other reason is left as the scenario above says

#### Scenario: A check without enrollment changes nothing
- **WHEN** the update check runs on a printer that is not enrolled
- **THEN** it publishes what is waiting and records the fetched checksum
- **AND** it installs no release, starts no firmware update, reconciles nothing, reads or flashes no board, starts, stops, or restarts no service, uses no sudo, and schedules no reboot

#### Scenario: An install ends the wait for the releases it reaches
- **WHEN** a release is installed while the last update check listed it, or an older release, as waiting
- **THEN** the printer warnings, Fluidd, and Valve Oil UI stop listing every waiting release no newer than the installed one, without waiting for the next check
- **AND** a newer waiting release stays listed

#### Scenario: Experimental updates follow the dev prerelease
- **WHEN** the operator turns on experimental updates in Valve Oil UI
- **THEN** the update check and Update now fetch the dev prerelease instead of the latest release, and the check finds a new prerelease by its archive checksum even when its package version is unchanged
- **AND** the setting is recorded outside firmware-cleaned configuration, kept by updates and reinstalls, and removed by uninstall
- **AND** a manual install, which records no archive checksum, is not taken for a new release by the next check when the latest release is its version

#### Scenario: Leaving experimental updates installs nothing older
- **WHEN** the operator turns experimental updates off on a printer running a dev build
- **THEN** no stable release older than the installed version is listed as waiting or installed
- **AND** the first stable release at least as new is listed as waiting, although its version can be the installed one, until a build from the stable feed is installed

#### Scenario: An older release is refused before it replaces the installed bundle
- **WHEN** an update check or Update now downloads a release whose version is older than the installed one
- **THEN** it is refused before it replaces the installed bundle, and nothing is installed
- **AND** the same archive is not downloaded again until the feed publishes another or the installed release changes
- **AND** a child installer that fails before it changes the installed state gets the previous bundle back, and one that fails after leaves its own bundle in place

#### Scenario: Automatic updates are switched on or off
- **WHEN** the operator switches automatic updates in Fluidd, in Valve Oil UI, or with `auto-update.sh`
- **THEN** only the enrollment changes, without a password, and it takes effect at the next check
- **AND** the check stays scheduled either way

#### Scenario: An update window limits when enrolled work starts
- **WHEN** the operator has set an update window of whole hours, which may wrap past midnight, and an enrolled check runs outside it in the printer's time zone
- **THEN** the check publishes what is waiting, with every waiting item blocked by `outside_window` naming the window and timezone, and returns without installing, reconciling, finishing a pending Klipper activation, starting a firmware update, reading or flashing a board, or advancing release state
- **AND** inside the window, or without one, the check proceeds as before
- **AND** Update now, direct installs, and a firmware update continuing after a power loss ignore the window
- **AND** the status service reports the window, the printer's time zone, and whether now is inside it, and judges `outside_window` from the saved window and the clock rather than from the last check

#### Scenario: The window follows the printer's time zone
- **WHEN** the operator sets the printer's time zone, or an install sets it once as the printer time zone requirements say
- **THEN** the update window is read in that zone from the next check on, and keeps no time zone of its own
- **AND** `auto-update.sh --timezone` sets the printer's time zone, and a time zone posted with a window from Fluidd or Valve Oil UI sets it only while the printer is still on UTC
- **AND** the window is kept outside firmware-cleaned configuration and removed by uninstall

#### Scenario: An automatic update keeps a chamber light that was off, off
- **WHEN** an enrolled check is about to install, finish a pending Klipper activation, start a firmware update, or flash boards, and Klipper reports `output_pin caselight` at 0
- **THEN** it records a hold that ends 3 hours later, and while it lasts every Klipper start turns the chamber light off again
- **AND** an ended hold is removed at the next Klipper start, a light that is on or can't be read gets no hold, and a check that holds the light and then changes nothing removes the hold it wrote

### Requirement: An earlier release's updater can read a newer release's package description
A release's package description (`installer/package.yaml`) SHALL load with the package description parser of every published release from 26.11.11.2 on, because an earlier release's update check and Update now load the newly installed package description with their own parser once the install ends. Releases before 26.11.11.2 already reject fields that later releases need.

#### Scenario: An update from an earlier release finishes
- **WHEN** an earlier release's update check or Update now installs a newer release
- **THEN** the run ends successfully, with the newer release's version recorded as installed
- **AND** a reboot the install left pending is handled in that run, as the reboot after host tuning requires

#### Scenario: A description an earlier release can't read fails the checks
- **WHEN** a change gives `installer/package.yaml` a value or field that a published release's parser rejects
- **THEN** `scripts/check_release_manifest_loads.py` fails, naming each such release and its parser's error
- **AND** a set_options patch for an option QIDI's config doesn't have writes its expected value as a string those parsers accept, which this release reads as the option being absent and never writes into a config file

### Requirement: The touchscreen shows the install
From a non-dry-run install or update's first board read until it ends, the installer SHALL hold QIDI's touchscreen app stopped and show a Valve Oil install screen on the panel, and SHALL start the app again when the install ends unless a board or installer operation needs recovery or a QIDI firmware update it started has taken the app over.

#### Scenario: An install on an idle printer
- **WHEN** an install or update, automatic ones included, begins with the touchscreen app running and no print running or paused and no heater on
- **THEN** a watcher that starts the app if the installer ends without doing so is armed before the app is stopped, and the panel shows the install screen before the boards are read
- **AND** restarts of the app that install steps ask for wait, and the app starts once when the install ends, whether it succeeded or failed

#### Scenario: The install starts a QIDI firmware update
- **WHEN** the firmware update the install starts stops the app and shows its own screen
- **THEN** neither the install nor its watcher starts the app, which the update starts when it ends
- **AND** when the update ends without changing anything and the install carries on for the current firmware, the install holds the app and shows its screen again

#### Scenario: A board needs recovery
- **WHEN** the install ends, or its process ends, with a board or installer recovery record present
- **THEN** the app stays stopped, as an unverified board write requires, and the panel says the install didn't finish

#### Scenario: The touchscreen isn't taken
- **WHEN** the run is a dry run, a print is running or paused, a heater is on, the app isn't running, or sudo or the watcher can't be started
- **THEN** the app is left as it was and no screen is drawn
- **AND** the install a QIDI firmware update runs leaves the app stopped under the update's own screen, holding its restarts for the update to start the app

#### Scenario: The Q2's smaller touchscreen
- **WHEN** an install or update holds the touchscreen of a Q2, whose framebuffer is 480x272
- **THEN** the install screen is drawn shrunk to fit it, as the USB installer's screens are
- **AND** QIDI's touchscreen images are not replaced with the still images

#### Scenario: A touchscreen the screens aren't drawn for
- **WHEN** an install or update runs on a printer whose framebuffer is of a size or pixel format the screens aren't drawn for
- **THEN** no install screen is drawn on it, and the install goes on
- **AND** QIDI's touchscreen images are not replaced with the still images, and images an earlier install replaced stay as they are with their restoration

### Requirement: Valve Oil's boot screen
An install SHALL replace QIDI's boot logo with Valve Oil's in a boot partition of the reviewed layout, and SHALL play Valve Oil's boot animation from early in the boot until QIDI's touchscreen app runs. Uninstall SHALL put QIDI's boot logo back.

#### Scenario: A boot partition of the reviewed layout
- **WHEN** an install finds an Android boot image whose id matches its parts and whose resource image holds `logo.bmp` and `logo_kernel.bmp` as full-screen 24-bit BMPs
- **THEN** the partition is saved and its copy verified, both logos are replaced with Valve Oil's in their stored geometry, the id is recomputed, only those blocks are written, logos before the header, and the partition is read back
- **AND** the kernel, the device tree, and every other byte are unchanged
- **AND** a readback that doesn't match writes QIDI's bytes back and the install goes on

#### Scenario: Any other boot partition
- **WHEN** the boot partition doesn't hold such an image
- **THEN** nothing is written, and the install says it kept QIDI's boot logo and why

#### Scenario: Uninstall
- **WHEN** Valve Oil is uninstalled and the partition holds what Valve Oil wrote
- **THEN** QIDI's bytes are written back from the saved partition and verified, and the record and the saved partition are removed
- **AND** a partition changed since Valve Oil wrote it is left as it is

#### Scenario: The boot animation
- **WHEN** the printer boots with the animation installed
- **THEN** it plays from shortly after local file systems are mounted until a touchscreen app process exists, at most 2 minutes, and ends on its first frame, which is the boot logo
- **AND** it draws nothing while a QIDI firmware update or an install shows its own screen, or when the touchscreen app already runs

#### Scenario: The Q2's 480x272 boot screen
- **WHEN** the boot partition's logos are 480x272 and the framebuffer is 480x272, or 800x480 upright or turned
- **THEN** both logos are replaced with Valve Oil's 800x480 logo shrunk by 9/16 to 450x270 and placed at (15, 1), with the margins in its top-left colour, as the installer's screens are drawn on a 480x272 panel, in the stored header, row order, and colour order
- **AND** where the logos' resource entries carry the SHA-1 of their data, those hashes are rewritten for the new logos after the logos are written and before the id, and the device tree's entry is left as it is
- **AND** on a 480x272 framebuffer the boot animation plays shrunk the same way, each frame showing what shrinking the whole frame gives

#### Scenario: A boot partition write that fails or is interrupted
- **WHEN** an install or uninstall writes the boot partition
- **THEN** the saved partition is synced to disk, and a record of what is being written is marked pending before the first block is written, until the partition reads back as written
- **AND** a write or readback that fails writes the same blocks back as they were, reads them back, and puts the record back as it was, and a first install put back so removes its saved partition
- **AND** when they can't be put back, or the write timed out and may still be running, the record stays pending, and the install or uninstall says the partition may be partly written and that running it again puts QIDI's back first
- **AND** the next install or uninstall that finds a pending record over a partition that holds neither QIDI's image nor the one being written puts QIDI's back from the saved partition, after checking its sha256 and length, and reads it back before going on; without a usable saved partition it leaves the partition as it is, names the record and where the saved partition should be, and says to put a copy of QIDI's partition there or delete the record to keep the partition as it is
- **AND** uninstall removes the saved partition only once the partition holds QIDI's bytes

#### Scenario: Boot images whose logos carry hashes
- **WHEN** the boot partition's logo entries carry hashes, as on the Q2
- **THEN** the logo is written only when the partition's sha256 is that of a boot image Valve Oil has checked, the boot image of Q2s that shipped with QIDI firmware `01.01.03.02`, or the record says Valve Oil wrote the partition as it is
- **AND** a Q2 whose factory boot image differs keeps QIDI's logo
- **AND** any other such image is left as it is, and the install says it kept QIDI's boot logo because the boot image isn't one Valve Oil has checked

#### Scenario: A screen of another size
- **WHEN** the boot partition's logos or the framebuffer are of a size other than 800x480, 480x800, and 480x272
- **THEN** the install keeps QIDI's boot logo and says why, as for any other boot partition
- **AND** the boot animation draws nothing on that framebuffer

### Requirement: Install from a USB drive on the touchscreen
Each release SHALL publish one USB drive image that an operator extracts to a USB drive and starts from the touchscreen of any supported printer, without SSH or a network, from QIDI's app's offline update or from the VO screen. It SHALL run the package's install on the touchscreen with the same firmware gate, printer-state checks, backup, rollback, and firmware safeguards as an install started over SSH, and SHALL give the touchscreen back to its app when the operator quits.

#### Scenario: First install from USB
- **WHEN** an operator starts the USB installer on a supported printer without Valve Oil and confirms the summary
- **THEN** the printer ends with the same installed state as an SSH install with the same answers, and the finish screen says what to do next

#### Scenario: Valve Oil takes the touchscreen when QIDI's app restarts
- **WHEN** QIDI's app has installed the drive's package and restarted
- **THEN** the touchscreen shows Valve Oil's starting screen within seconds, before the bundle is unpacked or Klipper is ready, and keeps showing Valve Oil's screens until the operator quits or the run ends
- **AND** QIDI's app starts again when the starting screen can't be drawn, or when the installer ends or never starts without having taken the app over

#### Scenario: Started from the VO screen
- **WHEN** an operator starts the USB installer from the VO screen
- **THEN** the drive's release runs the installer without QIDI's app or its package install, and QIDI's update folder is left as it was
- **AND** the touchscreen shows Valve Oil's starting screen from the moment the VO screen stops until the installer draws its own
- **AND** when the drive's bundle doesn't match its zip's pin, or the installer never takes the touchscreen over, nothing is installed, the VO screen starts again and says why, and the log is on the drive

#### Scenario: One drive for every printer
- **WHEN** the same drive is plugged into a Max 4, a Plus 5, a Smart 5, or a Q2
- **THEN** that printer's offline update page, and its VO screen, offer only the Valve Oil package for that printer

#### Scenario: The Q2's smaller touchscreen
- **WHEN** the USB installer runs on a Q2, whose framebuffer is 480x272
- **THEN** each screen is the 800x480 screen shrunk by 9/16 to 450x270 and centred, without QR codes, and a tap lands on the button drawn under it
- **AND** a screen left untouched for 10 minutes ends the session without choosing any of its buttons, changes nothing more, and returns the touchscreen to QIDI's app

#### Scenario: The installer's screen can't be used
- **WHEN** the installer's first screen can't be drawn with its buttons, or touches can't be read
- **THEN** the installer changes nothing, says why in its log on the drive, and returns the touchscreen to QIDI's app

#### Scenario: A touchscreen of another size
- **WHEN** the hand-off starts on a printer whose framebuffer is of a size or pixel format the screens aren't drawn for, such as a turned 272x480
- **THEN** the launcher stops before it grants sudo, unpacks the bundle, or starts the installer, and removes the hand-off package's record, the copied bundle, and the hand-off's status file
- **AND** its log on the drive gives the screen size, says to install over SSH, and says nothing was changed when the hand-off put the files of QIDI's update folder back, or that the folder was left empty when it didn't
- **AND** QIDI's app keeps the touchscreen

#### Scenario: Printer already has Valve Oil
- **WHEN** an operator starts the USB installer on a printer with Valve Oil installed
- **THEN** the first screen shows the installed version and the drive's version, and offers updating with the install's current settings

#### Scenario: Unsupported firmware or busy printer
- **WHEN** the printer's firmware is unsupported, a print is running or paused, or a heater has a target
- **THEN** the installer changes nothing in the package's managed state, says why on the touchscreen, and returns the touchscreen to the VO screen, or to QIDI's app on a printer without Valve Oil, when the operator quits

#### Scenario: Install finishes
- **WHEN** a USB install finishes
- **THEN** the log is on the drive before the finish screen shows, and the printer restarts when the drive is taken out or the operator chooses to restart with it in
- **AND** when the printer wouldn't start again, the touchscreen says it wasn't restarted and what was found, checks again when the operator taps Try again, and returns the touchscreen to the VO screen, or to QIDI's app on a printer without Valve Oil, without restarting when the operator quits

#### Scenario: Install stops
- **WHEN** a USB install stops with an error
- **THEN** the touchscreen names the step and the error, and says what the install left: nothing changed when it stopped before writing anything, everything put back when its rollback restored the files it wrote, or Valve Oil installed with the step left to run again when it stopped after its state was written

#### Scenario: Older supported firmware with no network
- **WHEN** a USB install runs on a printer whose QIDI firmware the release updates from and the printer has no network
- **THEN** the QIDI firmware update uses the package on the drive once it matches the pinned size and SHA-256, and the install continues as it would after a downloaded update

#### Scenario: A board is not admitted
- **WHEN** a new install from USB finds a board the release does not admit
- **THEN** nothing is installed, and the touchscreen names the board and, on the other printers, shows the printer-support issue link, filled in as an SSH install's is, as a code a phone can scan
- **AND** on the Q2, which shows no code, it says the link is in the log on the drive

#### Scenario: A touchscreen the screens are drawn for
- **WHEN** the USB installer starts on a touchscreen of 800x480, upright or turned, or on the Q2's 480x272
- **THEN** it runs there, and on the Q2's the screens are shrunk to fit

#### Scenario: Older firmware the release doesn't update from
- **WHEN** the USB installer starts on a printer whose QIDI firmware is older than the printer's target firmware and isn't one the release lists, such as a Q2 on `01.01.03.02`, whether or not QIDI's Offline Update emptied the update folder
- **THEN** nothing is installed, and the touchscreen names the firmware the printer runs and the firmware the release supports on it, and says to update the printer to the target firmware with QIDI's update first, then run the drive again

### Requirement: USB installs keep QIDI's update folder
A run started from a USB drive on a supported firmware SHALL leave QIDI's update folder holding QIDI's firmware manifest and board images for that firmware, whether the operator installs, quits, or the run fails.

#### Scenario: Operator quits a USB run
- **WHEN** an operator starts the USB installer on a supported firmware and quits without installing
- **THEN** QIDI's update folder holds QIDI's manifest and board images for the printer's firmware

#### Scenario: The installer doesn't start
- **WHEN** QIDI's app has installed the drive's package but the installer fails to start
- **THEN** QIDI's update folder was already restored before the start was attempted

#### Scenario: Firmware the drive has no files for
- **WHEN** the drive's package runs on a printer whose QIDI firmware the drive carries no files for, and Valve Oil's copy is for that firmware
- **THEN** QIDI's update folder is restored from the copy before the installer is started

#### Scenario: Firmware with no restore set
- **WHEN** the drive's package runs on a printer whose QIDI firmware neither the drive nor Valve Oil's copy has files for, and the installer can't put the folder back from the mirror either
- **THEN** the touchscreen says QIDI's update folder was emptied and how to get QIDI's files back, and nothing else changes
- **AND** it says the firmware isn't supported yet only when the drive's release doesn't list it

### Requirement: Installs ask first and then run unattended
An install started from the touchscreen or over SSH SHALL show the detected printer, QIDI firmware, and installed package version, ask every question that applies, and show one summary of the answers. It MUST NOT change the package's managed state before the operator confirms the summary, and MUST NOT need input from then until the finish screen.

#### Scenario: Operator quits before confirming
- **WHEN** an operator answers some or all questions and quits before confirming the summary
- **THEN** the package's managed state, configuration, and system changes are as they were before the installer started

#### Scenario: Step fails after confirmation
- **WHEN** a step fails after the operator confirmed the summary
- **THEN** the installer applies the same rollback as an SSH install, and the touchscreen names the failed step, says what state the printer is in, and says where the log is

### Requirement: The touchscreen shows install progress
While an install or update holds the touchscreen, whether started from a USB drive, over SSH, or as an automatic update, the screen SHALL show the current step by name, its place among the run's steps, the elapsed time, and how the run was started, with system changes and each board firmware flash as steps of their own.

#### Scenario: Box firmware is flashed
- **WHEN** a touchscreen install flashes a USB Box
- **THEN** the screen names that Box's firmware as the current step for as long as the flash runs

#### Scenario: Automatic update
- **WHEN** an automatic update holds the touchscreen
- **THEN** the screen says the printer is updating itself, from which version to which, and shows the current step

#### Scenario: A touchscreen the screens aren't drawn for
- **WHEN** an install or update holds the touchscreen of a printer whose framebuffer is of a size or pixel format the screens aren't drawn for
- **THEN** no progress screen is drawn on it, and the install goes on

### Requirement: The browser shows install progress
Every install, whether started from a USB drive, over SSH, by Update now, or as an automatic update, SHALL publish its steps, its current step, how it was started, the versions it goes from and to, its log's name, and its result through the status service, so Valve Oil UI can follow it without having started it.

#### Scenario: Install runs
- **WHEN** an install is on a step
- **THEN** the status service reports that step as current among the run's steps, with what the step is doing when the run says

#### Scenario: Installer process ends partway
- **WHEN** the installer's process ends, or the printer reboots, before the install finishes
- **THEN** the status service reports the install as interrupted at the step it was on
- **AND** Valve Oil UI gives a closed SSH session as a likely reason only for an install started over SSH
- **AND** an update whose installer ended while the kernel's out-of-memory killer stopped a process reports that the printer ran out of memory and to restart it

#### Scenario: Uninstall
- **WHEN** the package is uninstalled
- **THEN** the published progress is removed with the status file

### Requirement: Uninstall puts QIDI's board firmware back
Uninstall, from SSH or Valve Oil UI, SHALL put QIDI's stock firmware back on each board this release manages that reports firmware Valve Oil built, before it changes anything else, through that board's `restore` without the `FLASH` prompt. It SHALL leave the QIDI firmware version, and any board firmware Valve Oil didn't build, as they are.

#### Scenario: Boards on Valve Oil's firmware
- **WHEN** the operator uninstalls and the THR, the mainboard, or a USB Box reports Valve Oil's firmware
- **THEN** each of them holds QIDI's stock image, verified by readback, before the uninstall removes anything

#### Scenario: A board can't be restored
- **WHEN** Klipper isn't ready or doesn't report a board, no copy of QIDI's image is found, or the board isn't recognized
- **THEN** that board keeps its firmware, and the uninstall carries on and names the board and the command that restores it

#### Scenario: A write isn't verified
- **WHEN** a board's restore leaves its unverified-write record
- **THEN** the uninstall stops with nothing else changed, until that board's rescue has run

### Requirement: Uninstall from the browser
The status service SHALL start the installed bundle's uninstall when the operator asks from Valve Oil UI, with every question answered by the request, and SHALL refuse while the uninstall would refuse or stop at once. The uninstall SHALL run detached from the service, so it goes on when it stops and removes the service.

#### Scenario: Operator uninstalls from Valve Oil UI
- **WHEN** a marked, same-origin request asks to uninstall, keeping or undoing the OS optimizations
- **THEN** the service runs `~/valve-oil`'s uninstall without questions, undoing the OS optimizations unless kept, and authorizes the host reboot only when it undoes them
- **AND** it reports the run as the service's one job, so Update now and another uninstall are refused while it runs

#### Scenario: The printer can't be uninstalled now
- **WHEN** a print is running or paused, a heater has a target, Klipper is running a command such as a calibration, Moonraker can't say, another installer run holds its lock, a QIDI firmware update hasn't finished, a recovery is recorded, or the installer is missing
- **THEN** the service reports uninstall as unavailable with every reason and refuses the request with them
- **AND** a Klipper halted on an error doesn't stop it, as the uninstall's own idle check lets one through

#### Scenario: The uninstall removes Valve Oil UI
- **WHEN** the status service has stopped answering and Valve Oil UI's version file is no longer served
- **THEN** Valve Oil UI says Valve Oil is uninstalled and leads to Fluidd
- **AND** while the service still answers, Valve Oil UI shows the uninstall's output, and its reason when it stopped

### Requirement: The update check runs when the operator asks
When the operator asks from Valve Oil UI, the status service SHALL run the installed release's update check at once, whether or not the printer is enrolled in automatic updates. That check SHALL only publish what is waiting, as a check without enrollment does. On an enrolled printer it SHALL also publish why the waiting work hasn't run, without finishing a pending Klipper activation or changing the checksum state the next automatic run decides from.

#### Scenario: Checking with automatic updates on
- **WHEN** the operator presses Check now on a printer enrolled in automatic updates while a newer release is published
- **THEN** the release is shown as waiting with why it hasn't been installed yet, and nothing is installed, reconciled, read, flashed, restarted, or done with sudo
- **AND** the next automatic run installs it as it would have without the check

### Requirement: An asked-for check is reported and runs alone
The status service SHALL report while an update check runs, the timer's included, and how the check it started ended. It SHALL refuse to start one while another check, an update, an uninstall, or another installer run is in progress, and SHALL refuse Update now and Uninstall while an update check runs.

#### Scenario: A check that doesn't finish
- **WHEN** the check ends without publishing, as when another installer run holds the lock, or runs for more than 5 minutes and is stopped with everything it started
- **THEN** Valve Oil UI says the check didn't finish and why, until a later check publishes

#### Scenario: Something else is running
- **WHEN** the operator presses Check now while an update check, an update, an uninstall, or another installer run is in progress
- **THEN** the check is refused with every reason

### Requirement: A missing update folder is put back
When QIDI's firmware manifest is missing, an install, an uninstall, the USB installer, and the update check SHALL first put back QIDI's update folder for the firmware QIDI's system package says is installed, from Valve Oil's copy or else from the mirror release `installer/package.yaml` pins, each file matching its pin and owned by root. They SHALL then read the firmware as usual.

#### Scenario: The folder was emptied
- **WHEN** QIDI's update folder has no firmware manifest and QIDI's system package names a firmware the release lists
- **THEN** the folder holds QIDI's manifest and board images for that firmware before the run reads the firmware, and the run goes on as it would have with them
- **AND** the run's log says the folder was put back and where its files came from

#### Scenario: No network
- **WHEN** the folder is put back on a printer without a network and Valve Oil's copy matches the installed firmware
- **THEN** it comes back from the copy

#### Scenario: The folder can't be put back
- **WHEN** QIDI's system package names a firmware the release doesn't list, or no file source answers or matches its pin
- **THEN** nothing is written to QIDI's update folder
- **AND** the run stops or the check fails with a message that QIDI's update folder is empty and how to get QIDI's files back, naming the firmware QIDI's system package reports
- **AND** a dry run says what it would restore and writes nothing

#### Scenario: A manifest is present
- **WHEN** QIDI's update folder holds a firmware manifest
- **THEN** no run changes the folder's files for this reason, whatever the manifest names

### Requirement: Valve Oil keeps a copy of QIDI's update folder
An install SHALL keep a copy of QIDI's firmware manifest and board images for the installed firmware when every file matches a restore set's pins for that firmware, and SHALL replace an earlier copy for other firmware. Uninstall SHALL remove the copy.

#### Scenario: Install on an intact folder
- **WHEN** an install finishes on a printer whose update folder matches a restore set for its firmware
- **THEN** Valve Oil's copy holds that set

#### Scenario: Folder that doesn't match
- **WHEN** an install finds update-folder files that don't match any restore set for the firmware
- **THEN** the earlier copy is kept as it was if it is for the installed firmware, and removed otherwise

### Requirement: QIDI's online updates are blocked while Valve Oil is installed
On a printer whose THR and mainboard are admitted, a normal install or update SHALL patch a reviewed touchscreen executable so that the app does not announce or start QIDI's online update regardless of OS optimization policy. It SHALL NOT stop a USB or mandatory-file update, the way back onto a printer off the network. The patch SHALL change only a recognized reviewed build or this package's patch of it and SHALL keep QIDI's original; an unadmitted USB Box SHALL NOT stop it.

#### Scenario: A package update is started from a USB drive
- **WHEN** a blocked touchscreen app starts an update from a USB drive or a mandatory-update file
- **THEN** the app unpacks and installs QIDI's package as it does without Valve Oil

#### Scenario: The online-update notice is hidden
- **WHEN** install or update blocks a reviewed touchscreen build
- **THEN** that build no longer announces QIDI's online update, and its per-board firmware notices and per-board update still work

#### Scenario: The touchscreen executable is not a reviewed build
- **WHEN** install or update finds a touchscreen executable that is not a reviewed QIDI build
- **THEN** the executable is left unchanged, and the app offers and installs QIDI packages as it does without Valve Oil

#### Scenario: The block is removed
- **WHEN** Valve Oil is uninstalled
- **THEN** QIDI's original touchscreen executable is restored, and the app offers QIDI's online updates as it did before the install

### Requirement: Each release delivers one target QIDI firmware per printer
`installer/package.yaml` SHALL name, for each printer, one target firmware, its package's identity on this project's mirror, and the firmware versions it can be updated from. An install or update on one of those versions SHALL bring the printer to the target firmware and install Valve Oil for it in the same run. Packages MUST come only from this project's mirror and MUST match the pinned SHA-256 before anything on the printer changes.

#### Scenario: Printer on an older supported firmware
- **WHEN** an install or update runs on an idle printer whose firmware the release can update from
- **THEN** the pinned package is downloaded, verified, and installed, the THR and mainboard end on the firmware pinned for the target, and Valve Oil is installed for the target firmware
- **AND** USB Boxes, which QIDI's package removes from `box.cfg` until the touchscreen app finds them again, get their pinned firmware at the next install, or at the next update check on a printer with automatic updates on
- **AND** the firmware manifest and board images in QIDI's update folder are the target package's

#### Scenario: Firmware the release cannot update from
- **WHEN** the printer's firmware is newer than the target or is not listed
- **THEN** the operation is refused before any change, as for any unsupported firmware

#### Scenario: The package cannot be fetched or verified
- **WHEN** the mirror is unreachable, the download does not match the pinned size and SHA-256, or the package is not a flat set of plain files whose manifest and SOC package name the printer and the target firmware
- **THEN** the firmware update does not start, the firmware and boards are left as they are, and nothing from the package runs or is written outside the installer's cache and its unpacking folder
- **AND** Valve Oil is still installed or updated for the printer's current firmware
- **AND** the firmware update stays waiting, with the reason, and is tried again at the next install, or at the next update check on a printer with automatic updates on

#### Scenario: The printer is not safe to update
- **WHEN** a print is running or paused, a heater target is nonzero, Klipper is running a command such as a calibration, free space is short after the cleanup below, the THR or mainboard is not admitted, an earlier board or installer operation needs recovery, or sudo would need a password the detached update cannot ask for
- **THEN** the firmware update does not start, nothing changes for it, the reason is reported and recorded as waiting work, and Valve Oil is installed or updated for the current firmware

#### Scenario: Free space is short
- **WHEN** free space is all that keeps a firmware update from starting, or from continuing once it runs
- **THEN** it first removes files that aren't the operator's and that nothing on the printer reads again: the system journal beyond 50 MB, apt's download cache, the archive the touchscreen's online update leaves in `~/download`, and rotated logs in `printer_data/logs` more than two days old
- **AND** it leaves prints, timelapses, current logs, and QIDI's update folder alone, and checks the free space again

### Requirement: A firmware update survives its own side effects
A firmware update SHALL run independently of the session that started it, SHALL keep its working files where QIDI's package does not delete them, and SHALL record enough to finish after an interruption.

#### Scenario: Started over SSH
- **WHEN** an operator starts an install that includes a firmware update from an SSH session and the session ends
- **THEN** the update continues to completion and its progress and result can be read afterwards
- **AND** the next install from a terminal follows an update still running, or reports the result of one no session saw finish, instead of starting another

#### Scenario: An interactive install
- **WHEN** an interactive install finds a firmware update it can start
- **THEN** it says which firmware it installs, which boards it flashes, that the printer can't be used and must not be powered off while it runs, and roughly how long it takes, and starts the update without asking
- **AND** the operator cannot decline it and install Valve Oil for the older firmware instead
- **AND** an install with `--dry-run` reports the same plan without downloading, stopping, or changing anything

#### Scenario: The touchscreen app is stopped
- **WHEN** the update has stopped the touchscreen app
- **THEN** the screen shows a Valve Oil image saying the firmware is updating and not to power the printer off, upright on each printer's screen, until the app starts again, or the same message as text when the image can't be shown
- **AND** a screen the app had put to sleep is lit for the message

#### Scenario: Power is lost during the update
- **WHEN** the printer restarts with a firmware update unfinished
- **THEN** the update resumes without operator action, and no other installer operation runs until it finishes, except a board's rescue
- **AND** once QIDI's package is installed, the resumed update stops Klipper, the touchscreen, and Moonraker again and flashes the boards without waiting for Klipper, finding the mainboard at its USB position when its new firmware has renamed it
- **AND** while QIDI's update folder still describes the firmware being replaced, it holds no SOC package the touchscreen app's own board update could install
- **AND** a board transfer that cannot be verified keeps that board's rescue record and instructions
- **AND** after a few boots that each stopped partway, the update is recorded as failed and the printer is left running

#### Scenario: A step fails after the printer changed
- **WHEN** installing QIDI's package or flashing a board fails
- **THEN** the update is recorded as failed at that step with what to do next, and a printer warning and the Valve Oil section show it
- **AND** it is continued by the next install or update now rather than at every boot, and only while nothing prints and no heater has a target
- **AND** the screen says the update did not finish while the touchscreen app stays stopped
- **AND** a board's rescue may run only once the update has stopped with that failure
- **AND** after a board write that cannot be verified only Moonraker is started again; after a failure that wrote nothing to a board, Klipper and Moonraker are started again too
- **AND** when the mainboard is left on a version the target firmware's Klipper can't use, the touchscreen is started as well and the result says to run the installer again, and to open a support issue if the mainboard still isn't updated

#### Scenario: A recorded update this release cannot continue
- **WHEN** an install or update finds a firmware update recorded by another release, for another target firmware or in a newer format
- **THEN** a record of which nothing was installed yet is dropped and the release plans its own update, and any other is kept with the command that installs the release that can finish it
- **AND** the installer bundle that release left is not replaced

#### Scenario: QIDI's package needs a config backup
- **WHEN** a firmware update is about to install QIDI's package, which deletes the config folder except six files
- **THEN** it first backs up the config folder, links included, as an install does
- **AND** when the backup can't be made, QIDI's package isn't installed and the update stops at that step, as a failed install of the package does, so the next attempt backs up again

#### Scenario: The operator's saved calibration
- **WHEN** a firmware update installs QIDI's package, which replaces `printer.cfg` and may reset `saved_variables.cfg`
- **THEN** the `SAVE_CONFIG` block from before the update is back in the new `printer.cfg` before the boards are flashed and Valve Oil is installed, with the operator's values over QIDI's and the body changed only as Klipper's `SAVE_CONFIG` would change it, and saved variables QIDI's package reset are back
- **AND** a saved section the new firmware's config no longer has, or an option Valve Oil's install sets, is not carried, and the result names it with the path of the config backup
- **AND** an update resumed after a power loss puts back the calibration captured before QIDI's package first ran, never QIDI's
- **AND** a calibration that can't be restored is reported the same way and doesn't fail the update

#### Scenario: Saved variables QIDI's package copied without quotes
- **WHEN** QIDI's package has added variables to `saved_variables.cfg` whose values Klipper's save_variables loader cannot read, such as `last_load_slot = slot16` or `filepath = `
- **THEN** before Klipper starts, each such value is written back as a string, an empty value as `''`, and every value the loader reads is left as it is
- **AND** the result names the repaired variables, and a file the loader can't read for another reason is left unchanged

#### Scenario: Uninstall after a firmware update
- **WHEN** a firmware update installs QIDI's package, which deletes Valve Oil's installed state with the config folder
- **THEN** the install that follows still holds what the earlier install recorded about the host before it changed it, for every host change that is still as that install left it, and keeps the operator's earlier choices about the optional OS optimizations and AI detection
- **AND** a later uninstall undoes those host changes as it would have before the update
- **AND** a host file QIDI's package replaced is recorded as it is after the package, so uninstall puts back the new firmware's file

#### Scenario: Valve Oil's install for the new firmware fails
- **WHEN** QIDI's package and the boards are done but installing Valve Oil for the target firmware fails
- **THEN** the update ends, every service is started again, and the installer's own recovery and the next install or automatic update apply

### Requirement: Boards receive this project's firmware
A firmware update, an install, and an automatic update SHALL bring the THR on every printer, every USB Box on a printer whose target firmware a Box manifest pins, and the mainboard on the Max 4, to this project's build for the target firmware, without a question and without a per-run option. A board with no build of this project SHALL receive QIDI's image for the target firmware when its version changes. A board already on its pinned image MUST NOT be flashed.

#### Scenario: Board on QIDI's firmware or an earlier build
- **WHEN** a run finds an admitted board on QIDI's firmware or an earlier build of this project
- **THEN** the board is backed up, flashed with the pinned image, and verified by readback, under the same idle, heater, and service-ownership rules as the board scripts

#### Scenario: A board that can't be read
- **WHEN** a dry run, or a run with Klipper not ready, can't read a board whose last record has it on the image an earlier release pinned
- **THEN** the run counts it as unread and to be read before anything is done to it, not as on its pinned image

#### Scenario: The THR was flashed
- **WHEN** a run has moved the THR from QIDI's image to this project's
- **THEN** the saved input shaper calibration stays in effect and a printer warning says to run input shaper calibration, until the operator has

#### Scenario: USB Boxes during a firmware update
- **WHEN** a firmware update's board step runs after QIDI's package has reset `box.cfg`
- **THEN** the update has written `box.cfg` for the USB Boxes connected, in the Q2's layout on a Q2, and the board step flashes and verifies each of them like the THR and the mainboard

#### Scenario: Automatic update
- **WHEN** an enrolled printer's automatic update finds boards that need their pinned image and the printer passes the update checks
- **THEN** those boards are flashed unattended

#### Scenario: Closed-loop motor drivers
- **WHEN** a Max 4 firmware update's target package carries another closed-loop driver version than the installed firmware's, and both drivers report the installed firmware's driver version (or already the target), the expected hardware, and idle
- **THEN** before QIDI's package is installed, with the touchscreen and Moonraker stopped and the motors off, the run sends each driver not on the target QIDI's image, checked against its pinned size and SHA-256, through QIDI's `UPGRADE_MOTOR`, X then Y
- **AND** the command turning the motors off waits up to 10 minutes for Klipper's start-up commands, such as QIDI's Box check, to release the G-code queue
- **AND** a driver counts as updated only once it reports the target version and idle

#### Scenario: Closed-loop drivers not as expected
- **WHEN** either driver reports another version or hardware, or is not idle, before anything was sent
- **THEN** neither driver is sent an image, the rest of the update goes on, and the update's result and the Valve Oil section name the driver with a prefilled support issue, since QIDI's touchscreen firmware page doesn't run while Valve Oil is installed

#### Scenario: A closed-loop driver update fails
- **WHEN** a driver isn't verified after three transfers
- **THEN** the bus is reset with `FIRMWARE_RESTART`, the other driver is not touched, QIDI's package is not installed, every service is started again, and the result gives what to do and a prefilled support issue
- **AND** the next install or "update now" continues the update, sending the image again to a driver the run admitted, even when it no longer reports a version

#### Scenario: Closed-loop drivers in the status
- **WHEN** an update check runs on a Max 4 that is on the release's QIDI firmware
- **THEN** the status lists the closed-loop drivers with the version Klipper reports, up to date on the target package's version and otherwise held on their firmware
- **AND** the check sends the drivers nothing

#### Scenario: Smart 5 boards
- **WHEN** an install runs on a Smart 5 on its target firmware
- **THEN** its THR is read and brought to the same image as on the other printers, and each USB Box to the same Box build as on the other printers
- **AND** its i.MX RT mainboard is not read, flashed, or listed among the boards, and the mainboard firmware tool stops on it without touching it

#### Scenario: Q2 boards
- **WHEN** an install runs on a Q2 on its target firmware
- **THEN** its THR is read and brought to the same image as on the other printers, and each USB Box to the same Box build as on the other printers
- **AND** its mainboard is not read, flashed, or listed among the boards, and keeps QIDI's firmware

### Requirement: Board images follow the printer's board manifests
Each board's image SHALL come from the one board manifest that pins it for the printer's target firmware, and QIDI's image that a board falls back to or is restored to SHALL be the one the printer's own firmware carries. A board that no manifest pins for the printer's target firmware SHALL NOT be read or flashed.

#### Scenario: A board with no manifest for the printer
- **WHEN** a run finds a printer whose target firmware has no manifest for one of its boards
- **THEN** that board is neither read nor flashed, and the other boards are handled as usual

#### Scenario: A printer whose Box no manifest pins
- **WHEN** install, an update check, a firmware update, or `box-firmware.sh` runs on a printer whose target firmware no Box manifest pins, including one whose installed firmware the release doesn't list
- **THEN** no USB Box is read, flashed, restored, or rescued, and no Box firmware warning or waiting Box flash is raised for it
- **AND** a board record written while the Box was managed no longer counts once the release doesn't manage it
- **AND** `box-firmware.sh` tells the printer from QIDI's firmware manifest, or without a readable one from the firmware recorded at install; with neither it runs as on a printer whose Box is pinned, where a Box image the release doesn't admit is still refused before any write

#### Scenario: Which boards a printer's target firmware pins
- **WHEN** the release's board manifests are checked against `installer/package.yaml`
- **THEN** every printer's target firmware has a THR image pinned, and a USB Box image is pinned for every printer whose target package carries the Box firmware a Box manifest is built from or a Box image that manifest lists for that firmware
- **AND** a Box manifest lists a carried image only for a target firmware whose package carries that image's version, and pins its build for that firmware
- **AND** a mainboard image may be left unpinned, as the Smart 5's and Q2's are

### Requirement: New installs require admitted boards
A new installation SHALL read the THR, the mainboard where the release manages it, and every configured USB Box where the release manages it, without erasing, and SHALL be refused before any change when a bootloader or firmware is not admitted by the release, or when a board can't be read.

#### Scenario: A board is not admitted on a new install
- **WHEN** a new install finds a board whose bootloader or firmware the release does not admit
- **THEN** nothing is installed, the board is not reset or programmed, and its shareable report is kept
- **AND** the output gives a link to the printer-support issue form with the printer, firmware, Box setup, printer details, and that report already filled in

#### Scenario: A board is not admitted on an existing install
- **WHEN** an update runs on an existing installation with a THR or mainboard the release does not admit
- **THEN** the installation is updated without firmware delivery and without a QIDI firmware update, and a printer warning names the board and the issue link
- **AND** QIDI's package updates are blocked on the touchscreen, as on a printer whose boards are admitted, so a QIDI update can't take the printer to firmware no release supports
- **AND** once a release admits the board, the next install or automatic update delivers firmware

### Requirement: USB Boxes connected after install are brought up to date
The update check SHALL notice a configured USB Box that is not on its pinned firmware without stopping any service, from the version Klipper reports for it and what the last read of that Box found. Only an enrolled check on a printer that passes the update checks MAY stop services, to read a Box it has not read at the version it reports and to flash it.

#### Scenario: Admitted Box on QIDI's firmware
- **WHEN** an enrolled printer's update check finds an admitted USB Box on recognized QIDI firmware and the printer passes the update checks
- **THEN** that Box is flashed and verified in that run, whether or not a new release is installed
- **AND** on a printer that is not enrolled, a printer warning says to run the installer

#### Scenario: Box with firmware the release does not recognize
- **WHEN** a USB Box has an admitted bootloader and firmware the release does not recognize
- **THEN** the Box is left unchanged with a printer warning that gives the filled-in issue link, and a release that recognizes it flashes it
- **AND** when the Box reports a version other than the one the target firmware carries, the warning names both versions and says a release that supports what the Box runs updates it

#### Scenario: Box with a bootloader the release does not admit
- **WHEN** a USB Box has a bootloader the release does not admit
- **THEN** the Box is left unchanged, a printer warning says what to do and gives the filled-in issue link, and firmware delivery continues for the rest of the printer
- **AND** when the Box reports a version other than the one the target firmware carries, the warning names both versions and says a release that supports what the Box runs updates it
- **AND** update checks don't read that Box again until it reports another version or a release admits what was found

#### Scenario: Box restored to QIDI's firmware
- **WHEN** the operator has run `box-firmware.sh restore` on a Box
- **THEN** update checks leave that Box on QIDI's firmware until the next release is installed

### Requirement: Pending work is shown wherever the operator looks
While a release, a firmware update, or a board flash is waiting, `vo_printer_warnings.warnings` SHALL list it without a Klipper restart, and Fluidd and Valve Oil UI SHALL show a Valve Oil section with the installed release, the printer's QIDI firmware, each board's firmware, and what is waiting. A waiting release is either a newer one or the installed release installed again, and SHALL be shown as which it is.

#### Scenario: Automatic updates are off
- **WHEN** the update check finds a newer release or a firmware update on a printer that is not enrolled
- **THEN** nothing is installed, and the warning says an update is waiting and that the installer has to be run

#### Scenario: Automatic updates are on
- **WHEN** the update check finds the same on an enrolled printer that cannot update yet
- **THEN** the warning says an update is waiting and why it has not run

#### Scenario: Valve Oil has to be installed again
- **WHEN** the update check finds the installed release no longer installed as it installs it, such as after QIDI's package emptied the config folder
- **THEN** the warning and the Valve Oil section say that Valve Oil needs to be installed again, without naming it as a newer release
- **AND** an install of that release ends the wait without waiting for the next check

#### Scenario: Only authorized same-origin requests change settings
- **WHEN** a client reads the Valve Oil section's data or changes a setting in it
- **THEN** the request is served only under the same authorization and same-origin rules as the add-ons route

#### Scenario: A dev build is named and its failing check is not reported
- **WHEN** the installed release was installed from a dev bundle
- **THEN** the Valve Oil section marks the release as a dev build with its commit
- **AND** a failed update check is not reported there, while a release build's failed check is

#### Scenario: Finished updates do not stay forever
- **WHEN** an update has finished
- **THEN** its result is shown until the operator closes it, and a successful result for at most a day after it finished
- **AND** a failed or stopped result stays until it is closed or a later update replaces it, and an install of Valve Oil that finishes after it, however it was started, replaces it with the install's result

#### Scenario: A problem is reported with a support bundle
- **WHEN** the operator chooses to open an issue from Valve Oil UI's Report a problem or its Diagnostics fault check
- **THEN** a dialog says the support bundle will be downloaded and must be attached to the issue, and offers its download
- **AND** the issue can't be opened from the dialog until its download has been asked for and has finished, whether or not it succeeded
- **AND** this project's bug report form then opens with the printer, its details, and the install channel filled in
- **AND** the browser downloads a support bundle holding the newest part of `klippy.log` and `moonraker.log` and of their last rotated copies, the Box link log, the kernel's messages about USB devices, hubs, and drives and its warnings and errors since the printer started, each of its out-of-memory reports whole, what the board firmware tools printed and reported in their three newest runs, the printer's Klipper config files, the last print's record and its slicer settings, the printer's uptime, load, free disk space, and service states and restarts, the last Update now, add-on change, and QIDI firmware update logs, the USB hand-off's log, the newest install and uninstall logs, Valve Oil's status, and the printer details
- **AND** the bundle is fetched under the same authorization as the section's data, one at a time, and changes nothing on the printer
- **AND** the form's logs field says the bundle was downloaded to the browser's downloads folder and asks for it to be attached

#### Scenario: The support bundle is downloaded on its own
- **WHEN** the operator chooses to download the support bundle from Valve Oil UI's Report a problem or its Diagnostics fault check
- **THEN** the browser downloads the same support bundle, and no issue opens

#### Scenario: The update folder can't be read
- **WHEN** the update check can't read the printer's QIDI firmware because QIDI's update folder is empty and couldn't be put back
- **THEN** the Valve Oil section says QIDI's update folder is empty and how to get QIDI's files back, instead of saying the installed state or firmware couldn't be read

### Requirement: A firmware update keeps the operator's config changes
A firmware update SHALL put back what the operator changed in `printer_data/config` that QIDI's package deleted or replaced. It SHALL judge the change against QIDI's stock config for the firmware being replaced, and SHALL never carry as the operator's a value, line, or deletion that Valve Oil made. It SHALL finish this before the saved calibration is restored.

#### Scenario: The operator's own files
- **WHEN** a firmware update installs QIDI's package, and the config folder held regular files that QIDI's stock config for the replaced firmware doesn't have, such as the operator's macros, Shake&Tune's results, or Valve Oil's bed soak and Shake&Tune results
- **THEN** each is back at its path with its contents
- **AND** files the package keeps, Valve Oil's own files, and files Klipper, Moonraker, or QIDI's software regenerate are left as the update leaves them

#### Scenario: Sections and options the operator added or changed
- **WHEN** the operator had added a section, such as `[skew_correction]` or `[shaketune]` in `printer.cfg` or `[spoolman]` in `moonraker.conf`, or had added or changed an option in one of QIDI's Klipper or Moonraker config files, compared with QIDI's stock file for the replaced firmware
- **THEN** after the update, the new firmware's file has the added section whole and the operator's value for each such option, including where QIDI's new stock file ships a different value
- **AND** everything else in the file is QIDI's new stock content
- **AND** the saved calibration restore that follows treats a section brought back this way as present in the new firmware's config, so its saved profiles, such as `skew_correction <name>`, are carried too

#### Scenario: Valve Oil's own changes are not the operator's
- **WHEN** a value in the replaced file is one Valve Oil's install sets for that option on the printer being updated, a line is one Valve Oil's install adds, or a section is missing because Valve Oil's install deleted it
- **THEN** it is not carried, and the install for the new firmware applies Valve Oil's changes as it would to QIDI's stock file
- **AND** an option the operator changed to a value Valve Oil doesn't set on that printer stays the operator's after that install, also where Valve Oil sets that value on another printer, such as a Max 4's `max_velocity` of 500, the Q2's top speed
- **AND** a printer's values are found by its own firmware, never by a QIDI version number another printer shares, as the Plus 5 and Smart 5 share 01.01.02.01

#### Scenario: Changes that are not carried
- **WHEN** the operator had removed a section or option from QIDI's stock config, had changed a section the new firmware's file no longer has, had edited a QIDI file that isn't Klipper or Moonraker config, or no stock config exists for the replaced firmware
- **THEN** that change is not applied, the update doesn't fail because of it, and the result names each one with the path of the config backup
- **AND** the result lists what was carried back

#### Scenario: A resumed update
- **WHEN** a firmware update resumes after a power loss or a failed attempt at installing QIDI's package
- **THEN** it carries back the config from the backup taken before QIDI's package first ran, never files QIDI's package installed

### Requirement: How often the check asks for a new release
The update check SHALL ask GitHub for the selected feed's latest release only as often as the operator chose in Valve Oil UI or on the VO screen, every hour, 6 hours, 12 hours, day, week, or 30 days, and every 6 hours by default, which installs and updates keep. Check now SHALL always ask.

#### Scenario: Between checks
- **WHEN** the hourly run comes before the chosen time since GitHub last answered
- **THEN** it doesn't ask GitHub, and still shows the waiting release and does the rest of its work
- **AND** Last checked stays when GitHub was asked

#### Scenario: GitHub out of reach
- **WHEN** a run that asks GitHub gets no answer
- **THEN** the check says it couldn't check, and each hourly run asks again until GitHub answers

#### Scenario: A release waits on an enrolled printer
- **WHEN** automatic updates are on, a release is waiting, and a run comes inside the update window
- **THEN** the run asks GitHub, so a release published since the last answer is the one installed

#### Scenario: The update feed changes
- **WHEN** the operator turns experimental updates on or off
- **THEN** the next run asks GitHub, whatever the chosen time

### Requirement: A waiting release shows what changed
When a release newer than the installed one is waiting, Valve Oil UI and the VO screen SHALL list the What's Changed lines of each GitHub release after the installed one up to it, newest first, without their authors, and Valve Oil UI SHALL link each line to its pull request. The check SHALL read them before it takes the installer lock, only when it asked GitHub for the latest release.

#### Scenario: Several releases behind
- **WHEN** the printer runs a release three releases behind the latest
- **THEN** both Updates screens list the three releases' changes, newest first, leaving out a release whose notes are empty

#### Scenario: GitHub doesn't answer for the notes
- **WHEN** the notes can't be read from GitHub
- **THEN** the screens keep the notes last read, and the check does everything else as it would have

#### Scenario: Notes written after the release
- **WHEN** a release is published before its notes are written
- **THEN** the screens list the notes once a later check that asks GitHub reads them

#### Scenario: Far behind
- **WHEN** the printer is more than 30 releases, or 200 lines of changes, behind
- **THEN** the list stops there, and Valve Oil UI links GitHub's page of every change while the VO screen says more changes are on GitHub

#### Scenario: Nothing to show
- **WHEN** no newer release is waiting, the printer follows experimental updates, or the check has never read any notes
- **THEN** neither screen shows a list of changes
