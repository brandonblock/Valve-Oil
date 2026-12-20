## ADDED Requirements

### Requirement: QIDI Box heating plate limit
While either NTC sensor on a USB QIDI Box's heating plate reads above 110 °C, Valve Oil's configuration SHALL hold that Box heater's output to at most the share left between the hotter reading and 120 °C, out of the 10 °C from 110 °C, with QIDI's Klipper or Valve Oil's, and SHALL publish a printer warning naming the Box until 60 s after the last output it held back. Up to 110 °C the output SHALL be unchanged, and the heater's target and checks SHALL be unchanged.

#### Scenario: Normal heat
- **WHEN** a Box heats to 45 °C and its plate stays below 110 °C
- **THEN** the heater's output is what it would be without the limit, and no warning shows

#### Scenario: Hot plate
- **WHEN** a Box heats to 65 °C and its hotter plate sensor reads 115 °C
- **THEN** the heater runs at no more than half power, a printer warning names the Box, and the plate stays below 120 °C

#### Scenario: Plate cools
- **WHEN** the plate falls back to 110 °C or below
- **THEN** the heater runs at full output again and the warning clears a minute later

#### Scenario: Heat that stops gaining
- **WHEN** a held-back heater stops gaining temperature until QIDI's heater check gives up
- **THEN** the Box heat ends with `QDE_005_001` and the printer and any print carry on
