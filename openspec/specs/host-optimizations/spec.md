# host-optimizations Specification

## Purpose

The changes Valve Oil makes to the printer's Linux host and Moonraker, how each is recorded and undone, and the native
program Valve Oil's services run from.

## Requirements

### Requirement: Recoverable host optimization
Every install and update SHALL apply the host OS optimizations without asking the operator about them, persist that policy, preserve recoverable preimages, and commit an install's or update's configuration only together with its host changes. System optimizations SHALL remain available through the same packaged install, update, and uninstall flow without requiring a separate package or operator command.

#### Scenario: Every install and update applies the OS optimizations
- **WHEN** an install, `--yes` install, automatic update, or already-current automatic-update check runs while the printer is idle
- **THEN** it applies the OS optimizations even when an earlier install recorded declining them, and records them as enabled

#### Scenario: The unauthenticated ADB root shell is off the network
- **WHEN** install, update, or automatic-update reconciliation applies the OS optimizations
- **THEN** QIDI's ADB daemon no longer listens on any network after the operation or after reboot, and a running `usbdevice.service` keeps serving ADB on the board's USB port
- **AND** a `usbdevice.service` an earlier package version stopped and disabled is put back to its recorded state once the network port is closed, and leaves the restoration record
- **AND** uninstall reopens the network port only when the operator accepts restoring the OS optimizations

#### Scenario: Enabled policy reconciles only recognized host state
- **WHEN** system optimizations are enabled
- **THEN** each declared operation validates its live preconditions before mutation
- **AND** installer-owned drift is reconciled without replacing first restore preimages
- **AND** unowned, unknown, or user-modified state is preserved and reported
- **AND** operation failure rolls back journaled host work; in an install or update the configuration is put back with it, and a reconciliation leaves the installed configuration as it is
- **AND** incomplete host compensation retains a recovery blocker and does not report the overall operation as complete
- **AND** host backups are flushed to storage before a journal or installed state names them
- **AND** a host backup that is missing or no longer matches its recorded hash is never restored and never blocks recovery, install, or uninstall; the file it backed up keeps what it has
- **AND** when compensation fails, the reported error names the failure that started it as well as the compensation's own failure, and the retained recovery record keeps that original failure, so the later run that finishes or retries the compensation reports it too

#### Scenario: A stopped run never blocks the next
- **WHEN** an install or uninstall stops at any point without its rollback, from a power cut, a restart, or the SSH session closing
- **THEN** running it again finishes it and leaves the printer as a run that never stopped would
- **AND** a hangup of the terminal does not stop a run; its terminal output is dropped and it goes on to its end and its log
- **AND** a new install records that it started before its first change and clears the record once its state is written; Valve Oil's files with that record and no state are finished as its own, never reset as a hand-copied install, and count as an existing installation; uninstall then says to finish the install first
- **AND** a section delete found already applied with no record of its original records QIDI's section text from the bundled stock config, and uninstall puts that text back for a record that holds only the section's hash, or leaves the section deleted when the bundle has no copy
- **AND** uninstall goes on when the managed tree is already removed
- **AND** a pending Klipper restart whose record can't be read or no longer matches the files restarts Klipper and clears the record
- **AND** an earlier run's saved-variable check that no longer matches Klipper is reported and cleared, while the run that saved the values still fails on a mismatch
- **AND** a host journal that can't be read or acted on is set aside unchanged, and one whose rollback fails is retried by the next runs and set aside after the third attempt, leaving the host as it is
- **AND** an invalid legacy ledger migration journal is dropped without removing anything it names
- **AND** while migrating names from before 26.11.22.3, an active earlier automatic-update or firmware-update service that started the installer is left in place until it exits; inactive earlier service files are retired, including the automatic-update timer and service that releases before 26.11.15.1 wrote without a marker, when their text is exactly what such a release wrote

#### Scenario: Uninstall follows the operator's host-state decision
- **WHEN** uninstall finds host restore preimages
- **THEN** it reverts only unchanged installer-owned targets: always for host changes that normal install makes independently of optional OS optimization policy, and for optional OS optimizations only when the operator accepts restoration
- **AND** the operator is asked only when optional OS optimizations have restore preimages
- **AND** targets already at their retained preimages are left unchanged
- **AND** user-modified files, symlinks, assets, or service states are preserved and reported
- **AND** declined restoration or explicit keep policy leaves optional OS optimizations unchanged
- **AND** before its idle check and pending Klipper restart, uninstall, like install, waits a bounded time for Moonraker to report printer state again, since restoring Moonraker source restarts it

