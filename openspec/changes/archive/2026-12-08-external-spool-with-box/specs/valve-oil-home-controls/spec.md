# Spec Delta

## ADDED Requirements

### Requirement: Use QIDI Box is switched on the Box card
VO UI's Box card and the VO screen's Box tab SHALL show whether Use QIDI Box is on and SHALL switch it for every later print, whichever client starts it. The switch SHALL be offered only while a Box is attached and Klipper is ready, and SHALL be disabled while a print is running or paused. VO UI's Box settings dialog SHALL NOT list it.

#### Scenario: Turned off for the external spool
- **WHEN** an operator turns Use QIDI Box off on the Box card while the printer is idle
- **THEN** later prints, including prints sent from a slicer, print from the external spool until it is turned back on

#### Scenario: During a print
- **WHEN** a print is running or paused
- **THEN** the switch shows the current setting and can't be changed

#### Scenario: Either UI shows the same setting
- **WHEN** Use QIDI Box changes from any client
- **THEN** VO UI's Box card and the VO screen's Box tab both show the new setting
