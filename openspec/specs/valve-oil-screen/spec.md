# valve-oil-screen Specification

## Purpose

The VO screen is Valve Oil's touchscreen app. This capability covers the operator's choice between it and QIDI's app, keeping the screen from going blank, how the VO screen looks and performs, and what it shows and controls.

## Requirements

### Requirement: The VO screen's brightness and sleep are set from either UI
VO UI and the VO screen SHALL each set the VO screen's brightness and its standby time between prints (never, 5, 10, or 30 minutes), kept on the printer, so a change made on either SHALL show on the other and SHALL hold across restarts and updates. The brightness SHALL run from 50% to 100%, and a stored brightness below 50% SHALL be used as 50%. Resetting VO UI's preferences in a browser SHALL leave both settings as they are.

#### Scenario: Brightness set in VO UI
- **WHEN** an operator changes the VO screen's brightness in VO UI
- **THEN** the VO screen's backlight changes to it, and the VO screen's own setting shows the new value

#### Scenario: Sleep set on the touchscreen
- **WHEN** an operator chooses a sleep time on the VO screen
- **THEN** VO UI shows that sleep time, and the VO screen shows its standby screen after that long without a touch between prints

#### Scenario: Preferences reset
- **WHEN** an operator resets VO UI's preferences in a browser
- **THEN** the VO screen's brightness and sleep time stay as they were