#### Scenario: Host restore records outlive a QIDI update outside Valve Oil
- **WHEN** a QIDI update from a USB drive, the touchscreen, or a firmware zip deletes the installed state with the config folder and leaves host changes in place, and the install command runs again
- **THEN** the install recovers, for each host change it has no restore preimage for, the newest earlier record of it, from the copy kept in printer_data outside the config folder or from the configuration backups newer than the newest uninstall's, read before the install prunes them, while the host is still as that earlier install left it, as the install after a Valve Oil firmware update does
- **AND** a file under one of Valve Oil's own names that no earlier record accounts for is recorded as created by Valve Oil
- **AND** a recovery that fails leaves the record as it was and never stops the install or uninstall
- **AND** uninstall recovers the same way before it restores host state, so an installation recorded before this rule existed is also returned to its preimages, and uninstall removes the kept copy

#### Scenario: Changed services restart once
- **WHEN** an install, update, uninstall, or host recovery changes files that a running service loads
- **THEN** every change in the operation is in place before any service restarts, and each changed service restarts once
- **AND** adding or removing package services reloads systemd once, before those restarts, rather than once per service
- **AND** a failed restart that a change requires fails the operation like any other host-operation failure
- **AND** after restarting Moonraker, the installer waits a bounded time for Moonraker to answer and then restarts the VO screen, or QIDI's app on a printer without it, so the app does not keep showing a Moonraker outage
- **AND** a Klipper restart already pending for source activation stands in for the host change's own Klipper restart
- **AND** a step that rollback cannot undo, such as retiring QIDI bundle patches once the package Fluidd is served, runs only after the restarts before it succeed

#### Scenario: Host changes report their progress
- **WHEN** an install, update, or uninstall applies or restores host changes
- **THEN** they say the step can take a few minutes, install and update name each change as they apply it, and every operation names each service as it restarts it

#### Scenario: Synchronous root writes are repaired first
- **WHEN** enabled OS optimizations repair QIDI's Rockchip service that remounts the root filesystem with `sync`
- **THEN** the repair runs before the other host changes in the operation, so their file writes are not synchronous
- **AND** its recovery record survives the later host changes until the installed state records the repair, so an interruption before then still rolls it back

#### Scenario: Reconciliation retains bounded recovery state
- **WHEN** repeated checks find host optimizations already current
- **THEN** installer recovery-state size and restoration-backup count do not grow with the number of checks
- **AND** first restoration preimages and unresolved transaction or reboot evidence remain available
- **AND** previously installed host ledgers remain recoverable when their historical action records are compacted

#### Scenario: Host reboot is deferred until safe
- **WHEN** an applied operation requires a host reboot
- **THEN** the requirement is persisted without embedding executable commands
- **AND** reboot is scheduled only after successful transaction completion and a fresh idle-printer check, and for uninstall only with explicit authorization
- **AND** later execution clears the requirement only after post-boot verification succeeds
- **AND** dry-run, active, or unknown printer state performs no reboot

### Requirement: Host records follow Valve Oil's own files
An install, update, or automatic-update check SHALL take a host file whose record holds a different hash back as Valve Oil's only when the file is byte for byte what a Valve Oil build wrote at that path over the original the record keeps, and SHALL otherwise preserve and report it as modified by the operator.

#### Scenario: A record left by a restore is repaired
- **WHEN** the installed state records an earlier build's hash for a host file Valve Oil changed, and the file is exactly what the installing build, a release or dev build from 26.11.22.3 up to the merge of #610, for Moonraker's `spoolman.py` any release, or the record copy kept in `printer_data` says Valve Oil wrote there over the same original
- **THEN** the run records the file as Valve Oil's, replaces it with its own build's file as for an unchanged one, and keeps the record of what was there before Valve Oil
- **AND** it prints one line per repaired file naming it, and a dry run says which records it would repair
- **AND** the next run finds nothing to repair, and uninstall puts back QIDI's originals and removes Valve Oil's files

#### Scenario: A file a release doesn't recognize keeps its record
- **WHEN** a run finds a host file an earlier release changed, still as that release left it, and its own change doesn't recognize the file
- **THEN** it leaves the file and its record as they are, and says so
- **AND** a later run whose change recognizes the file updates it
- **AND** where the record was rebuilt from what was there, the file is recorded as unsupported instead, so uninstall leaves it

#### Scenario: A file the operator changed stays theirs
- **WHEN** such a file matches no Valve Oil build
- **THEN** the run leaves it and its record as they are and reports it as modified after install and preserved
- **AND** uninstall leaves it in place

### Requirement: Recoverable Moonraker metadata optimization
Normal install and update SHALL apply recognized Moonraker metadata optimizations independently of optional OS optimization policy, retain original source preimages, and preserve unrecognized or operator-modified source.

#### Scenario: Multi-plate 3MF metadata follows the selected plate
- **WHEN** Valve Oil's metadata extractor reads a `.gcode.3mf` archive
- **THEN** G-code, metadata, and thumbnail selection use its valid selected plate index
- **AND** missing or invalid plate metadata falls back to plate 1

