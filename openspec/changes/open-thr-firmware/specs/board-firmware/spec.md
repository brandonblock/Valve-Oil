# Spec Delta

## ADDED Requirements

### Requirement: The open THR image is reproducible from source
The open THR firmware SHALL be built from a pinned upstream Klipper commit, the patch and sources in this repository, and pinned build packages, and the same sources SHALL give the same bytes. One image SHALL serve every supported printer. It SHALL be linked at the address QIDI's THR bootloader starts and fit the flash and RAM that QIDI's own image uses.

#### Scenario: Built twice
- **WHEN** the image is built twice from the same sources
- **THEN** both images are identical and match the recorded checksum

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

### Requirement: Open THR firmware waits for the load cell have a limit
The open THR firmware SHALL shut down with `CS1237 timeout` when a load cell command has waited 150 ms without a usable reply from the chip, and SHALL go on answering Klipper and feeding its watchdog meanwhile.

#### Scenario: No load cell
- **WHEN** Klipper configures a load cell that never answers
- **THEN** Klipper reports `CS1237 timeout`, and the THR stays connected

### Requirement: The open THR image stays off printers until tried on hardware
The installer bundle SHALL NOT contain the open THR image, and the installer and `thr-firmware.sh` SHALL NOT offer, write, or accept it, until its hardware tests have passed on the Max 4, Plus 5, and Smart 5.

#### Scenario: Install before the tests pass
- **WHEN** a printer installs or updates Valve Oil
- **THEN** its THR gets the patched QIDI image the package pins, and nothing mentions the open firmware
