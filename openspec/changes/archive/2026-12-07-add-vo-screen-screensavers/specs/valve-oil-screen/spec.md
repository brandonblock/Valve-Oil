## MODIFIED Requirements

### Requirement: The VO screen's brightness and sleep are set from either UI
VO UI and the VO screen SHALL each set the VO screen's brightness (50% to 100%), its standby time between prints (never, 5, 10, or 30 minutes), and its screensaver, kept on the printer, so a change made on either SHALL show on the other and SHALL hold across restarts, updates, and a reset of VO UI's preferences. A stored value out of range SHALL be used as the nearest allowed brightness, or as the clock.

#### Scenario: Brightness set in VO UI
- **WHEN** an operator changes the VO screen's brightness in VO UI
- **THEN** the VO screen's backlight changes to it, and the VO screen's own setting shows the new value

#### Scenario: Sleep set on the touchscreen
- **WHEN** an operator chooses a sleep time on the VO screen
- **THEN** VO UI shows that sleep time, and the VO screen shows its screensaver after that long without a touch between prints

#### Scenario: Screensaver set in VO UI
- **WHEN** an operator chooses Rain in VO UI
- **THEN** the VO screen's Settings shows Rain, and the VO screen shows Rain the next time it sleeps

#### Scenario: Preferences reset
- **WHEN** an operator resets VO UI's preferences in a browser
- **THEN** the VO screen's brightness, sleep time, and screensaver stay as they were

### Requirement: Standby only between prints
After the idle time the operator sets, the VO screen SHALL show the operator's screensaver, but only while no print is running, paused, or starting. Off SHALL turn the backlight off, and a screensaver with nothing to show SHALL show the clock. A touch SHALL wake the VO screen at the operator's brightness without acting on what was under the finger.

#### Scenario: Idle printer
- **WHEN** no print is running, paused, or starting and nobody touches the screen for the set idle time
- **THEN** the VO screen shows the operator's screensaver

#### Scenario: Long print
- **WHEN** a print runs longer than the set idle time without a touch
- **THEN** the VO screen keeps showing the print

#### Scenario: Clock
- **WHEN** the screensaver is Clock and the VO screen sleeps
- **THEN** it shows the clock, the printer's name and icon, and the heater temperatures

#### Scenario: Off
- **WHEN** the screensaver is Off and the VO screen sleeps
- **THEN** the backlight turns off, and a touch turns it back on at the operator's brightness

#### Scenario: A print with a timelapse
- **WHEN** the Gallery shows a finished print whose timelapse saved a picture of its last frame
- **THEN** the Gallery shows that picture, and for a print without one, its slicer thumbnail

#### Scenario: Nothing to show yet
- **WHEN** the screensaver is Gallery on a printer with no finished print, or Spools on one without a Box
- **THEN** the VO screen shows the clock

## ADDED Requirements

### Requirement: Nothing stays lit in one place
Every screensaver but Off SHALL move or drift across the panel, so that no part of it stays in one place for more than a few minutes, and SHALL stay within the VO screen's CPU limits while it moves.

#### Scenario: Hours idle
- **WHEN** the clock shows for hours on an idle printer
- **THEN** its column has moved across the screen a step each minute, reaching each side of the room it has, rather than staying in the middle

#### Scenario: A moving screensaver
- **WHEN** Logo or Rain shows
- **THEN** only the parts that move are drawn again, a few times a second