#### Scenario: File metadata names the filaments a print uses
- **WHEN** Valve Oil's metadata extractor reads a `.gcode.3mf` archive whose selected plate lists its filaments in the slice information
- **THEN** `used_extruders` holds those filaments as zero-based tools, whatever the plate's `plate_N.json` lists
- **AND** a plate without filaments in the slice information keeps the `plate_N.json` list
- **AND** a G-code file without a `; used_extruders` line names every filament its `; filament used [mm]` footer gives a nonzero length

#### Scenario: 3MF prints start on the sliced plate
- **WHEN** a print of a `.gcode.3mf` archive is started without a plate number, such as from Fluidd, a history reprint, or the job queue
- **THEN** the plate selected in the archive's slice information is printed, the same plate its metadata describes
- **AND** an explicit plate number from the request is used unchanged, and non-3MF files and archives without valid plate information use plate 1

#### Scenario: Unchanged archives reuse persistent metadata
- **WHEN** startup observation or upload handling encounters a 3MF with cached metadata matching its size, modification time, extractor stamp, and object-processing policy
- **THEN** extraction is skipped without changing cached thumbnails or last-printed fields
- **AND** new, changed, unstamped, or invalidated archives remain eligible for extraction
- **AND** an unavailable extractor never validates a cached archive

#### Scenario: Mixed metadata requests complete without a stuck queue
- **WHEN** G-code and 3MF requests share a pending metadata queue
- **THEN** both entrypoints use the same cache-aware worker
- **AND** a request that becomes valid while queued is removed and its waiter released
- **AND** exhausting extraction retries is not treated as a successful metadata refresh and does not prevent later requests from completing

#### Scenario: Manual 3MF rescans use archive-aware extraction
- **WHEN** an operator requests a metadata rescan for a 3MF within the G-code root
- **THEN** the archive is explicitly re-extracted through the shared metadata queue, or the request joins extraction already pending for that archive
- **AND** existing QIDI thumbnail files are not deleted
- **AND** extraction failure returns an error and preserves prior metadata
- **AND** escaped, reserved, and missing archive paths are rejected before extraction
- **AND** ordinary G-code rescan behavior remains unchanged

#### Scenario: File-manager deployment remains reversible
- **WHEN** recognized file-manager source requires the cache patch
- **THEN** the installer validates the reviewed metadata class and metascan handler before backup, preserves unrelated source and line endings, and replaces the file atomically
- **AND** source changes require a successful Moonraker restart; restart failure compensates the file change or retains a recovery blocker
- **AND** repeated reconciliation retains the first restore preimage without accumulating backups
- **AND** uninstall restoration reverts only the unchanged installed file; concurrent changes and operator drift are preserved
- **AND** the print-start plate selection is deployed the same way to Moonraker's Klippy API source, which is left unchanged when unrecognized
- **AND** the used-filament extraction is deployed the same way to Moonraker's metadata extractor after its plate selection, and is left unchanged when the extractor is unrecognized

### Requirement: Moonraker fixes module
The installer SHALL install the package's Moonraker fixes module into QIDI's Moonraker virtualenv, with a path file that imports it when Moonraker's Python starts, without changing any file QIDI installed, and SHALL keep the change reversible.

#### Scenario: Module is added to QIDI's virtualenv
- **WHEN** QIDI's Python 3.9 Moonraker virtualenv exists
- **THEN** the installer writes the module, and only once the module is in place writes the path file that imports it
- **AND** Moonraker restarts once, and again when a later package version changes the module

#### Scenario: Missing or foreign state is left alone
- **WHEN** the virtualenv is missing, or a file exists at either path without the package's marker line
- **THEN** the installer leaves it unchanged and never writes a path file that imports a module that is not in place

#### Scenario: Module deployment remains reversible
- **WHEN** uninstall finds the package's path file and module
- **THEN** it removes the path file, then the module, and restarts Moonraker, leaving QIDI's virtualenv as it was
- **AND** a file changed after install is preserved and reported

### Requirement: Moonraker speedup packages
The installer SHALL make the `msgspec` and `uvloop` packages that QIDI's Moonraker already uses when importable available to it, and the same packages to QIDI's Klipper for Valve Oil's status encoding, from pinned, checksum-verified wheels in the release bundle, without replacing anything in QIDI's Moonraker or Klipper virtualenv, and SHALL keep the change reversible.

#### Scenario: Packages are added beside QIDI's virtualenv
- **WHEN** the bundle carries the pinned wheels and QIDI's Python 3.9 Moonraker virtualenv exists
- **THEN** the installer extracts the verified wheels into a package-owned directory marked with their checksums, and only then adds a path file to the virtualenv that points at it
- **AND** Moonraker restarts once; a Moonraker that does not answer after the restart rolls back the path file and the directory
- **AND** when QIDI's Python 3.9 Klipper virtualenv exists, a second path file adds the same directory to it and Klipper restarts once
- **AND** an update with different wheels replaces the directory whole, and a later failure in the same operation brings back the replaced one

