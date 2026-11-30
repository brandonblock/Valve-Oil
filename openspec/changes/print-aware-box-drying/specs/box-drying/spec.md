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
Valve Oil SHALL admit printing and drying together only when it owns the applicable drying and feed paths. It SHALL preserve the drying job under one common material/feed-safe ceiling independent of printing state and SHALL prevent filament feeding until a valid measured temperature is safe.

#### Scenario: Start a print during drying
- **WHEN** a print requests a slot in a Box with an active managed drying job
- **THEN** the requested temperature, rotation selection, and countdown are retained
- **AND** with unchanged inventory and measured temperature within the common ceiling, print start neither reduces the target nor introduces a cooling phase
- **AND** an eligible selected unthreaded spool can turn without stalling or reordering print motion

#### Scenario: Start drying during printing or change the next filament
- **WHEN** drying is requested during a print, or a load, tool change, runout replacement, resume, or insertion changes the filament that will feed
- **THEN** the same material and measured-temperature checks apply before the affected feed
- **AND** invalid material or temperature data prevents unsafe heating or feeding and reports the reason

#### Scenario: Print finishes with filament still threaded
- **WHEN** a print ends or is cancelled while its drying job still has time remaining
- **THEN** the drying job continues without resetting its deadline
- **AND** finishing or cancelling the print does not raise its target or change the ceiling for unchanged contents

### Requirement: Material policy covers the whole chamber
The Box SHALL reuse `box_max_temp` from existing QIDI filament profiles and the existing minimum-across-materials rule, capped by heater configuration, for all declared spools including unthreaded ones. Drying, Heat, and direct commands SHALL enforce that same limit. No second material table, derived threshold, extra margin, or hotter drying-only mode SHALL be added. Unresolved profiles SHALL prevent heating until selected.

#### Scenario: Reuse a profile limit without alteration
- **WHEN** a declared spool uses a profile from the existing filament catalog
- **THEN** its material limit is that profile's `box_max_temp`, without a new type-name lookup or added offset
- **AND** changing the profile recomputes the Box limit through the same aggregation rule

#### Scenario: A profile disables heating
- **WHEN** any declared spool has `box_max_temp` equal to zero
- **THEN** heating is disabled for the Box
- **AND** zero is not used as a measured-temperature requirement for feeding; existing unheated feeding protections remain in effect

#### Scenario: A low-temperature spool shares the Box
- **WHEN** a requested drying temperature is unsafe for another declared spool in the same Box
- **THEN** the interface identifies the conflicting material and requires a compatible target or a declared inventory updated after removal before starting
- **AND** removal confirmation recomputes the limit and never overrides an incompatible or unknown material limit

#### Scenario: Reject a hotter drying-only request
- **WHEN** any client requests a target above the shared ceiling while the printer is idle
- **THEN** the request is refused without changing the existing job or heater target
- **AND** selecting Dry rather than Heat, a different active slot, or different rotation slots does not bypass the ceiling

#### Scenario: Actual temperature exceeds the shared ceiling
- **WHEN** overshoot, residual heat, or an inventory change leaves measured temperature above the shared positive profile limit
- **THEN** the target is reduced as needed and feed waits for valid measured safe temperature without blocking cancellation
- **AND** missing or stale temperature data or a cooling timeout prevents feed and reports a reason

#### Scenario: Reduced-temperature completion
- **WHEN** a newly declared material lowers the shared ceiling below an active drying target
- **THEN** the target is reduced and clients show the effective target and limiting material while retaining the same countdown
- **AND** a subsequent print completion or inventory change does not automatically restore the earlier hotter request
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
