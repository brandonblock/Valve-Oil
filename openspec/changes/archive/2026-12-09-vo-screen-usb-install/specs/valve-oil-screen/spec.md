## ADDED Requirements

### Requirement: The VO screen starts the USB installer
While the mounted USB drive holds a Valve Oil USB image for the printer, the VO screen's Settings → Updates SHALL show the drive's release beside the installed one and offer to start the USB installer from it, after a confirmation. It SHALL hide the offer while no such drive is in, and SHALL give the status service's reasons when the installer can't start, without stopping anything.

#### Scenario: Drive with a newer release
- **WHEN** a drive holding a newer Valve Oil release than the installed one is in an idle printer and the operator taps Install from USB drive and confirms
- **THEN** the VO screen stops and the USB installer's screens take the touchscreen, as when it starts from QIDI's offline update

#### Scenario: Drive with the installed release
- **WHEN** the drive holds the installed release
- **THEN** the offer is shown, and the installer offers Change settings, Install again, and Restore a backup, as it does from QIDI's offline update

#### Scenario: Drive with an older release
- **WHEN** the drive holds a release older than the installed one
- **THEN** the VO screen shows the drive's release and says it is older than the installed one, and doesn't start the installer

#### Scenario: Printer busy
- **WHEN** a print is running, paused, or starting, a heater has a target, or an install, update, update check, QIDI firmware update, or board recovery is unfinished
- **THEN** the installer doesn't start, the VO screen keeps running, and it shows each reason

#### Scenario: No Valve Oil image on the drive
- **WHEN** no drive is in, or the drive has no Valve Oil USB image for this printer
- **THEN** Settings → Updates shows no USB install offer

## MODIFIED Requirements

### Requirement: System actions go through Valve Oil's status service
The VO screen SHALL offer Valve Oil updates, update checks, uninstall, the touchscreen switch, Wi-Fi, and the USB installer only through status-service actions, with VO UI's refusals and progress. The VO screen SHALL run no system commands itself and SHALL NOT run as root. Settings SHALL stop asking the status service for Valve Oil's status once the VO screen has gone its sleep time without a touch, whether it slept or a print kept it lit, and SHALL ask again at the next touch.

#### Scenario: Update from the VO screen
- **WHEN** an operator starts a Valve Oil update from the VO screen
- **THEN** the update runs as it would from VO UI, and both show its progress and result

#### Scenario: USB install from the VO screen
- **WHEN** an operator starts the USB installer from the VO screen
- **THEN** the status service starts it, and VO UI shows the install's progress and result as for an install started from QIDI's offline update

#### Scenario: Settings left open through a print
- **WHEN** Settings is left open during a print and nobody touches the VO screen for longer than its sleep time
- **THEN** the VO screen stops asking the status service for Valve Oil's status until the next touch, which asks at once
