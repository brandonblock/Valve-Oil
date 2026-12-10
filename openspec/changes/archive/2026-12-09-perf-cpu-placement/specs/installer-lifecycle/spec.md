# Spec Delta

## MODIFIED Requirements

### Requirement: Print-critical services get the CPU first
Normal install and update SHALL run Klipper at a higher CPU priority than Moonraker, and Moonraker at a higher CPU priority than QIDI's touchscreen app and the programs Moonraker starts, SHALL keep other services' work and interrupts off Klipper's CPUs, and SHALL replace QIDI's repeating CPU tuning script with settings systemd applies once, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: Priorities and CPUs apply when each service starts
- **WHEN** install or update adds or changes a service's priority drop-in
- **THEN** systemd runs Klipper at nice -10 on CPUs 1–2, Moonraker at nice -5 on CPUs 0 and 3, the touchscreen app at nice 5, nginx at nice 1 and crowsnest at nice 2 on CPU 0, and `algo_app` at nice 19 on CPU 3, once each service restarts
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
