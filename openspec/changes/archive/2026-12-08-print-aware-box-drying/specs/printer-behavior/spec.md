## ADDED Requirements

### Requirement: Timed QIDI Box heat
On USB QIDI Boxes, Valve Oil configuration SHALL run QIDI's drying start commands (`BOX_START_DRYING`, and `ENABLE_BOX_DRY` where the firmware has it) as timed heat, which sets the Box heater target and turns it off once the time has run. QIDI's drying timer and its slot turns SHALL NOT run. The printer's status SHALL report when each timed heat ends. Prints and timed heat SHALL NOT refuse each other's start.

#### Scenario: Print started during a timed heat
- **WHEN** a print starts while Box 1 heats with 3 hours left
- **THEN** the print starts, and Box 1 keeps its target and its end time

#### Scenario: Timed heat started during a print
- **WHEN** `BOX_START_DRYING BOX=2 TEMP=50 TIME=8` runs while a print runs or is paused
- **THEN** Box 2's heater target is 50 °C and its heat ends 8 hours later, and the print carries on

#### Scenario: Drying stopped
- **WHEN** `BOX_STOP_DRYING`, or `DISABLE_BOX_DRY` where the firmware has it, runs for a Box on a timer
- **THEN** that Box's heater target is set to 0 and its timer ends

#### Scenario: The time runs out
- **WHEN** a timed heat's time runs out, with or without a print running
- **THEN** that Box's heater target is set to 0 and nothing else changes

#### Scenario: The heater set by another command
- **WHEN** a Box heater target on a timer is set to 0 by any command other than print end, cancel, or Klipper's idle timeout
- **THEN** its timer ends
- **AND** a target set to another nonzero value keeps the timer running at the new target

#### Scenario: A print ends, is cancelled, or the printer goes idle
- **WHEN** a print ends or is cancelled, or Klipper's idle timeout runs, while Box 1 heats on a timer and Box 2 heats without one
- **THEN** Box 2's heater target is 0 afterwards, and Box 1 keeps its target and its end time

#### Scenario: Started again
- **WHEN** a drying start command runs for a Box that already heats on a timer
- **THEN** its target and end time are replaced by the new ones

#### Scenario: Klipper restart or power loss
- **WHEN** Klipper starts again after a restart or a power loss during a timed heat
- **THEN** no Box heats or turns a spool until an operator starts it again, including when QIDI's saved drying record says a Box was drying

## MODIFIED Requirements

### Requirement: Turning empty QIDI Box slots' spools while the Box heats
While a USB QIDI Box heater has a nonzero target, Valve Oil configuration SHALL turn each empty slot of that Box back 25 mm at 20 mm/s every 300 s, one slot at a time, starting 300 s after the target is set. A slot is empty only when its saved vendor state is `0`, it is neither `slot_sync` nor `last_load_slot`, and its inlet sensor reads no filament. Turns SHALL NOT hold back or reorder toolhead motion.

#### Scenario: Box heat on during a print
- **WHEN** a print runs from a Box slot with that Box's heater target set, and other slots of the Box hold spools with no filament fed
- **THEN** each of those slots turns its spool every 300 s, scheduled on the slot motor's own motion queue after every step Klipper has already generated, and the print does not pause or slow
- **AND** slots with filament at the inlet, parked at the hub, or loaded do not move

#### Scenario: Turning switched off or not due
- **WHEN** the Box heater target is 0, the print is paused, or a vendor Box task or tool change is running
- **THEN** no slot of that Box starts a turn

#### Scenario: The motor after a turn
- **WHEN** a turn has run
- **THEN** the slot motor is handed back to the vendor Box code, disabled again if it was disabled
- **AND** a motor the vendor Box code took during the turn stays enabled and gets its vendor kinematics back once the vendor's moves have run

## REMOVED Requirements

### Requirement: No print start while a QIDI Box dries
**Reason**: Drying is timed Box heat. QIDI's drying timer, whose `RUN_STEPPER` and `G4` turns stalled prints and crashed homing, no longer runs, and Valve Oil's spool turns don't touch the toolhead's queue.
**Migration**: None. A print starts while a Box heats on a timer, as it already does with a plain Box heater target.

### Requirement: No QIDI Box drying started during a print
**Reason**: The drying start commands start timed Box heat, which is safe during a print.
**Migration**: None. The commands that used to be refused during a print now start timed heat.