#### Scenario: Missing or foreign state is left alone
- **WHEN** the bundle has no wheels, a virtualenv is missing, the directory exists without the package's marker, or an existing path file is not the package's
- **THEN** the installer leaves them unchanged, never points Moonraker or Klipper at packages that are not in place, and installs nothing else for this change

#### Scenario: Speedup deployment remains reversible
- **WHEN** uninstall finds the package's path files and directory
- **THEN** it removes the unchanged path files, then the package-owned directory, and restarts Moonraker and Klipper, leaving QIDI's virtualenvs as they were
- **AND** a directory that lost the package's marker or a path file changed after install is preserved and reported

### Requirement: Klipper and Moonraker come back after exiting outside systemd
Normal install and update SHALL make systemd start Klipper and Moonraker again when their processes exit without systemd stopping them, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: A process that exits outside systemd comes back
- **WHEN** Klipper's or Moonraker's process exits, including cleanly, without systemd stopping it
- **THEN** systemd starts it again after the unit's restart delay instead of reporting the unit active with no process
- **AND** applying or removing this behavior does not restart either service
- **AND** stopping the service through systemd still leaves it stopped

#### Scenario: Operator unit changes are preserved
- **WHEN** a file already exists at the package's drop-in path without the package marker
- **THEN** install and update leave it unchanged and report it
- **AND** uninstall removes only an unchanged package drop-in

### Requirement: QIDI's camera setup waits for the camera
Normal install and update SHALL make QIDI's boot-time camera setup for crowsnest (`makerbase-webcam.service`) run only once the camera's `-video-index0` device link exists, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: Camera link appears after the by-id directory
- **WHEN** at boot `/dev/v4l/by-id/` gains another link of the camera before its `-video-index0` link
- **THEN** QIDI's script runs after the `-video-index0` link exists, so it writes that link, not an empty path, into the crowsnest `device:` setting

#### Scenario: No camera link appears
- **WHEN** no `-video-index0` link exists within 30 seconds of the unit starting
- **THEN** QIDI's script does not run and `crowsnest.conf` is unchanged

#### Scenario: Applying the change
- **WHEN** install or update adds or changes the drop-in
- **THEN** it takes effect at the next boot without running QIDI's script or restarting crowsnest

#### Scenario: Operator unit changes are preserved
- **WHEN** a file already exists at the package's drop-in path without the package marker
- **THEN** install and update leave it unchanged and report it
- **AND** uninstall removes only an unchanged package drop-in

### Requirement: The camera captures fully only while it is watched
Normal install and update SHALL have the camera capture about one frame a second while no stream viewer is connected and no print with Moonraker's timelapse enabled is running, and capture at its configured rate otherwise, independently of optional OS optimization policy. Uninstall SHALL put back only what Valve Oil changed that is still as Valve Oil left it.

#### Scenario: Nobody watches
- **WHEN** no stream client is connected to the camera and no print with the timelapse enabled is running
- **THEN** the camera captures about one frame a second, and a snapshot returns the latest frame captured

#### Scenario: A viewer streams
- **WHEN** Fluidd, Valve Oil UI, or another client opens the camera stream
- **THEN** the camera captures at its configured rate while the stream stays open

#### Scenario: Timelapse frames are current
- **WHEN** a print is printing and Moonraker's timelapse is enabled
- **THEN** the camera captures at its configured rate, so each timelapse frame shows the printer as it is when the frame is taken
- **AND** after the print stops printing, or when the timelapse is off, the camera goes back to about one frame a second while nobody watches

#### Scenario: QIDI's camera entry streams
- **WHEN** Moonraker's camera entry is still QIDI's `qidi` entry for the printer's camera, with QIDI's snapshot-polling viewer
- **THEN** install switches its viewer to the MJPEG stream, so every client that follows the entry gets full frame rate
- **AND** a camera entry the operator renamed, pointed elsewhere, or gave another viewer is left as it is
- **AND** uninstall puts QIDI's viewer back only while the entry still has the viewer install set

#### Scenario: The flag goes in and comes out
- **WHEN** QIDI's `crowsnest.conf` camera section has no `custom_flags`
- **THEN** install adds `custom_flags: --slowdown`, and uninstall removes it while it still holds that value
- **AND** `custom_flags` the operator set, before install or after it, are preserved and reported as user-modified
- **AND** crowsnest restarts after install or uninstall only when its running streamer differs from `crowsnest.conf`, never during a print, and a restart that fails or is left for later doesn't fail the run

