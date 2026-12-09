## ADDED Requirements

### Requirement: Motors off between prints
Valve Oil configuration SHALL turn the motors off with `M84` once nothing has moved or run for the minutes `vo_motors_off_minutes` sets, unless a print is running or paused, and the console SHALL say so. It SHALL NOT change heaters, fans, or QIDI's idle timeout, and SHALL NOT move the bed first.

#### Scenario: Idle after a move
- **WHEN** a home, a manual move, or a calibration ends and nothing moves or runs for the set minutes with no print running or paused
- **THEN** `M84` runs once and the console says the motors are off
- **AND** heater targets and fan speeds are unchanged

#### Scenario: Activity restarts the count
- **WHEN** something moves or a command runs before the time is up
- **THEN** the count starts again after it ends

#### Scenario: A print in progress
- **WHEN** a print is running or paused
- **THEN** the motors stay on however long nothing moves

#### Scenario: Something may still need the motors
- **WHEN** the time is up while a command runs, a manual Z calibration is open, QIDI's Box code runs a flow or a tool change, or a Box slot motor is still turning
- **THEN** the motors turn off only once that has ended

#### Scenario: Motors already off
- **WHEN** every motor is already off when the time is up
- **THEN** nothing runs and the console says nothing

### Requirement: Motors off setting
The saved variable `vo_motors_off_minutes` SHALL be `0`, `5` (the default), `10`, `30`, or `60`, and any other value SHALL count as `5`. A change SHALL apply from the next move or command. Valve Oil UI and the VO screen SHALL show it in Settings → Printer as Never, 5, 10, 30, and 60 minutes.

#### Scenario: Never
- **WHEN** `vo_motors_off_minutes` is `0`
- **THEN** the motors stay on until QIDI's idle timeout or the end of a print turns them off

#### Scenario: A value the settings don't offer
- **WHEN** `vo_motors_off_minutes` is `15`
- **THEN** the motors turn off after 5 minutes, and Valve Oil UI and the VO screen show 5 minutes
