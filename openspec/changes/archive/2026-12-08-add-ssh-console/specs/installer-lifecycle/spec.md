# Spec Delta

## MODIFIED Requirements

### Requirement: Valve Oil's services run from one native program
Normal install and update SHALL run Valve Oil's services `vo-qidi-block`, `vo-remote-screen`, `vo-qidi-agent`, `vo-addons`, `vo-status`, and `vo-ssh-console` from one package-built native program, each under its own unit name, user, groups, sandboxing, priority, CPU pinning, memory ceiling, and restart policy. `vo-ssh-console` SHALL start only when a browser connects to it. Every interface those services offer SHALL stay as the other requirements describe it.

#### Scenario: An update from a release that ran them from Python
- **WHEN** an install or update replaces services an earlier release ran from Python files, and the operator, VO UI, the Fluidd fork, a Klipper module, or QIDI's Moonraker extension uses them
- **THEN** each service answers on the same address, routes, headers, messages, and agent methods, reads and writes the same files, and behaves as before
- **AND** a VO UI or Fluidd page loaded before the update keeps working once it reconnects, without a reload

#### Scenario: The services need no Python
- **WHEN** a service starts
- **THEN** no Python interpreter runs for it, and it starts whether or not the system Python or Moonraker's virtualenv is present or was changed by a QIDI update