### Requirement: QIDI's Wi-Fi starts whenever wlan0 exists
Normal install and update SHALL make QIDI's Wi-Fi service (`makerbase-wlan0.service`, `wpa_supplicant` on `wlan0`) wait for `wlan0` without giving up, and start whenever `wlan0` appears, on every supported printer, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: The Wi-Fi driver is slow at boot
- **WHEN** `wlan0` appears later in boot than QIDI's service first starts
- **THEN** `wpa_supplicant` starts once `wlan0` exists, without hitting the service's start limit

#### Scenario: wlan0 goes away and comes back
- **WHEN** `wlan0` disappears while the printer runs, as when the Wi-Fi driver is reloaded, and then appears again
- **THEN** `wpa_supplicant` starts again without the operator starting it

#### Scenario: Applying the change
- **WHEN** install or update adds or changes the drop-in or the udev rule
- **THEN** they take effect at the next boot or the next time `wlan0` appears, without restarting Wi-Fi during the install

#### Scenario: Operator files are preserved
- **WHEN** a file already exists at the package's drop-in or rule path without the package marker
- **THEN** install and update leave it unchanged and report it
- **AND** uninstall removes only unchanged package files

### Requirement: The Ethernet address is set once at boot
Normal install and update SHALL have QIDI's Ethernet address setup (`makerbase-mac.service`) give `eth0` its fixed address once, before the network starts, instead of reading it every 2 seconds, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: The printer keeps its address
- **WHEN** the printer starts
- **THEN** `eth0` has the address QIDI's script gives it before it first asks the router for an IP address
- **AND** nothing keeps running once the address is set

#### Scenario: Applying the change
- **WHEN** install or update adds or changes the drop-in
- **THEN** QIDI's script stops at once, and an `eth0` that already has its address stays connected

#### Scenario: Any version of QIDI's script
- **WHEN** the printer, of any supported model, has the address the package would set, whatever version of QIDI's script set it
- **THEN** the drop-in replaces the script

#### Scenario: The address is made another way
- **WHEN** QIDI's script gave the printer an address other than the one the package would set, or none
- **THEN** the drop-in is taken back out, the printer's own setup keeps running, and install and update say so

#### Scenario: Operator unit changes are preserved
- **WHEN** a file already exists at the package's drop-in path without the package marker
- **THEN** install and update leave it unchanged and report it
- **AND** uninstall removes only an unchanged package drop-in, and QIDI's script then sets the same address

### Requirement: QIDI's board ID script holds up no boot
Normal install and update SHALL stop QIDI's board ID script (`makerbase-byid.service`), whose upkeep of `MCU_ID.cfg` the Box monitor does, on every supported printer, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: The mainboard is on a serial port
- **WHEN** the printer has no mainboard on USB, as the Smart 5
- **THEN** nothing waits for one, and the boot finishes

#### Scenario: Applying the change
- **WHEN** install or update adds the drop-in while the script is waiting
- **THEN** the script stops at once

### Requirement: Print-critical services get the CPU first
Normal install and update SHALL run Klipper at a higher CPU priority than Moonraker, and Moonraker at a higher CPU priority than QIDI's touchscreen app and the programs Moonraker starts, SHALL keep other services' work and interrupts off Klipper's CPUs, and SHALL replace QIDI's repeating CPU tuning script with settings systemd applies once, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: Priorities and CPUs apply when each service starts
- **WHEN** install or update adds or changes a service's priority drop-in
- **THEN** systemd runs Klipper at nice -10 on CPUs 1–2, Moonraker at nice -5 on CPUs 0 and 3, the touchscreen app at nice 5, nginx at nice 1 and crowsnest at nice 2 on CPU 0, and `algo_app` at nice 19 on CPU 3, once each service restarts
- **AND** when services want the same CPU, Klipper gets ten times another service's share of it and Moonraker three times
- **AND** all that SSH logins run together gets a tenth of the services' share, without a restart
- **AND** Moonraker runs with the glibc malloc settings Valve Oil's add-ons have, and Klipper with glibc's defaults
- **AND** the installer restarts each changed service once, after every other host change in the transaction
- **AND** it never restarts `algo_app` to apply its drop-in, and a crowsnest restart that fails does not fail the transaction

#### Scenario: QIDI's tuning script is replaced
- **WHEN** install or update applies the CPU tuning drop-ins
- **THEN** `qidi-tuning.service` runs once per boot, pinning the toolhead serial interrupt to CPU 2 and the USB host controllers' interrupts to CPU 3, instead of rerunning QIDI's script every 35 s
- **AND** when the installed `printer.cfg`, with the files it includes as Klipper reads them, names a serial port (`/dev/ttyS<n>`) for the `[mcu]` section, that port's interrupt is pinned to CPU 1; a mainboard on USB adds no pin
- **AND** it pins each interrupt once the kernel lists it, including a serial port's interrupt that appears only after Klipper first opens the port, without holding up boot, checking every second for a minute and then every 30 seconds until it appears
- **AND** `irqbalance` starts with those interrupts banned, so they keep their CPUs across Klipper restarts, and places every other interrupt on CPUs 0 and 3 only
- **AND** uninstall removes unchanged drop-ins and restarts both services, which brings back QIDI's script

