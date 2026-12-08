## ADDED Requirements

### Requirement: Valve Oil's services run from one native program
Normal install and update SHALL run Valve Oil's services `vo-qidi-block`, `vo-remote-screen`, `vo-qidi-agent`, `vo-addons`, and `vo-status` from one package-built native program, each under its own unit name, user, groups, sandboxing, priority, CPU pinning, memory ceiling, and restart policy. Every interface those services offer SHALL stay as the other requirements describe it.

#### Scenario: An update from a release that ran them from Python
- **WHEN** an install or update replaces services an earlier release ran from Python files, and the operator, VO UI, the Fluidd fork, a Klipper module, or QIDI's Moonraker extension uses them
- **THEN** each service answers on the same address, routes, headers, messages, and agent methods, reads and writes the same files, and behaves as before
- **AND** a VO UI or Fluidd page loaded before the update keeps working once it reconnects, without a reload

#### Scenario: The services need no Python
- **WHEN** a service starts
- **THEN** no Python interpreter runs for it, and it starts whether or not the system Python or Moonraker's virtualenv is present or was changed by a QIDI update

### Requirement: Valve Oil's services stay within a resource budget
The services SHALL together hold at most 15 MB of proportional memory and use less CPU than the Python services they replaced, measured at idle on each supported printer over 60 s from `/proc`, with Klipper ready and no browser connected.

#### Scenario: The budget is checked before the program changes
- **WHEN** a release changes the services' program
- **THEN** the services are measured on a Max 4, a Plus 5, and a Smart 5 with that release installed, and the release ships the change only when the measurements are within the budget

#### Scenario: The remote screen while watched
- **WHEN** one viewer watches the touchscreen while the screen changes
- **THEN** the remote screen uses no more CPU than the Python service did on the same printer for the same screen

### Requirement: The services' program is installed and removed with the package
Install, update, rollback, and uninstall SHALL manage the services' program, the units that run it, and the Python files earlier releases ran the services from with the same recognition, journaling, preservation, and restoration as the other guarded host patches, independently of optional OS optimization policy.

#### Scenario: Install and update put the package's program in place
- **WHEN** install or update finds the program's path absent or holding an earlier package build
- **THEN** it puts the package build there owned by root and writable only by root, replaces the services' units, and restarts each changed service once, after the other host changes in the transaction
- **AND** a file at that path the package didn't put there is left unchanged and reported, and the services that would run from it keep running as before

#### Scenario: An earlier release's Python files are removed
- **WHEN** install or update finds the Python files an earlier release ran the services from, and they are the package's
- **THEN** it removes them once the services run from the program
- **AND** a Python file an operator changed is left in place and reported, and is not run

#### Scenario: A service that doesn't start
- **WHEN** a service doesn't start, or doesn't answer on its interface, after install or update replaces it
- **THEN** the run reports which service failed, and the host transaction puts that release's earlier files and units back, so the earlier service runs again

#### Scenario: Rollback and uninstall
- **WHEN** an update rolls back, or Valve Oil is uninstalled
- **THEN** rollback puts back the earlier release's program, Python files, and units, and uninstall stops and disables the services and removes the unchanged program and units, as for the other package services
