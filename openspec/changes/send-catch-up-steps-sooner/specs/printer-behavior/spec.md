## MODIFIED Requirements

### Requirement: Valve Oil's Klipper keeps about 2 s of steps queued
While the toolhead moves, Valve Oil's Klipper SHALL send the boards motor steps 1.95 to 2.2 s before they run, and SHALL plan moves up to 2.5 s ahead, so a lone main-loop block shorter than 1.95 s leaves motion unbroken. Work a block leaves queued, such as an accelerometer's samples during a resonance test, holds the loop again afterwards and counts toward that time. QIDI's Klipper keeps its own lead.

#### Scenario: Main-loop block during motion
- **WHEN** Klipper's main loop is held for less than 1.95 s while the toolhead moves on Valve Oil's Klipper, and nothing holds it for long in the seconds after
- **THEN** the boards run every step on time and no step underrun is reported

#### Scenario: Block during a resonance test
- **WHEN** Klipper's main loop is held for 1.5 s during a resonance test, and the accelerometer's queued samples hold it again for 0.2–0.6 s at a time afterwards
- **THEN** the boards can run out of steps, and the underrun is reported as for any other

#### Scenario: Catching up after a block
- **WHEN** Klipper's main loop was held while the toolhead moves on Valve Oil's Klipper, or the toolhead starts moving after it was still, and steps are now less than 1.7 s ahead of the boards
- **THEN** Klipper's next step generation sends steps up to 2.2 s ahead, or to the end of the planned moves if sooner, instead of a quarter second at a time
- **AND** when steps are less than 0.7 s ahead, it sends the steps up to 0.7 s ahead to the boards before it generates the rest

#### Scenario: Pause, cancel, or speed change during a print
- **WHEN** a print is paused or cancelled, or its speed or flow is changed
- **THEN** the change takes effect after the moves already planned, up to 2.5 s of them, as with QIDI's Klipper