#### Scenario: The update check runs beside Klipper's CPUs
- **WHEN** the hourly update check runs
- **THEN** it runs at nice 10 on CPUs 0 and 3 while it checks, publishes, or finds the printer busy
- **AND** an install, a board read or flash, or a QIDI firmware update it starts runs at nice 0 on every CPU, as without the check's priority
- **AND** a check started from Valve Oil UI keeps the priority it was started with

#### Scenario: Programs Moonraker starts run below Moonraker
- **WHEN** Moonraker runs the G-code metadata extractor or ffmpeg, as for a timelapse render
- **THEN** the extractor runs at nice 0 and ffmpeg at nice 10, on Moonraker's CPUs, with the same arguments and output as before
- **AND** other programs Moonraker starts, such as timelapse frame captures, keep Moonraker's priority

#### Scenario: Operator unit changes are preserved
- **WHEN** a file already exists at a priority or CPU tuning drop-in path without the package marker
- **THEN** install and update leave it unchanged and report it
- **AND** uninstall removes only an unchanged package drop-in

### Requirement: Compressed swap in RAM
As an optional OS optimization, the installer SHALL give QIDI's kernel compressed swap in RAM (zram) from kernel modules built for that exact kernel build, carried checksum-verified in the release bundle and reproducible from the repository, and SHALL keep the change reversible.

#### Scenario: Swap starts on the kernel the modules were built for
- **WHEN** OS optimizations are enabled and the running kernel's release and version string match the build recorded in the package manifest
- **THEN** the installer writes the verified modules and a boot script into a root-owned, package-marked directory, then installs, enables, and starts a unit that loads the modules and turns on lz4-compressed zram swap with the manifest's size, swappiness, and page cluster
- **AND** the unit starts before the other services the transaction restarts; a unit that fails to start rolls back the unit and the directory
- **AND** an update with different modules or settings replaces the directory whole, and a later failure in the same operation brings back the replaced one

#### Scenario: Other kernels run without swap
- **WHEN** the running kernel is not the recorded build, the bundle has no modules, or the directory exists without the package's marker
- **THEN** the installer leaves the host unchanged, never installs the unit, and records why
- **AND** at boot the script loads no modules when the kernel no longer matches, such as after a QIDI update

#### Scenario: Swap deployment remains reversible
- **WHEN** uninstall restores optional OS optimizations
- **THEN** it stops and removes an unchanged unit, which turns swap off, restores the kernel's default swappiness and page cluster, and unloads the modules, then removes the package-owned directory
- **AND** a directory that lost the package's marker or a unit changed after install is preserved and reported
- **AND** declining restoration leaves swap running

### Requirement: Full-speed CPU governor
As an optional OS optimization, the installer SHALL have QIDI's CPU frequency service run the `performance` governor instead of `ondemand`, and SHALL keep the change reversible.

#### Scenario: The CPU runs at full speed
- **WHEN** OS optimizations are enabled and the CPU frequency service's settings file is absent or the package's
- **THEN** the installer writes the package's settings selecting `performance` and restarts the service, which applies them now and at every boot
- **AND** an existing settings file without the package marker is left unchanged and reported

#### Scenario: Governor change remains reversible
- **WHEN** uninstall restores optional OS optimizations and the package's settings file is unchanged
- **THEN** it removes the file and restarts the service, which returns the CPU to `ondemand`
- **AND** declining restoration leaves the CPU at full speed

### Requirement: Reboot after host tuning
After an install or automatic update that applies zram swap, the CPU governor, a service priority, the CPU tuning replacement, or the Rockchip repair, the installer SHALL reboot the printer without asking, never during a print or while a heater is on, and for automatic updates only once Klipper has been idle for 10 minutes.

#### Scenario: An install reboots without asking
- **WHEN** an install, interactive or `--yes`, applied any of those changes in this boot, or leaves a Rockchip reboot pending
- **THEN** it schedules a reboot about 10 seconds later, which runs only if no print is running or paused and every heater target is 0, both when it is scheduled and when it runs
- **AND** when the scheduled reboot runs, a printer state that can't be read, as while Klipper starts, is read again for up to 5 minutes before the reboot is left pending
- **AND** an install during a print, or one that cannot read the printer state, reboots nothing and tells the operator to reboot
- **AND** the reboot runs even when the folder the install started from is gone by then, such as a copied bundle removed as the installer returns

