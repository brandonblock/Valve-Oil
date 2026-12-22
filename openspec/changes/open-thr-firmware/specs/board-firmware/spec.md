# Spec Delta

## ADDED Requirements

### Requirement: The open THR image is reproducible from source
The open THR firmware SHALL be built from a pinned upstream Klipper commit, the patch and sources in this repository, and pinned build packages, and the same sources SHALL give the same bytes. One image SHALL serve every supported printer. It SHALL be linked at the address QIDI's THR bootloader starts and fit the flash and RAM that QIDI's own image uses.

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
The open THR firmware SHALL run an event that is already late, and SHALL report it instead of shutting down. It SHALL send at most one such report a second, each with the number of late events since the last and the worst lateness among them. The limits that turn a heater off or stop a homing move when Klipper's updates stop SHALL stay as upstream has them.

#### Scenario: One late event
- **WHEN** one event reaches the THR after it was due
- **THEN** the event runs, the THR stays connected, and one report gives its lateness

#### Scenario: A burst of late steps
- **WHEN** late steps keep arriving for several seconds
- **THEN** no step is lost, and the THR reports at most once a second with the count and the worst lateness

#### Scenario: Heater updates stop
- **WHEN** Klipper stops sending updates for a heater that is on
- **THEN** the THR turns the heater off at its time limit and shuts down

### Requirement: Armed recovery puts QIDI's THR image back over anything
The THR transfer tool SHALL let a person arm recovery with QIDI's stock image and the THR's bootloader backup. While it is armed, the boot after a power-on SHALL write that image through the bootloader whatever the application region holds, and only a verified readback SHALL end the armed state. It MUST NOT send start until the bootloader is proved to stay for longer than it could answer on its way into the application.

#### Scenario: Installer while armed
- **WHEN** an install, update, or uninstall runs while recovery is armed
- **THEN** it stops, and the installer's own rescue doesn't act on the armed record

#### Scenario: Bootloader that halts
- **WHEN** recovery is armed on a board whose bootloader halts after a quiet session, and the next power-on holds it
- **THEN** QIDI's image is written without letting the session go quiet, and a recovery that is cut off is tried again at the next power-on

#### Scenario: The image never answers
- **WHEN** a completely written image hangs, faults, keeps resetting, or never answers serial, and the printer is turned off and on with recovery armed
- **THEN** the THR ends on QIDI's stock image, verified by readback with its bootloader unchanged, and recovery is no longer armed

#### Scenario: The bootloader is reached too late
- **WHEN** the bootloader answers identity in its last second before it starts the application, or not at all
- **THEN** nothing is erased, recovery stays armed, and the next power-on tries again

#### Scenario: Power is lost during the recovery
- **WHEN** power is lost after the recovery erased the application
- **THEN** recovery is still armed and the next power-on writes QIDI's image again

#### Scenario: Nothing would run at boot
- **WHEN** the boot rescue, its generator, or the compiled catch is missing or differs, or the installed bundle has another version of the tool
- **THEN** arming is refused and says what to do

### Requirement: The open THR image is written only with recovery armed
The THR transfer tool SHALL write the open image only when a source checkout's manifest is named explicitly and recovery is armed with the same bootloader backup and QIDI image.

#### Scenario: Not armed
- **WHEN** a person transfers the open image without arming recovery
- **THEN** the tool refuses before it opens the serial port

### Requirement: The open THR image stays off printers until tried on hardware
The installer bundle SHALL NOT contain the open THR image, and the installer and `thr-firmware.sh` SHALL NOT offer, write, or accept it, until its hardware tests have passed on the Max 4, Plus 5, and Smart 5.

#### Scenario: Install before the tests pass
- **WHEN** a printer installs or updates Valve Oil
- **THEN** its THR gets the patched QIDI image the package pins, and nothing mentions the open firmware
