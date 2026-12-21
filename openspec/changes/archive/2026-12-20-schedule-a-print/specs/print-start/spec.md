## ADDED Requirements

### Requirement: A print scheduled for a set time
Valve Oil UI's print dialog and the VO screen's print options SHALL offer to start the file later, at a date and time up to 7 days ahead, wherever they offer to start it now. The printer SHALL hold one scheduled print, which a new schedule replaces, with the choices made for it, and SHALL start it at its time as the print dialog starts a print. It SHALL refuse a schedule while a print runs or is paused. Any print that starts before the time SHALL drop the schedule.

#### Scenario: Scheduled print starts
- **WHEN** an operator schedules a file with Box slots, a mesh, and the polar cooler chosen, and its time comes with the printer idle
- **THEN** the print starts with those choices, as it would from Start

#### Scenario: Another print starts first
- **WHEN** a print starts before the scheduled time, from a slicer, either UI, or the power-loss resume
- **THEN** the scheduled print doesn't start

#### Scenario: Scheduling during a print
- **WHEN** a print runs or is paused
- **THEN** neither UI offers Later, and the printer refuses a schedule

### Requirement: A scheduled print through restarts and on Home
A scheduled print SHALL survive a Klipper restart and a power cut, and SHALL start no later than 10 minutes after its time. While a print is scheduled, Home SHALL show it with Cancel schedule. A schedule dropped without the operator SHALL leave a notice on Home saying why, until the operator dismisses it, schedules again, or a print starts.

#### Scenario: Klipper restarts before the time
- **WHEN** Klipper restarts or the printer loses power and is back before the scheduled time
- **THEN** the print starts at its time

#### Scenario: Printer off at the time
- **WHEN** the printer is off or Klipper is stopped from the scheduled time until 10 minutes after it
- **THEN** the print never starts, and Home says the printer was off or Klipper was stopped at that time

#### Scenario: Start refused at the time
- **WHEN** the start is refused at its time, such as while filament dries on the bed or the installer runs
- **THEN** the printer tries again until 10 minutes after the time, and if the start is still refused, Home shows Klipper's reason

#### Scenario: Another print started first
- **WHEN** a print started before the scheduled time and dropped the schedule
- **THEN** Home says another print started first

#### Scenario: Cancelled
- **WHEN** the operator touches Cancel schedule
- **THEN** the print doesn't start, and nothing is shown in its place