#### Scenario: No reboot after an unfinished run
- **WHEN** an install ends while Klipper still has to restart onto the installed files, or any reboot is about to be scheduled or run while Klipper isn't ready
- **THEN** the reboot is held and stays pending, and the operator is told why and to run the installer again once it is fixed
- **AND** this holds for the reboot an install schedules, the automatic-update reboot, and the reboot at the end of a QIDI firmware update, where a Klipper still starting is read again for up to 5 minutes first
- **AND** only a reboot the operator approved during an uninstall runs without a ready Klipper

#### Scenario: A QIDI firmware update reboots when it ends
- **WHEN** the install a QIDI firmware update runs applied any of those changes or leaves a Rockchip reboot pending, and the update succeeds
- **THEN** the update schedules the reboot about 30 seconds after it ends, whether or not a session follows it, with the same checks when it runs, and its result says the printer restarts
- **AND** a session following the update schedules no reboot of its own

#### Scenario: Automatic updates reboot once Klipper is idle
- **WHEN** an automatic-update check finds such a reboot pending from this boot
- **THEN** it schedules the reboot only while Klipper is ready, no print is running or paused, Klipper is running no command, every heater target, including the Box heaters, is 0, and the toolhead has not moved for 10 minutes
- **AND** the scheduled reboot checks all of these again before it runs
- **AND** otherwise the reboot stays pending for a later hourly check

#### Scenario: The reboot lasts until the next boot
- **WHEN** the printer has rebooted since those changes, or a later install changed none of them
- **THEN** the installer does not reboot for them

### Requirement: The printer can start again
Every install and update SHALL check, before it changes anything else, that the printer could start again: on QIDI's merged `/usr`, `/sbin`, `/bin`, and `/lib` link to `usr/sbin`, `usr/bin`, and `usr/lib`, and `/sbin/init` leads to a program. It SHALL put back a link a directory replaced, refuse when it can't, keep QIDI's touchscreen app from replacing `/sbin` again, and no reboot Valve Oil starts SHALL run while the check fails.

#### Scenario: A directory replaced a link
- **WHEN** an install or update finds `/sbin`, `/bin`, or `/lib` is a real directory that lacks its own `init`, `sh`, or `systemd/systemd` while the matching directory under `/usr` has it, as QIDI's Format External Storage leaves `/sbin` after unpacking dosfstools with `dpkg-deb -x` over `/`
- **THEN** it copies the directory's files and links into the `/usr` directory without replacing any there, moves the directory aside to a dated name, and puts the relative link back through a rename, all before its backup or any other change
- **AND** it says it repaired the link, checks again, and stops before any other change if the printer still couldn't start
- **AND** a dry run says what it would repair and changes nothing
- **AND** an unmerged system's real directories that hold their own files are left alone

#### Scenario: Files the installer can't repair
- **WHEN** a link points somewhere else, a directory under `/usr` lacks what the printer starts, or `/sbin/init` leads to no program
- **THEN** the install or update changes nothing, and tells the operator not to restart the printer and where the recovery guide is

#### Scenario: The touchscreen app finds its formatting tool
- **WHEN** neither `mkfs.fat` nor `mkfs.vfat` is in `/usr/sbin`, `/sbin`, `/usr/bin`, or `/bin`, or dpkg doesn't list `dosfstools` as installed, as after a repair copied the tools into `/usr/sbin`, and the touchscreen app carries QIDI's `dosfstools` arm64 package
- **THEN** the install or update installs that package with `dpkg -i`, after reading its name and architecture, so the app's Format External Storage never unpacks it over `/`
- **AND** a printer that has the tool installed through dpkg, or whose app carries no such package, gets nothing installed, and a failed install of the package tells the operator not to use Format External Storage and doesn't stop the install
- **AND** uninstall leaves the package and the repaired links as they are

#### Scenario: No reboot onto a printer that won't start
- **WHEN** any reboot Valve Oil starts is about to be scheduled or run, after an install, an automatic update, a QIDI firmware update, the USB installer, or an uninstall the operator approved, while the check fails
- **THEN** the printer is not rebooted, and the operator is told what was found, that the installer repairs it, and where the recovery guide is

### Requirement: DNS is left to QIDI's dhcpcd hook
Where QIDI's firmware installs its dhcpcd exit hook that writes `/etc/resolv.conf` with fallback servers, the OS optimizations SHALL NOT change the printer's DNS settings, and SHALL hand back a DNS change an earlier install made.

#### Scenario: QIDI's hook is present
- **WHEN** an install, update, or automatic-update reconciliation applies the OS optimizations on a printer with QIDI's hook
- **THEN** it doesn't link `/etc/resolv.conf` or write resolvconf's head and tail

#### Scenario: An earlier install changed DNS
- **WHEN** it applies them with QIDI's hook present and a recorded DNS change
- **THEN** `/etc/resolv.conf`, while still the installer's link, becomes a regular file holding the servers in use, resolvconf's head and tail return to their preimages while they still hold the installer's content, and the change is no longer recorded for uninstall

