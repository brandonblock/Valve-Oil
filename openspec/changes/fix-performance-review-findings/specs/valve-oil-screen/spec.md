# Spec Delta

## MODIFIED Requirements

### Requirement: The VO screen yields to printing
The VO screen SHALL run with lower priority than the print-critical services, off the CPUs reserved for Klipper, and within a CPU limit. On every supported printer it SHALL use at most 1% of a core while the printer is idle and 2% while it prints, hold at most 10 MB resident, show a tap's result on the panel within 20 ms, and draw its first frame within 1 second of starting.

#### Scenario: Print with the VO screen on the touchscreen
- **WHEN** a print runs with the VO screen on the touchscreen
- **THEN** the VO screen's service stays within its CPU limit and off Klipper's CPUs, and uses at most 2% of a core

#### Scenario: Memory without a unit limit
- **WHEN** the VO screen runs on a supported printer, whose kernel has no memory cgroup controller to enforce a unit's memory limit
- **THEN** the VO screen holds itself to 10 MB resident, which measurement checks

#### Scenario: Tap during a print
- **WHEN** an operator taps a button on the VO screen during a print
- **THEN** the panel shows the result within 20 ms
