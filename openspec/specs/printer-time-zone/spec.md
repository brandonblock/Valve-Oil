# printer-time-zone Specification

## Purpose

The printer's system time zone, which its clock, the VO screen, and the update window use: setting it from Valve Oil UI and the VO screen, setting it once at install on a printer still on UTC, and putting it back at uninstall.

## Requirements

### Requirement: Operators set the printer's time zone
Valve Oil UI and the VO screen SHALL show the printer's time zone and its current local time, and SHALL set the printer's system time zone to any zone the printer's zone database knows. Valve Oil UI SHALL offer the browser's zone in one tap. Setting the zone SHALL work whatever the qidi password is, SHALL refuse a name the printer doesn't know, and SHALL change nothing else on the printer.

#### Scenario: Set from Valve Oil UI
- **WHEN** an operator picks America/Chicago in Valve Oil UI's Settings
- **THEN** the printer's system time zone becomes America/Chicago and stays after a reboot
- **AND** the VO screen's clocks show Chicago time within a minute, without restarting

#### Scenario: Set on the touchscreen
- **WHEN** an operator picks a region and then a place on the VO screen's time zone page
- **THEN** the printer's system time zone becomes that zone, and Valve Oil UI shows it

#### Scenario: An unknown name
- **WHEN** a zone name the printer's zone database doesn't hold is posted
- **THEN** it is refused with that reason and the printer's zone is unchanged

### Requirement: An install sets the time zone once
An install or update SHALL set the printer's time zone only while the printer is on UTC and Valve Oil has never set it, from the update window's saved zone when an operator or browser chose one, else from a geolocation lookup of the printer's public address. A printer on any other zone SHALL keep it.

#### Scenario: A printer still on UTC
- **WHEN** an install runs on a printer on UTC that Valve Oil has never set the zone on, and the lookup answers Europe/Berlin
- **THEN** the printer's zone becomes Europe/Berlin, and the install says it set it and from where

#### Scenario: A zone the operator chose
- **WHEN** an install or update runs on a printer whose zone isn't UTC, or whose zone Valve Oil already set
- **THEN** the zone is left alone and no lookup is made

#### Scenario: Offline
- **WHEN** neither lookup answers
- **THEN** the printer stays on UTC, the install says so and goes on, and the next install or update tries again
- **AND** a second lookup service is tried when the first fails, and an answer the printer's zone database doesn't hold counts as no answer

### Requirement: Uninstall puts the time zone back
Uninstall SHALL set the printer's time zone back to the zone it had before Valve Oil first set it, and remove Valve Oil's record of it. A printer whose zone Valve Oil never set SHALL keep its zone.

#### Scenario: Uninstall after the install set the zone
- **WHEN** Valve Oil set the zone from UTC to Europe/Berlin and the operator later uninstalls
- **THEN** the printer is on UTC again after the uninstall
