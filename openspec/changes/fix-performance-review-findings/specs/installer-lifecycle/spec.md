# Spec Delta

## MODIFIED Requirements

### Requirement: Valve Oil's services run from one native program
Normal install and update SHALL run Valve Oil's services `vo-qidi-block`, `vo-remote-screen`, `vo-qidi-agent`, `vo-addons`, `vo-status`, and `vo-ssh-console` from one package-built native program, each under its own unit name, user, groups, sandboxing, priority, CPU pinning, and restart policy. `vo-ssh-console` SHALL start only when a browser connects to it. Every interface those services offer SHALL stay as the other requirements describe it.

#### Scenario: An update from a release that ran them from Python
- **WHEN** an install or update replaces services an earlier release ran from Python files, and the operator, VO UI, the Fluidd fork, a Klipper module, or QIDI's Moonraker extension uses them
- **THEN** each service answers on the same address, routes, headers, messages, and agent methods, reads and writes the same files, and behaves as before
- **AND** a VO UI or Fluidd page loaded before the update keeps working once it reconnects, without a reload

#### Scenario: The services need no Python
- **WHEN** a service starts
- **THEN** no Python interpreter runs for it, and it starts whether or not the system Python or Moonraker's virtualenv is present or was changed by a QIDI update

#### Scenario: Memory without a unit ceiling
- **WHEN** a service runs on a supported printer, whose kernel has no memory cgroup controller to enforce a unit's memory ceiling
- **THEN** its unit sets no memory ceiling, and the program holds its own memory within the resource budget, which measurement checks

### Requirement: Valve Oil's services stay within a resource budget
The services SHALL together hold at most 15 MB of proportional memory and use less CPU than the Python services they replaced, measured at idle on each supported printer over 60 s with Klipper ready and no browser connected. A service's CPU SHALL be measured from its unit's cgroup, so the commands it starts count toward it, and its memory per process from `/proc`.

#### Scenario: The budget is checked before the program changes
- **WHEN** a release changes the services' program
- **THEN** the services are measured on a Max 4, a Plus 5, and a Smart 5 with that release installed, and the release ships the change only when the measurements are within the budget

#### Scenario: The remote screen while watched
- **WHEN** one viewer watches the touchscreen while the screen changes
- **THEN** the remote screen uses no more CPU than the Python service did on the same printer for the same screen