#### Scenario: QIDI's hook is absent
- **WHEN** it applies them on firmware without the hook
- **THEN** it adds the fallback DNS servers as before, and uninstall can restore their preimages

### Requirement: Valve Oil's services run from one native program
Normal install and update SHALL run Valve Oil's services `vo-qidi-block`, `vo-remote-screen`, `vo-qidi-agent`, `vo-addons`, `vo-status`, and `vo-ssh-console` from one package-built native program, each under its own unit name, user, groups, sandboxing, priority, CPU pinning, and restart policy. `vo-ssh-console` SHALL start only when a browser connects to it. Every interface those services offer SHALL stay as the other requirements describe it.

#### Scenario: An update from a release that ran them from Python
- **WHEN** an install or update replaces services an earlier release ran from Python files, and the operator, VO UI, the Fluidd fork, a Klipper module, or QIDI's Moonraker extension uses them
- **THEN** each service answers on the same address, routes, headers, messages, and agent methods, reads and writes the same files, and behaves as before
- **AND** a VO UI or Fluidd page loaded before the update keeps working once it reconnects, without a reload

#### Scenario: The services need no Python
- **WHEN** a service starts
- **THEN** no Python interpreter runs for it, and it starts whether or not the system Python or Moonraker's virtualenv is present or was changed by a QIDI update

#### Scenario: Memory without a unit ceiling
- **WHEN** a service runs on a supported printer, whose kernel has no memory cgroup controller to enforce a unit's memory ceiling
- **THEN** its unit sets no memory ceiling, and the program holds its own memory within the resource budget, which measurement checks

### Requirement: Valve Oil's services stay within a resource budget
The services SHALL together hold at most 15 MB of proportional memory and use less CPU than the Python services they replaced, measured at idle on each supported printer over 60 s with Klipper ready and no browser connected. A service's CPU SHALL be measured from its unit's cgroup, so the commands it starts count toward it, and its memory per process from `/proc`.

#### Scenario: The budget is checked before the program changes
- **WHEN** a release changes the services' program
- **THEN** the services are measured on a Max 4, a Plus 5, and a Smart 5 with that release installed, and the release ships the change only when the measurements are within the budget

#### Scenario: The remote screen while watched
- **WHEN** one viewer watches the touchscreen while the screen changes
- **THEN** the remote screen uses no more CPU than the Python service did on the same printer for the same screen

### Requirement: The services' program is installed and removed with the package
Install, update, rollback, and uninstall SHALL manage the services' program, the units that run it, and the Python files earlier releases ran the services from with the same recognition, journaling, preservation, and restoration as the other guarded host patches, independently of optional OS optimization policy.

#### Scenario: Install and update put the package's program in place
- **WHEN** install or update finds the program's path absent or holding an earlier package build
- **THEN** it puts the package build there owned by root and writable only by root, replaces the services' units, and restarts each changed service once, after the other host changes in the transaction
- **AND** a file at that path the package didn't put there is left unchanged and reported, and the services that would run from it keep running as before

#### Scenario: An earlier release's Python files are removed
- **WHEN** install or update finds the Python files an earlier release ran the services from, and they are the package's
- **THEN** it removes them once the services run from the program
- **AND** a Python file an operator changed is left in place and reported, and is not run

#### Scenario: A service that doesn't start
- **WHEN** a service doesn't start, or doesn't answer on its interface, after install or update replaces it
- **THEN** the run reports which service failed, and the host transaction puts that release's earlier files and units back, so the earlier service runs again

#### Scenario: Rollback and uninstall
- **WHEN** an update rolls back, or Valve Oil is uninstalled
- **THEN** rollback puts back the earlier release's program, Python files, and units, and uninstall stops and disables the services and removes the unchanged program and units, as for the other package services

### Requirement: Valve Oil's login message
An install SHALL show Valve Oil's header in the printer's SSH and console login message in place of QIDI's, without editing QIDI's files, and uninstall SHALL bring QIDI's back.

#### Scenario: Logging in after an install
- **WHEN** someone logs in to a printer with Valve Oil installed
- **THEN** the message shows the Valve Oil logo, within 80 columns, in place of QIDI's banner and warning
- **AND** under it the installed release, the printer, its QIDI firmware, the Klipper running, and the addresses of Valve Oil UI and Fluidd, each left out when the file it comes from can't be read
- **AND** the system figures QIDI's other login scripts print follow it unchanged

#### Scenario: An operator's own setting
- **WHEN** the setting file that switches QIDI's header off exists and Valve Oil didn't write it
- **THEN** the install keeps it as it is, and adds only Valve Oil's header

#### Scenario: Uninstall
- **WHEN** Valve Oil is uninstalled, whether or not the operator undoes the OS optimizations
- **THEN** the files Valve Oil wrote are removed, so QIDI's header shows again, and a setting file Valve Oil didn't write is left as it is
