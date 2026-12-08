# live-accelerometer Specification

## Purpose

Shows the toolhead accelerometer live in Valve Oil UI, so operators can see resonances as they happen: a knock on the toolhead, one held frequency, or a Shake&Tune test while it runs.

## Requirements

### Requirement: The accelerometer streams while someone watches
While Valve Oil UI shows the Motion tab on a printer with a `[resonance_tester]` section and an accelerometer, the accelerometer SHALL stream to it. The stream SHALL stop within 10 seconds after the last viewer leaves or loses its connection, including when Valve Oil's services stop.

#### Scenario: Operator opens Motion
- **WHEN** the operator opens Motion on an idle printer
- **THEN** several times a second, with no toolhead motion, Motion updates the spectrum of each axis and their sum, a waterfall of recent spectra, each axis's signal and level, and the strongest peaks with frequency, damping ratio and axis
- **AND** it shows the chip's sample rate and overflow count

#### Scenario: Last viewer leaves
- **WHEN** the only page showing Motion closes, or its network connection drops
- **THEN** the accelerometer stops measuring within 10 seconds

### Requirement: Live view never runs during a print or unattended
The live view SHALL NOT start while a print is printing or paused, and it SHALL stop when one starts. A live view with no test or hold running SHALL pause after 10 minutes until the operator resumes it. Tests and holds SHALL keep running however the viewer behaves.

#### Scenario: A print starts while Motion is open
- **WHEN** a print starts while the live view streams
- **THEN** the stream stops, and Motion says the live view waits for the print to end

#### Scenario: Left open for a long time
- **WHEN** Motion has streamed for 10 minutes with no test or hold running
- **THEN** the stream pauses, and Motion offers to resume it

### Requirement: Tap test
Motion SHALL offer a tap test that needs no motion. After the operator starts it, the next knock on the toolhead SHALL be recorded until its ringing dies away. Motion then lists the resonances it rang at, each with its frequency, damping ratio and axis. A tap test SHALL end without a result if no knock comes within 15 seconds.

#### Scenario: Operator knocks the toolhead
- **WHEN** the operator starts a tap test and knocks the toolhead once
- **THEN** Motion lists each ringing resonance's frequency, damping ratio and axis, and the waterfall shows the ringing fade

#### Scenario: No knock
- **WHEN** no knock comes within 15 seconds of starting a tap test
- **THEN** the tap test ends and says it heard no knock

### Requirement: Holding one frequency
Motion SHALL let the operator shake the toolhead on X or Y at one frequency between 5 Hz and the configured maximum, at the resonance test's acceleration per Hz. A change of frequency or axis SHALL take effect within one second without stopping the motion. A hold SHALL need a homed printer and confirmation, and SHALL start by moving to the test point.

#### Scenario: Operator sweeps by hand
- **WHEN** the operator holds X at 30 Hz and drags the frequency slider to 45 Hz
- **THEN** the toolhead keeps shaking, follows the slider within a second, and the spectrum shows the peak growing near the resonance

#### Scenario: Hold refused
- **WHEN** the printer prints, is paused, isn't homed, or runs another tool
- **THEN** Shake is disabled with the reason, and nothing moves

### Requirement: A hold always ends
A hold SHALL stop when the operator stops it, after 2 minutes, or when Motion's last viewer leaves. Acceleration and input shaping SHALL then be what they were before the hold.

#### Scenario: Hold ends
- **WHEN** the operator presses Stop, 2 minutes pass, or the page closes
- **THEN** the toolhead stops within a second, and acceleration and input shaping are what they were before the hold

### Requirement: Live stream doesn't burden Klipper
While the accelerometer streams, Klipper's process SHALL hold no sample beyond the batch it is passing on, and SHALL drop a batch rather than wait when the receiver is slow. The stream SHALL add no work to Moonraker.

#### Scenario: A slow receiver
- **WHEN** Valve Oil's services stall for several seconds while the accelerometer streams
- **THEN** Klipper's memory doesn't grow, Klipper keeps serving requests, and the live view resumes with a gap
