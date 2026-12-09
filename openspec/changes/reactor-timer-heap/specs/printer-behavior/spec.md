## ADDED Requirements

### Requirement: Valve Oil's Klipper keeps Klipper's timer order
On Valve Oil's Klipper, the reactor SHALL run the timers due at each wake in the order they were registered, each at most once a wake and judged by its due time when its turn comes, and SHALL wake at the times Klipper's scan of every timer would, however it stores the timers.

#### Scenario: A timer yields until now
- **WHEN** a timer's callback pauses until now, as the toolhead does when it may be falling behind and the print file's reader does every 25 ms
- **THEN** every other timer already due runs before the callback carries on

#### Scenario: A callback changes timers
- **WHEN** a timer's callback reschedules, registers, or unregisters timers
- **THEN** a timer registered after it runs in the same wake if it is due by its turn, and one registered before it, or during the wake, waits for the next wake

#### Scenario: Same print
- **WHEN** a print file runs through Valve Oil's Klipper in batch mode on a fixed clock
- **THEN** every timer runs in the same order and at the same times, and every planned move and step is the same, as with Klipper's scan
