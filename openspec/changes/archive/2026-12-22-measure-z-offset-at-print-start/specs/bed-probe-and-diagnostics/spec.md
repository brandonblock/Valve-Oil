## ADDED Requirements

### Requirement: Z offset measured at print start
With `vo_measure_z_offset` on, a print with Valve Oil's start G-code SHALL measure its Z offset after the bed mesh and before the prime line. The printer SHALL draw a test line of the print's filament at the first layer's temperature, clear of the print and the prime line, measure it with the nozzle's load cell once the nozzle has cooled and been wiped, and print with the offset that puts the nozzle at the height the slicer asks for. It SHALL be off until the operator turns it on.

#### Scenario: Measured print
- **WHEN** a print starts with the setting on and the measurement succeeds
- **THEN** the first layer prints at the measured offset, with QIDI's nozzle-temperature compensation counted once on printers that have it
- **AND** the console says the offset used, and `klippy.log` holds every touch
- **AND** the prime line is drawn after the measurement

#### Scenario: Where the test line goes
- **WHEN** the plate has 15 mm of the mesh's area free in front of the first layer
- **THEN** the test line is drawn right in front of the prime line
- **AND** without that room it goes to the closest free spot around the print

#### Scenario: Any nozzle size
- **WHEN** the file was sliced for a 0.2, 0.4, 0.6, or 0.8 mm nozzle
- **THEN** the test line is drawn for that size and the measurement works the same way

#### Scenario: File sliced before the setting existed
- **WHEN** a file sliced earlier with Valve Oil's start G-code prints with the setting on
- **THEN** it is measured like any other

#### Scenario: Setting off or QIDI's start G-code
- **WHEN** the setting is off, or the file was sliced with QIDI's start G-code
- **THEN** no test line is drawn and the print uses the saved Z offset as before

### Requirement: An untrusted Z offset measurement is never used
A measurement that fails or can't be trusted SHALL leave the print on its saved Z offset and say why in the console. It SHALL NOT cancel or fail the print.

#### Scenario: Unreliable test line
- **WHEN** the line is missing, lifted, uneven, or too soft to measure, the plate reads differently afterwards, or the result is further from the saved offset than the limit
- **THEN** the measurement isn't used

#### Scenario: Measurement can't run
- **WHEN** the plate has no free spot for the test line, the file doesn't say which nozzle size it was sliced for or where its first layer is, or a probe or move in the measurement fails with a command error
- **THEN** the measurement isn't used, and the nozzle is clear of the plate before the next move

#### Scenario: Cancelled while measuring
- **WHEN** the operator cancels the print during the measurement
- **THEN** it stops before the next touch, the cancel runs as at any other point of the start, and the saved Z offset is unchanged

### Requirement: Print start pauses when the Z offset can't be measured
With `vo_measure_z_offset_pause` on, which it SHALL be until the operator turns it off, a print start whose measurement isn't used SHALL pause before the prime line, with the nozzle off and the bed at its temperature. With it off, the print SHALL go on with the saved Z offset.

#### Scenario: Resumed
- **WHEN** the operator resumes, from any client
- **THEN** the print goes on to the prime line with the saved Z offset, and any change the operator made to it during the pause

#### Scenario: Cancelled instead
- **WHEN** the operator cancels during the pause
- **THEN** the print ends, and a pause in the next print resumes as usual

#### Scenario: No filament
- **WHEN** the operator resumes with no filament at the toolhead
- **THEN** the print stays paused and the console says to load filament

#### Scenario: Pause turned off
- **WHEN** the measurement fails with the pause off
- **THEN** the print goes on without stopping, and the console says it uses the saved Z offset

### Requirement: Adjustments to a measured Z offset carry over
A Z offset adjustment the operator makes during a measured print SHALL be added to every later measured offset, and SHALL NOT change the saved Z offset that prints use without a measurement.

#### Scenario: Operator adjusts a measured print
- **WHEN** the operator raises the nozzle 0.02 mm during a measured print, and a later print is measured
- **THEN** the later print uses its own measured offset plus 0.02 mm

#### Scenario: Setting turned off again
- **WHEN** the operator turns the measurement off after adjusting measured prints
- **THEN** the next print uses the saved Z offset from before

### Requirement: Z offset measurement between prints
`VO_MEASURE_Z_OFFSET` SHALL run the same measurement while no print is running or paused, at the nozzle and bed temperatures given, and report the offset without applying or saving it. It SHALL turn the heaters off when it ends or fails.

#### Scenario: Measurement reported
- **WHEN** an operator runs the command on an idle printer with filament at the toolhead and a clear plate
- **THEN** the console shows the measured offset beside the saved one, or why the measurement can't be trusted

#### Scenario: Refused
- **WHEN** a print is running or paused, filament is drying on the bed, or no temperature is given
- **THEN** the command says so and nothing heats or moves

### Requirement: Z offset measurement setting in both UIs
Settings → Printer in Valve Oil UI and on the VO screen SHALL offer **Measure Z offset before each print** and **Pause if the Z offset can't be measured**, saved with the same commands, on printers whose Klipper has the measurement.

#### Scenario: Turned on from either UI
- **WHEN** an operator turns the setting on in one UI
- **THEN** the other shows it on, and it applies from the next print start
