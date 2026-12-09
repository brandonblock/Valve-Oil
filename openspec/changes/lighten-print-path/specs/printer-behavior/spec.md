## ADDED Requirements

### Requirement: The print file shares the main loop
On Valve Oil's Klipper, the print file's reader SHALL let Klipper's due timers and requests run once it has run lines for 25 ms since it last did, as well as at each read of the file, and the print SHALL make the same moves and steps at the same times.

#### Scenario: Restart after a standstill
- **WHEN** the toolhead primes its moves after an `M400`, a dwell, a heater wait or a tool change, and the reader runs lines without the toolhead pausing it
- **THEN** heaters, MCU traffic and Moonraker requests run at least every 25 ms plus one line, instead of once per 8 KB of the file

#### Scenario: Same print
- **WHEN** a print file runs through Valve Oil's Klipper in batch mode
- **THEN** every planned move and every step sent to the boards is the same as without the timed yield

## MODIFIED Requirements

### Requirement: Blank script lines skipped
Klipper SHALL skip blank lines from macros and scripts while the printer is ready, with the result its default handler gives them today. On QIDI's Klipper this SHALL apply only when the vendor function matches its original, listed as the upstream Klipper fixes are. Valve Oil's Klipper SHALL skip comment lines the same way, logging each at debug level as its default handler does.

#### Scenario: Macro with blank lines
- **WHEN** a macro renders blank lines between its commands while the printer is ready
- **THEN** its commands run as before and the blank lines produce no reply or error

#### Scenario: Blank line while Klipper is not ready
- **WHEN** a blank line arrives while the printer is not ready, or from a source that needs an acknowledgement
- **THEN** it is handled as before

#### Scenario: Comment lines in a print file
- **WHEN** a print file or macro sends a line starting with `;` to Valve Oil's Klipper while the printer is ready
- **THEN** the line produces no reply or error, as before, and is logged at debug level
- **AND** from the console, which needs an acknowledgement, or while the printer is not ready, it is handled as before
