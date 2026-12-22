# Spec Delta

## MODIFIED Requirements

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
