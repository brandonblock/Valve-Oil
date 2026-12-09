# printer-clock Specification

## Purpose

The printer's 12- or 24-hour clock, one setting that Valve Oil UI, the VO screen, and Fluidd all show times in: Valve
Oil's guess from the printer's time zone, the operator's choice, how the support bundle reports it, and uninstall.

## Requirements

### Requirement: Every display shows the printer's clock
Valve Oil UI, the VO screen, and Fluidd SHALL show times of day on the printer's clock, which is Fluidd's own time
format setting in Moonraker's database: 12-hour when it is Fluidd's 12-hour format, else 24-hour. A change to it SHALL
reach the VO screen and an open Valve Oil UI within a minute, without a restart or reload. Valve Oil SHALL NOT change the
printer's OS locale.

#### Scenario: A 12-hour printer
- **WHEN** the printer's clock is 12-hour
- **THEN** Valve Oil UI and Fluidd show 3:04 PM where they showed 15:04, in every browser whatever its language
- **AND** the VO screen's top bar, standby and clock screensaver, the other screensavers' clocks, a print's "done at", and the time zone row show 3:04 PM

#### Scenario: Unset
- **WHEN** Fluidd's time format has never been set
- **THEN** every display shows 24-hour times, as Fluidd does

### Requirement: The clock follows the time zone until an operator picks one
While the printer's clock follows its time zone, Valve Oil SHALL set it to 12-hour when the usual clock of the zone's country is 12-hour and to 24-hour otherwise, within a minute of the zone changing, whether or not a display is open. It follows the zone from the start, and stops when an operator picks 12-hour or 24-hour or Fluidd's time format changes to anything Valve Oil didn't set. A zone with no country, such as UTC, SHALL give 24-hour.

#### Scenario: Install sets a US zone
- **WHEN** an install sets the time zone of a printer whose clock was never set to America/Chicago
- **THEN** the printer's clock becomes 12-hour, and every display shows it

#### Scenario: A printer updated from an earlier release
- **WHEN** a printer whose zone Valve Oil set to America/New_York earlier, and whose Fluidd time format nobody set, runs this release
- **THEN** its clock becomes 12-hour

#### Scenario: A 24-hour country
- **WHEN** the printer's zone is Europe/Berlin and its clock follows the zone
- **THEN** its clock is 24-hour

#### Scenario: The operator chose
- **WHEN** an operator picked 24-hour, in Valve Oil UI, on the VO screen, or in Fluidd's settings, and later sets the zone to America/Chicago
- **THEN** the clock stays 24-hour

### Requirement: Operators pick the clock
Valve Oil UI's Settings → General and the VO screen's Settings → About SHALL offer From time zone, 12-hour, and 24-hour, and show which is in effect. From time zone SHALL name the clock it gives. A pick SHALL apply to the whole printer, not to one browser.

#### Scenario: Pick 24-hour on a US printer
- **WHEN** an operator picks 24-hour in Valve Oil UI on a printer in America/Chicago
- **THEN** every display, in every browser, shows 24-hour times within a minute

#### Scenario: Back to the time zone
- **WHEN** an operator picks From time zone after picking 24-hour on a printer in America/Chicago
- **THEN** the clock becomes 12-hour and follows the zone again

### Requirement: The support bundle says which clock the printer uses
The support bundle's printer details SHALL give the printer's clock, 12-hour or 24-hour, and why: from the time zone with the zone's country, or chosen with Fluidd's value. The bundle SHALL hold Valve Oil's record of the clock when there is one.

#### Scenario: A bundle from a US printer that follows its zone
- **WHEN** an operator downloads a support bundle from a printer in America/Chicago whose clock follows the zone
- **THEN** its printer details say the clock is 12-hour, from the time zone, country US

### Requirement: Uninstall takes back the clock Valve Oil set
Uninstall SHALL remove the printer's clock when it is still the one Valve Oil set, and SHALL remove Valve Oil's record of it. A clock an operator chose SHALL stay.

#### Scenario: Uninstall on a US printer that followed its zone
- **WHEN** Valve Oil set the clock to 12-hour from America/Chicago and nobody changed it, and the operator uninstalls
- **THEN** Fluidd's time format is unset again, and Fluidd shows 24-hour times

#### Scenario: Uninstall after a choice
- **WHEN** an operator picked 12-hour, and later uninstalls
- **THEN** Fluidd still shows 12-hour times
