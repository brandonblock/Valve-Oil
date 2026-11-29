## ADDED Requirements

### Requirement: One printer-owned drying job per supported Box
Valve Oil SHALL own one timed drying job per supported USB Box across all supported start and stop surfaces. The job SHALL retain requested temperature, effective temperature, duration, remaining time, and rotation selection independently of browser connections. Invalid starts SHALL leave the previous state unchanged.

#### Scenario: Start from a legacy client and reconnect another client
- **WHEN** a supported touchscreen or console command starts drying and Valve Oil UI connects later
- **THEN** both clients observe the same job and remaining time without creating a second timer

#### Scenario: Stop or expiry
- **WHEN** the job is stopped, its heater is explicitly turned off, or its duration expires
- **THEN** its pending drying turns and drying-owned heat stop, without cancelling a print or another Box's job
- **AND** repeating stop does not restart or alter any other operation

### Requirement: Drying adapts to printing and feeding
Valve Oil SHALL admit printing and drying together only when it owns the applicable drying and feed paths. It SHALL preserve the drying job while applying a safe common-chamber temperature and SHALL prevent filament feeding until a valid measured temperature is safe.

#### Scenario: Start a print during drying
- **WHEN** a print requests a slot in a Box with an active managed drying job
- **THEN** the requested temperature, rotation selection, and countdown are retained
- **AND** the effective target is reduced when required and filament feed waits for measured safe temperature without blocking cancellation
- **AND** an eligible selected unthreaded spool can turn without stalling or reordering print motion

#### Scenario: Start drying during printing or change the next filament
- **WHEN** drying is requested during a print, or a load, tool change, runout replacement, resume, or insertion changes the filament that will feed
- **THEN** the same material and measured-temperature checks apply before the affected feed
- **AND** invalid material or temperature data prevents unsafe heating or feeding and reports the reason

#### Scenario: Print finishes with filament still threaded
- **WHEN** a print ends or is cancelled while its drying job still has time remaining
- **THEN** the drying job continues without resetting its deadline
- **AND** its effective target rises only if every current chamber material and filament-path restriction permits it

### Requirement: Material policy covers the whole chamber
The safe target SHALL account for all declared materials in a Box, not only the selected rotation slots or the active print slot. The same limits SHALL apply to untimed manual heating and direct heater commands. The operator SHALL be able to declare unthreaded spools. Unknown material limits and incompatible contents SHALL be resolved before admitting a high-temperature job, rather than silently treated as safe.

#### Scenario: A low-temperature spool shares the Box
- **WHEN** a requested drying temperature is unsafe for another declared spool in the same Box
- **THEN** the interface identifies the conflicting material and requires a compatible target or a declared inventory updated after removal before starting
- **AND** removal confirmation recomputes the limit and never overrides an incompatible or unknown material limit

#### Scenario: Reduced-temperature completion
- **WHEN** a print limits the drying target below the requested temperature
- **THEN** clients show the effective target and reason while retaining the same countdown
- **AND** expiry reports the end of the timed session, not measured dryness or an equivalent full-temperature drying result

### Requirement: Hardware interruptions never resume heat silently
Klipper restart, power loss, Box disconnect, thermal faults, and invalid temperature feedback SHALL terminate unsafe outputs and expose an interrupted or fault state. Recovery SHALL require an explicit new drying start. An active-job recovery record SHALL be persisted before enabling outputs, so abrupt power loss can be distinguished from normal completion after restart.

#### Scenario: Reconnect after an interruption
- **WHEN** the printer or Box becomes available again after a drying interruption
- **THEN** no saved job reheats or starts turning a spool automatically
- **AND** the operator can distinguish interruption from normal completion

### Requirement: Compatibility never bypasses ownership or installation locks
Unsupported Box stacks SHALL retain their existing safety behavior. Managed drying SHALL honor installation and firmware-operation locks, and legacy entry points SHALL not start an independent vendor rotation timer.

#### Scenario: An unsupported or locked operation is requested
- **WHEN** a drying or feed request cannot use a verified safe owner or conflicts with an installation lock
- **THEN** it is refused with a concrete reason and no conflicting heater or motor action starts
