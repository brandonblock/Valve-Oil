## REMOVED Requirements

### Requirement: No print start while a QIDI Box dries
**Reason**: Supported managed jobs use print-aware temperature and feed admission rather than a blanket prohibition.
**Migration**: Apply the `box-drying` requirements only after replacing the relevant vendor timer and verifying feed ownership. Preserve the existing guard for unsupported paths.

### Requirement: No QIDI Box drying started during a print
**Reason**: Supported managed jobs can start during a print under the same material and feed safety policy.
**Migration**: Route supported starts to the single job owner; do not merely remove the guard or allow the vendor timed roller to run during printing.

## MODIFIED Requirements

### Requirement: Turning empty QIDI Box slots' spools while the Box heats
While a supported USB QIDI Box heater has a nonzero target, Valve Oil SHALL allow no drying turns or turns of an operator-selected set of eligible slots. Selection SHALL NOT override saved filament state, inlet sensing, loaded/synchronized ownership, or competing motor operations. Existing safe turn distances, speeds, and intervals SHALL be retained unless separately validated. Turns SHALL NOT hold back or reorder toolhead motion.

#### Scenario: Box heat on during a print
- **WHEN** a print feeds slot 1 and the operator selects only eligible unthreaded slot 4 for drying rotation
- **THEN** only slot 4 receives drying turns, even if other unthreaded slots are eligible
- **AND** the print's normal feed motion is unaffected

#### Scenario: A selected slot becomes ineligible
- **WHEN** filament is inserted into a selected slot or another Box operation needs its motor
- **THEN** pending drying turns for that slot are withdrawn and motor ownership is handed off safely before feeding
- **AND** clients retain the selection but show why that slot is not turning

#### Scenario: Turning switched off or not due
- **WHEN** rotation is disabled, the heater target is zero, the print is paused, or a conflicting Box or printer operation is active
- **THEN** no new drying turn starts

#### Scenario: The motor after a turn
- **WHEN** a turn completes or another operation takes ownership
- **THEN** vendor kinematics and motor-enable ownership are restored without disabling a motor in use

#### Scenario: Existing rotation preference
- **WHEN** the managed controller replaces a previously configured `vo_box_spool_roll` preference
- **THEN** the operator's enabled or disabled intent is preserved through one rotation policy
- **AND** the old preference does not run a second independent turning loop
