# valve-oil-temperature-controls Specification

## Purpose

Let operators set heater targets in Valve Oil UI with − and + that stay on a predictable grid within each heater's limits.

## Requirements

### Requirement: Heater target − and + step through fixed stops

Every − and + for a heater's target in Valve Oil UI SHALL step through off, the lowest target the heater accepts, every multiple of the step above that and below the highest target, and the highest target. A target between stops SHALL go to the next stop each way. + from off SHALL go to the heater's usual first target, kept within its range. − SHALL be disabled at off and + at the highest target. A Box heater's highest target SHALL be its loaded-filament limit.

#### Scenario: At the highest target

- **WHEN** a chamber heater's lowest target is 30 °C and its highest is 68 °C, the step is 5, its target is 65 °C, and an operator touches + and then −
- **THEN** the target becomes 68 °C and then 65 °C
- **AND** + is disabled at 68 °C

#### Scenario: A target between stops

- **WHEN** a macro set the same chamber heater's target to 66 °C
- **THEN** − sets 65 °C and + sets 68 °C

#### Scenario: Off and the lowest target

- **WHEN** the chamber heater's target is 30 °C, or it is off
- **THEN** − from 30 °C turns it off, and − is disabled while it is off
- **AND** + from off sets the heater's usual first target, raised to 30 °C or lowered to 68 °C when it is outside the range

#### Scenario: A heater its Box filaments lock

- **WHEN** a Box heater's loaded filaments allow no heating
- **THEN** + is disabled, and − is disabled while the heater is off and turns it off while it heats
