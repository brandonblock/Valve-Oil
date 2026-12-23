# pause-cancel-and-resume Specification

## Purpose

What happens when a print stops short of its end: pauses and their alerts, runouts and continuing from them, cancelling,
cancelled parts, and resuming after a power loss. Also the light that shows a print finished.

## Requirements

### Requirement: Safe print transitions and helpers
Valve Oil's cut, purge, cooldown, cleaning, calibration, and cancel helpers MUST preserve caller state, guard optional hardware, and avoid delayed or error-path actions that can affect a later print. Print-start cleaning SHALL keep staged cooldown wiping with mixed-speed pre-scrape motion and fast finishing after the cooled rear-bed scrape, as ordered by `openspec/contracts/gcode-paths/start-print.path.json`. Chute wipes SHALL release waste with package-owned motion, not vendor cleanup commands.

#### Scenario: Cut and cleanup preserve caller state
- **WHEN** Valve Oil cut, purge, chute, chamber, or Box-heater helpers run
- **THEN** motion modes, extrusion modes, and temporary acceleration are restored
- **AND** optional Box objects are called only when available and valid
- **AND** fixed waits are reduced without replacing required motion completion waits

#### Scenario: Slicer filament change avoids a double cut on every firmware
- **WHEN** a Valve Oil slicer filament change runs
- **THEN** exactly one cut occurs: Valve Oil's cut when the vendor tool-change flow is absent, or the vendor flow's cut when it is present
- **AND** when the vendor flow is present, the toolhead goes from the print to the cutter without first visiting the chute; the vendor flow moves to the chute after cutting
- **AND** when the vendor flow returns without moving the toolhead, as it does with no USB Box, with **Use QIDI Box** off, or when the new tool keeps the loaded slot, nothing is cut and the toolhead moves to the chute before the change's heat-up and purge, as stock G-code does
- **AND** Valve Oil's macros recognize a slicer filament change from print state, so slicer G-code passes no tool-change parameter
- **AND** the same slicer G-code remains correct with older supported firmware

#### Scenario: Slicer filament change that keeps the loaded Box slot skips the reheat
- **WHEN** a Valve Oil slicer filament change runs during a print under the vendor tool-change flow
- **AND** the Box slot loaded before the change is still loaded, with filament at the toolhead, when the slicer's filament-change heat wait runs
- **THEN** the nozzle returns to its pre-change target instead of waiting at the filament-change temperature
- **AND** the chute visit, purge, wipe, and the slicer's later temperature commands run unchanged
- **AND** a change that loads another slot, a direct-feed spool change, a stale record from an earlier change, and older firmware keep the slicer's heat wait

#### Scenario: Valve Oil's cut keeps the vendor reliability sequence
- **WHEN** Valve Oil's filament cut or the stock-named cutter macro used by vendor flows runs
- **THEN** the move off the cutter's side, how far the press goes, and the exit position are the newest supported stock cut's for that printer, and so is the cutter approach point where it is clear of the stock cut's guard, and otherwise it is the stock cut's X off the cutter's side at the stock approach Y
- **AND** the toolhead reaches the approach point in one diagonal move and presses once, and the stock cut's extruder release, its dwells and held presses, and its idle dwell after the toolhead leaves the cutter are omitted
- **AND** the stock-named cutter macro homes only X and Y, and only when they need it, sets absolute positioning, and otherwise leaves the same modal state as stock for vendor callers

#### Scenario: Pre-scrape wiping retains the cooldown stages
- **WHEN** a fresh Box or external-spool start reaches an existing guarded pre-scrape chute wipe
- **THEN** each wipe uses two broad alternating-speed cycles followed by three finishing cycles at commanded 100 mm/s
- **AND** existing repeated cooldown wipe stages, temperature thresholds, conditional execution, purge quantities, and waste-release positioning are preserved rather than collapsed into one wipe
- **AND** the existing cooled rectangular rear-bed scrape is followed by three small circles with its cable-chain orientation and temperature safety gate intact

#### Scenario: Cooled scraping finishes with fast chute wiping
- **WHEN** a fresh Box or external-spool start completes its rear-bed scrape and guarded chute cleanup is available
- **THEN** the nozzle lifts clear and returns safely to the chute before performing four back-and-forth finishing cycles at commanded 200 mm/s
- **AND** waste-release positioning completes before leveling
- **AND** unavailable vendor cleanup objects are not called

#### Scenario: Valve Oil's cleanup uses fast non-extruding silicone wipes
- **WHEN** retained-filament startup, non-start purge cleanup, unload cleanup, or staged end cleanup reaches an existing silicone-wiper pass
- **THEN** it retains four back-and-forth finishing cycles at commanded 200 mm/s and its existing exit motion
- **AND** no mixed-speed pre-scrape pattern is substituted into these unrelated cleanup paths

#### Scenario: Wipe motion preserves state and unrelated cleanup
- **WHEN** either Valve Oil wipe pattern executes with the nozzle already positioned at the rear wiper
- **THEN** it preserves caller motion and extrusion modes, feed settings, and acceleration
- **AND** the wipe itself performs no extrusion, Y/Z repositioning, heater changes, fixed dwell, or bed scraping
- **AND** retained-filament startup, non-start purge cleanup, manual loading, unload cleanup, staged end cleanup, vendor cleanup commands, and slicer filament-change sequences retain their existing behavior
- **AND** retained-filament startup does not gain a rear-bed scrape or post-scrape sequence

#### Scenario: Chute waste release does not depend on vendor cleanup commands
- **WHEN** a Valve Oil chute wipe finishes
- **THEN** the toolhead leaves the chute and re-enters it at the trash position so the waste drops
- **AND** vendor `CLEAR_FLUSH` and `CLEAR_OOZE` are not called, so the release still happens on firmware that removes them
- **AND** caller motion modes and acceleration are restored

#### Scenario: End-print performs staged cooldown safely
- **WHEN** normal slicer end G-code runs
- **THEN** the toolhead reaches the chute, filament preparation and heater shutdown occur, and staged cooling and wiping complete before print end
- **AND** bed lowering follows the shared slicer rule
- **AND** delayed fan shutdown cannot turn off a fan used by a new or paused print
- **AND** OrcaSlicer applies the configured completion exhaust only when the last filament has both air filtration and its on-completion option on, while QIDI Studio passes zero and omits unsupported indexed completion-air placeholders

#### Scenario: Operator cancellation cools the nozzle before parking
- **WHEN** the operator stops a print with `CANCEL_PRINT`, from Fluidd, the touchscreen, or the console
- **THEN** the nozzle heater turns off and, with the nozzle at or above 170°C, the part fan runs at full before any park move
- **AND** the toolhead parks at the waste chute as the next scenario describes
- **AND** the part fan stays at full through the vendor print end until the nozzle is below 170°C, without holding the G-code queue
- **AND** a print started since, or an operator fan command, keeps the fan where it set it

#### Scenario: Operator cancellation drops the bed and parks at the chute without homing
- **WHEN** `CANCEL_PRINT` parks the toolhead, on every supported printer
- **THEN** with Z homed in Klipper's toolhead, the bed first drops 20 mm, or less where Z's travel ends sooner
- **AND** with X and Y homed in Klipper's toolhead, the toolhead then moves to the waste chute by the printer's chute approach, within its rear limits, at the height the drop left it
- **AND** the park follows Klipper's homed axes, not the vendor's own homed flag, so a print resumed after a power loss, whose Z the vendor resume sets without homing, still drops and parks
- **AND** an axis that isn't homed isn't moved, so without Z homed the toolhead goes to the chute at its height, and without X and Y homed it stays where it is
- **AND** the park never homes, cuts, wipes, purges, or extrudes

#### Scenario: Operator cancellation ends probing in progress
- **WHEN** the operator cancels a print through Klipper's `pause_resume/cancel` endpoint, as Fluidd and Valve Oil UI do, while print start probes the bed, on QIDI's Klipper or Valve Oil's
- **THEN** the probing ends before its next probe touch, with an error, and `CANCEL_PRINT` runs
- **AND** the print stays recorded as cancelled, and the error that ended the probing does not run the error cancellation
- **AND** scripts started after the cancel, `CANCEL_PRINT` and the next print's mesh included, probe as before

#### Scenario: Error cancellation drops the bed and parks nothing
- **WHEN** Valve Oil error cancellation executes
- **THEN** heaters, fans, optional Box heat, pause state, and print state are cleaned up before base cancellation
- **AND** with Z homed in Klipper's toolhead, the bed drops 50 mm, or less where Z's travel ends sooner, and without Z homed it doesn't move
- **AND** no homing, parking, wiping, or other toolhead motion occurs

#### Scenario: Operator helpers remain guarded and available
- **WHEN** Valve Oil macros load
- **THEN** supported bed-screw, probe-accuracy, mapping-reset, and startup reporting helpers are available
- **AND** each helper validates required printer state and hardware bounds before acting

### Requirement: Any part-fan command ends the cancel cooldown
After a cancel starts its nozzle cooldown, any command that sets the part fan's speed, `M106`, `M107`, or `SET_FAN_SPEED FAN=cooling_fan` from the console, Fluidd, or Valve Oil UI, SHALL end the cooldown, so the cooldown no longer changes the fan. `M107` during the cancel's own print end SHALL still leave the fan at full.

#### Scenario: Fan slider during the cooldown
- **WHEN** an operator sets the part fan with a fan slider while the cancel cooldown holds it at full
- **THEN** the fan stays at the operator's speed after the nozzle cools below 170 °C

#### Scenario: Commands with no cooldown running
- **WHEN** a print sends part-fan commands and no cancel cooldown is active
- **THEN** the cooldown's state is not written

### Requirement: Paused prints cancel after the pause timeout
A paused print's idle timeout SHALL be the hours in the `vo_pause_timeout_hours` saved variable, or QIDI's 72 when it is absent or not a positive number. When that idle timeout runs out with the print still paused, the print SHALL be cancelled as Fluidd's cancel does.

#### Scenario: Pause sets the timeout
- **WHEN** `PAUSE` pauses a print, including a `PAUSE` that fails after pausing
- **THEN** Klipper's idle timeout becomes `vo_pause_timeout_hours` hours, or 72 hours
- **AND** a `PAUSE` while already paused leaves the timeout unchanged

#### Scenario: Timeout on a paused print
- **WHEN** the idle timeout runs out while the print is paused
- **THEN** after QIDI's idle G-code, the file print ends, `CANCEL_PRINT` runs, and the console says why
- **AND** if `CANCEL_PRINT` fails, the error cancellation ends the print instead

#### Scenario: Timeout without a paused print
- **WHEN** the idle timeout runs out with no paused print
- **THEN** only QIDI's idle G-code runs

#### Scenario: The idle G-code's message
- **WHEN** QIDI's idle G-code runs, paused or not
- **THEN** its `Pause Timeout: Turn off heaters` line instead says how many hours nothing ran and that the heaters and part fan are off, and `klippy.log` records it
- **AND** an idle G-code without QIDI's line is left as it is

### Requirement: Nozzle off after CLEAR_NOZZLE outside a print
QIDI's `CLEAR_NOZZLE` SHALL run unchanged. When it ends or fails while no print is running or paused and QIDI's main status is ready, the nozzle heater SHALL be turned off and the console SHALL say so.

#### Scenario: Run on its own
- **WHEN** `CLEAR_NOZZLE` is run from the console or a macro button with no print or calibration running
- **THEN** after QIDI's purge and wipe the nozzle heater is off instead of at 140 °C, also when `CLEAR_NOZZLE` stops with an error

#### Scenario: Print start, calibration, and prints
- **WHEN** `CLEAR_NOZZLE` runs in a print, a paused print, QIDI's print start, or QIDI's bed calibration
- **THEN** the nozzle stays at QIDI's 140 °C for what follows

### Requirement: A print resuming is shown
Klipper's status SHALL report a `RESUME` as resuming for as long as it runs, however it was sent, and no longer once it ends, also when it ends with an error. While a paused print resumes, Valve Oil UI SHALL show it resuming, with the nozzle heating to its target until it reaches it and the purge and wipe after, and SHALL NOT offer **Resume** again.

#### Scenario: Resume heats, purges, and prints
- **WHEN** `RESUME` runs on a paused print, from Valve Oil UI, Fluidd, or the touchscreen
- **THEN** Valve Oil UI's top bar says **Resuming** and the print card names the nozzle heating, then the purge and wipe, without the card changing size
- **AND** once Klipper reports the print printing, the print card shows it printing

#### Scenario: Resume that stops with an error
- **WHEN** `RESUME` stops with an error and the print stays paused
- **THEN** Valve Oil UI shows the print paused, with **Resume**

### Requirement: Continue from another slot after a Box runout
While a print is paused because a QIDI Box slot ran out, VO UI SHALL show which slot ran out, suggest a loaded slot holding the same filament, and let the operator continue the print from any loaded slot or after loading a new spool into the empty slot. Continuing SHALL be refused unless the print is paused for a Box slot runout and the chosen slot has filament.

#### Scenario: Continue from another slot
- **WHEN** an operator continues a print paused by a Box slot runout from another loaded slot
- **THEN** the slot loads, the print resumes feeding from it, VO UI shows it as the feeding slot, and later tool changes to that tool use it

#### Scenario: Refill the same slot
- **WHEN** the operator loads a new spool into the slot that ran out and continues from it
- **THEN** the print resumes feeding from that slot

#### Scenario: Load fails
- **WHEN** the chosen slot fails to load
- **THEN** the print stays paused and VO UI shows why

### Requirement: Filament changes and pauses move inside cancelled parts
Valve Oil's configuration SHALL let moves through Klipper's object exclusion during a print from `TOOL_CHANGE_START` to `TOOL_CHANGE_END`, while the vendor tool change `T_MANAGER` runs, and while the print is paused, on every printer and whatever slicer wrote the file. A cancelled part's own lines outside those times SHALL still be dropped.

#### Scenario: Filament change inside a cancelled part
- **WHEN** a print reaches `TOOL_CHANGE_START` while inside a cancelled part, after the slicer's lift was dropped
- **THEN** before any other move, the nozzle moves straight up to the G-code's height at its position, and the cut, the extruder's pull-back and load, and the purge and wipe all move the toolhead and extruder
- **AND** after `TOOL_CHANGE_END`, the cancelled part's lines are dropped and the next part prints where the G-code puts it

#### Scenario: Paused inside a cancelled part
- **WHEN** the print is paused while inside a cancelled part
- **THEN** the pause's moves, from the pause's start, and any moves or extrusion made while paused move the toolhead and extruder, so the pause parks at the chute as it does outside a cancelled part
- **AND** once the print runs again, the cancelled part's lines are dropped

#### Scenario: A filament change that never ends
- **WHEN** `TOOL_CHANGE_START` is not followed by `TOOL_CHANGE_END` before the next `EXCLUDE_OBJECT_START` or `EXCLUDE_OBJECT_END`, or before the print file is reset
- **THEN** the filament change ends there, and the cancelled part's lines after it are dropped

### Requirement: Power-loss resume keeps cancelled parts skipped
When parts were cancelled before a power loss, optimized configuration SHALL, after the vendor power-loss resume puts the toolhead back, start the part the print file restarts inside, from the last part label before that point, on every printer. A cancelled part's lines SHALL be dropped from the first, and a restart inside a filament change SHALL move as a filament change inside a cancelled part does. A vendor resume that differs from the version this was written for SHALL run unchanged.

#### Scenario: Power lost inside a cancelled part
- **WHEN** power is lost while the print is inside a cancelled part and the vendor resume restarts the file inside it
- **THEN** none of the cancelled part's lines move the toolhead or extruder, and the next part prints where the G-code puts it

#### Scenario: Power lost during a filament change inside a cancelled part
- **WHEN** the vendor resume restarts the file between `TOOL_CHANGE_START` and `TOOL_CHANGE_END` inside a cancelled part
- **THEN** the toolhead lifts and goes to the chute before the rest of the filament change, which moves the toolhead and extruder, and the cancelled part's lines after `TOOL_CHANGE_END` are dropped

### Requirement: Power-loss resume starts from where the toolhead is
When the resume record holds the toolhead's position, the vendor power-loss resume SHALL take the toolhead to be there, SHALL NOT move it toward the print before X and Y are homed, and SHALL then put it at the print's height as the vendor resume does. A record without the position, or a vendor resume that differs from the version this was written for, SHALL resume unchanged.

#### Scenario: Resumed after a pause
- **WHEN** a print paused, its pause raised Z, and the print is resumed after a power cut or a Klipper stop
- **THEN** the nozzle comes down to the height the print stopped at, not the pause's raise above it

#### Scenario: Resumed after a stop while printing
- **WHEN** the print stopped while printing with a Z offset applied
- **THEN** the first move after the resume is at the height the print stopped at, with the vendor's restored offset

### Requirement: Power-loss resume waits for filament at the toolhead
The vendor power-loss resume SHALL NOT start while the toolhead's filament switch reports no filament, from any app or command, and the touchscreen and VO UI SHALL say to load filament first instead of offering to resume. A printer without the switch SHALL resume as before.

#### Scenario: Paused for a runout when the power went off
- **WHEN** a print paused for a runout loses power, the printer starts again, and the toolhead has no filament
- **THEN** the resume offer says to load filament first, a resume sent anyway is refused with that reason, and once filament reaches the toolhead the resume can start

### Requirement: External spool load alert
While QIDI's external spool load is in its bite or load step and the toolhead filament sensor has read no filament for at least 1 s, Valve Oil configuration SHALL play the call of the tune in `vo_load_alert_tune` on the beeper, again 20 s later, then every 45 s until 5 minutes after the wait started. When the sensor sees filament, it SHALL play the tune's answer. A wait that ends without filament SHALL end without the answer.

#### Scenario: Filament back out
- **WHEN** filament goes in, gets the answer, and comes back out while the load still waits
- **THEN** the next call plays 20 s after the answer

#### Scenario: Filament pushed in after a call
- **WHEN** an external spool load reaches its load step with the toolhead empty and the default tune
- **THEN** the beeper plays Fanfare's bugle call, and when the sensor sees filament it plays Fanfare's flourish

#### Scenario: Load stopped
- **WHEN** the operator stops the load while it waits
- **THEN** no answer plays and no further call plays

### Requirement: External spool load alert tunes
`vo_load_alert_tune` SHALL be `fanfare` (the default), `chime`, `cuckoo`, `arcade`, `robot`, `waltz`, or `off`, which plays nothing. Each tune SHALL play its notes at their own pitches, or its rhythm on a beeper left on/off. Each note and gap SHALL be at least 100 ms, and the beeper SHALL end off. The alert SHALL NOT move a motor, heat, or change QIDI's flow.

#### Scenario: Tune off
- **WHEN** `vo_load_alert_tune` is `off` and an external spool load waits for filament
- **THEN** the beeper stays silent, and the light still breathes amber unless `vo_load_alert_light` is `0`

### Requirement: External spool load alert light
On printers with QIDI's RGB light, while the alert's wait lasts, the light SHALL breathe amber, unless `vo_load_alert_light` is `0`. When the sensor sees filament, the light SHALL show green for 2 s and then return to the effect `VO_LIGHT_EFFECT` last set. A wait that ends without filament SHALL return the light at once. The alert SHALL NOT change `VO_LIGHT_EFFECT`'s saved effect.

#### Scenario: Light returns to the operator's effect
- **WHEN** the light was off and filament goes in during the wait
- **THEN** the light breathes amber during the wait, shows green for 2 s, and turns off

### Requirement: External spool load alert settings and test
Valve Oil UI SHALL show `vo_load_alert_tune` and, on printers with the RGB light, `vo_load_alert_light` in Settings → Printer, with a Play button that runs `VO_LOAD_ALERT_TEST` for the chosen tune. `VO_LOAD_ALERT_TEST [TUNE=] [PART=call|answer|both]` SHALL play a tune's call, answer, or both on the beeper, defaulting to the saved tune and both. It SHALL refuse an unknown tune or part, and a printer without a beeper.

#### Scenario: Previewing a tune
- **WHEN** the operator chooses Robot and presses Play
- **THEN** the beeper plays Robot's call, then its answer

### Requirement: Pause alert
When a print pauses without the operator asking, Valve Oil configuration SHALL play the call of the tune in `vo_load_alert_tune` on the beeper and breathe the RGB light amber when `vo_load_alert_light` is on, once the pause settles (no command running for 1 s), again 20 s later, then every 45 s until 5 minutes on. The alert SHALL end quietly when the print resumes or is cancelled.

#### Scenario: External spool runout
- **WHEN** the toolhead sensor runs out while printing from the external spool and the print pauses
- **THEN** the tune plays and the light breathes amber, and the reason is `external_runout`

#### Scenario: A runout continues by itself
- **WHEN** a Box slot runs out, the print pauses, and the printer loads another slot and resumes without the operator
- **THEN** no tune plays and no reason is reported

#### Scenario: The operator pauses
- **WHEN** the operator presses Pause in Valve Oil UI, the VO screen, or Fluidd
- **THEN** no tune plays and no reason is reported

#### Scenario: Resumed before the reminders end
- **WHEN** the print resumes 30 s after an alerting pause
- **THEN** no further call plays and the light goes back to what `VO_LIGHT_EFFECT` last set

#### Scenario: Loading during the pause
- **WHEN** an external spool load waits for filament while the print is paused on a runout
- **THEN** the load alert's call and answer play, and the pause alert plays nothing meanwhile

#### Scenario: Tune off
- **WHEN** `vo_load_alert_tune` is `off`
- **THEN** a pause plays nothing, and the light still breathes when `vo_load_alert_light` is on

### Requirement: The operator's own pause is quiet
A pause from Klipper's `pause_resume/pause` endpoint, or from a console script that is only `PAUSE`, `M601`, or `M25`, SHALL NOT alert or report a reason.

#### Scenario: PAUSE typed in a console
- **WHEN** the operator types `PAUSE` in Fluidd's console during a print
- **THEN** no tune plays and no reason is reported

### Requirement: Pause reason
While a print is paused without the operator asking, `vo_load_alert` SHALL report the reason, read once the pause settles and kept until the print resumes or is cancelled: `spool_choice`, `no_slot`, `tangled`, `external_runout`, `box_runout`, `reload_failed`, `box_step` with the Box step, `step_loss`, `z_offset`, or `paused_by_print`.

#### Scenario: A Box step fails
- **WHEN** QIDI's Box code pauses the print with its task paused on `EXT_CUT`
- **THEN** the reason is `box_step` and the step is `EXT_CUT`

#### Scenario: The Box load at print start fails
- **WHEN** print start pauses because its Box load failed
- **THEN** the reason is `box_step` and the step is `BOX_LOAD`

#### Scenario: The Z offset can't be measured
- **WHEN** print start pauses because its Z offset measurement failed, also after a retried Box load
- **THEN** the reason is `z_offset`

#### Scenario: A slicer pause
- **WHEN** the print file's `M600` pauses the print
- **THEN** the reason is `paused_by_print`

#### Scenario: A tool with no Box slot
- **WHEN** the print pauses to ask for a tool's slot
- **THEN** the reason is `no_slot`

### Requirement: Continue after any runout
A print paused by a Box slot runout or an external spool runout SHALL be able to continue, through `VO_RUNOUT_CONTINUE SLOT=<n>`, from a loaded Box slot of the same material family as the filament that ran out, in any color, or, after a Box slot runout, from the external spool (`SLOT=16`). When the filament that ran out has no type, every loaded slot SHALL be offered. `vo_box_runout_continue` SHALL report the choices, and any other slot SHALL be refused.

#### Scenario: Box runout to a slot of another color
- **WHEN** slot 1A with red PLA Matte runs out and 2B holds blue PLA Silk
- **THEN** 2B is offered, and continuing from it loads 2B and resumes at the print's temperature

### Requirement: A tool with no Box slot asks for one
A paused print that can't go on because a tool it uses is on no connected USB Box SHALL wait for a slot for it, from `VO_RUNOUT_CONTINUE SLOT=<n>`. `vo_box_runout_continue` SHALL report `cause` `no_slot`, the tool, the material family and color the file has for it, and the slots offered: the loaded slots of that family, or every loaded slot when the file doesn't say, then the loaded slots with no material set. The external spool SHALL NOT be offered.

#### Scenario: Resume without a slot
- **WHEN** `RESUME`, `RESUME_PRINT`, or `TRY_RESUME_PRINT` runs while a tool waits for a slot
- **THEN** nothing heats or moves, the console asks for the slot again, and the print stays paused

#### Scenario: Choosing the slot at print start
- **WHEN** print start waits for slots for T4 and T6, and the operator chooses one for T4
- **THEN** T4's slot is saved and the printer asks about T6
- **AND** the print start goes on from its filament prep once T6 has a slot

#### Scenario: Choosing the slot during a print
- **WHEN** the print paused on its change to T4 and the operator chooses 1A
- **THEN** T4's slot is saved as 1A, the resume loads it, and the print carries on
- **AND** the toolhead was at the chute when the print paused, so the resume goes back there and the file's purge lands in the chute

### Requirement: A resume waits for the external spool's load
While QIDI's external spool load waits for filament, `RESUME`, `RESUME_PRINT`, `TRY_RESUME_PRINT`, and `VO_RUNOUT_CONTINUE` of a paused print SHALL fail and say that the external spool is still loading. A load that was stopped, or that ended with an error, SHALL NOT hold the resume.

#### Scenario: Resume before the load is done
- **WHEN** a print is paused, the external spool's load waits for filament, and the operator resumes, with or without a Box
- **THEN** nothing moves, the print stays paused, and the load goes on once the toolhead sensor detects filament

#### Scenario: Resume on the screens
- **WHEN** a print is paused and the external spool's load waits for filament at the toolhead
- **THEN** Valve Oil UI and the VO screen show no Resume, and show it again once the filament is in or the load is stopped

#### Scenario: Continuing a Box runout from the external spool
- **WHEN** the operator chose the external spool after a runout, pushes the filament in, and resumes before it has loaded
- **THEN** the resume is refused, and the print resumes by itself once the load is done

### Requirement: The external spool load's own retry can't harm a print
The retry QIDI's external spool load sends from a timer SHALL wait for Klipper's G-code lock and SHALL run only while that load still waits for filament. An error in it SHALL NOT shut Klipper down.

#### Scenario: Another command is running
- **WHEN** QIDI's retry comes due while a command runs
- **THEN** the load carries on after that command ends

#### Scenario: The load failed or was replaced
- **WHEN** a retry comes due after the load failed or was stopped
- **THEN** nothing moves or heats

#### Scenario: The print ends or another starts
- **WHEN** the paused print the load was sent in is cancelled, or a print starts while the load waits
- **THEN** the load is stopped, and the nozzle turns off unless a print is running

### Requirement: No filament load starts while a print runs
`LOAD_FILAMENT_CONTROL`, `M604`, and a `FLOW_RETRY` of a failed Box flow SHALL fail while a print is running, unless the print file sent them, and say to pause the print first. The external spool's load SHALL also fail in a paused print with a USB Box and Use QIDI Box on, except as the choice after a Box slot runout.

#### Scenario: A load sent during a print
- **WHEN** the operator sends `M604` while a print runs
- **THEN** nothing moves or heats, and the print goes on

#### Scenario: Retrying a failed load after resuming
- **WHEN** the external spool's load failed, the operator resumed the print, and sends `FLOW_RETRY`
- **THEN** it is refused, and the print goes on

#### Scenario: The external spool with Use QIDI Box on
- **WHEN** a print is paused with Use QIDI Box on and the operator sends `M604`
- **THEN** nothing moves or heats, and the console says to continue from the external spool after a runout instead

### Requirement: A timelapse resumes only the pause it made
The delayed G-code of `TIMELAPSE_RENDER` and `TIMELAPSE_TAKE_FRAME` SHALL resume the print only while the pause that macro made lasts. While a print is paused, `TIMELAPSE_TAKE_FRAME` with Park Head on SHALL take no picture and move nothing.

#### Scenario: A hyperlapse during a paused print
- **WHEN** a print with a hyperlapse and Park Head on is paused past the hyperlapse's cycle
- **THEN** the toolhead stays where it is, the print stays paused, and `RESUME` heats the nozzle and carries on

#### Scenario: A cancelled print's video
- **WHEN** a print waiting for `TIMELAPSE_RENDER` is cancelled, and the next print is paused when the video is done
- **THEN** that print stays paused

### Requirement: The operator can pause, resume, and cancel during a timelapse's pause
While a print is paused only for a timelapse, `RESUME` SHALL go on from where the print stopped. `PAUSE`, a filament runout, and a motor slip SHALL pause the print as they do while it prints, and a cancel SHALL end it without an error. `RESUME` with the nozzle since turned off or cold, or with no filament where a resume checks for it, SHALL pause the print first and then resume as after any pause.

#### Scenario: Resume before the video or the picture is done
- **WHEN** a print waits for the timelapse and the operator resumes, whatever an earlier pause saved
- **THEN** the print goes on from where it stopped, with no wipe, no purge, and no move below its height

#### Scenario: Pause while a picture is taken
- **WHEN** the operator pauses, or the filament runs out, while the toolhead is parked for a picture
- **THEN** the toolhead goes to the chute with the nozzle off, and the print stays paused until the operator resumes

#### Scenario: Pause while the video is made after the print
- **WHEN** a print file sends `TIMELAPSE_RENDER` after `PRINT_END`, and the operator pauses or resumes before the video is done
- **THEN** nothing homes, moves, or heats

#### Scenario: Resume with the filament taken out
- **WHEN** a print waits for the timelapse, the toolhead sensor detects no filament, and the operator resumes
- **THEN** the print stays paused at the chute and asks for filament

### Requirement: A resume never shuts Klipper down
While a print is running or paused, an error QIDI's Box resume, load, unload, eject, or retry code raises SHALL end as a command error rather than an internal error that shuts Klipper down. A paused print SHALL stay paused with the nozzle off, so the operator can resume again or cancel. A resume with no print SHALL end the same way, with the nozzle off.

#### Scenario: A resume sent as the print ends
- **WHEN** `TRY_RESUME_PRINT` runs once the print has ended, with a tool saved that no connected Box has a slot for
- **THEN** Klipper keeps running and the command fails

#### Scenario: QIDI's resume looks up a slot that isn't there
- **WHEN** the saved tool, slot, or loaded slot is one no connected Box has, and the operator resumes
- **THEN** Klipper keeps running, the console shows the error, and the print is still paused

### Requirement: Material families for runouts
A filament's family SHALL be its `type` in QIDI's filament list or Valve Oil's filament catalog, without a trailing `+`, a filler suffix (`-CF`, `-GF`, with or without a number), an `-AERO` variant, or a support `-S`, with PET counted as PETG and every nylon (PA, PA6, PA12, UltraPA, PAHT) as PA.

#### Scenario: A filled filament to its plain one
- **WHEN** slot 1A with PLA-CF runs out and 1B holds PLA Basic
- **THEN** 1B is offered

#### Scenario: Another material isn't offered
- **WHEN** slot 1A with PLA runs out and 1B holds PETG
- **THEN** 1B isn't offered, and `VO_RUNOUT_CONTINUE SLOT=1` is refused

### Requirement: Continuing keeps the print's settings
Continuing after a runout SHALL keep the print's temperatures. A continue that changes between the Box and the external spool SHALL set Use QIDI Box for the rest of the print and put it back when the print ends.

#### Scenario: External runout to a Box slot
- **WHEN** the external spool set to PLA runs out during a print with a Box connected and 1C holds PLA
- **THEN** 1C is offered, and continuing from it turns Use QIDI Box on for the rest of the print, loads 1C, and resumes

#### Scenario: Box runout to the external spool
- **WHEN** a Box slot runs out and the operator chooses the external spool
- **THEN** Use QIDI Box is off for the rest of the print, the external load waits for filament, and the print resumes once it's loaded

#### Scenario: Unknown material
- **WHEN** the external spool has no filament set and runs out with a Box connected
- **THEN** every loaded Box slot is offered with its filament shown

### Requirement: Paused state and resume temperature follow stock PAUSE
Valve Oil's cancel of a paused print SHALL restore the G-code state named by the printer profile's `pause_state`, or `_KM_PAUSE_OVERRIDE_STATE` when the profile sets none. Valve Oil's resume of a paused Box print SHALL heat the nozzle in the chute to `RESUME_PRINT`'s `saved_extruder_temp`, or to its `etemp` where the firmware's `RESUME_PRINT` keeps the paused temperature there.

#### Scenario: Cancelling a paused print on a Q2
- **WHEN** a paused print is cancelled on a Q2
- **THEN** the G-code state QIDI's Q2 `PAUSE` saved as `PAUSE` is restored

#### Scenario: Resuming a Box print on firmware that keeps `etemp`
- **WHEN** a paused Box print resumes and `RESUME_PRINT` holds its paused temperature in `etemp`
- **THEN** the nozzle heats to that temperature in the chute before QIDI's Box resume cuts

#### Scenario: Pausing a Q2 print fed from the Box
- **WHEN** a Q2 print pauses while a Box slot feeds the extruder
- **THEN** every step of QIDI's Q2 `PAUSE` runs except the one that disables the Box feeder under a name Klipper does not know
- **AND** while a stopped home's made-up position stands, the lift and the park to QIDI's clear position are skipped, and the moves to the chute are absolute
- **AND** the pause raises no error

#### Scenario: Travelling away from the Q2 waste chute
- **WHEN** a print start, a lone X or Z home, or the bed soak test travels on a Q2 whose toolhead is behind the bed
- **THEN** the toolhead first moves straight forward to the bed's rear edge, Y270
- **AND** a lone X or Z home on another printer is unchanged

### Requirement: Continue a Box runout without the operator
Without a saved order, `vo_box_runout` SHALL decide a Box slot runout: `pause` pauses, `type` continues from the first offered slot of the same type in any color, and `type_color` from the first of the same type and color, a slot with the same filament, vendor, and color first. It SHALL skip the empty slot and the external spool and suppress the pause alert on success. Valve Oil UI and the VO screen SHALL offer it in Settings → Printer with a Box.

#### Scenario: Same type in another color
- **WHEN** slot 1A with black PLA Matte runs out with `type`, 1B holds white PLA Silk, and 1C holds PLA-CF
- **THEN** the print continues from 1B at its temperature, the tool uses 1B for the rest of the print, and no pause alert plays

#### Scenario: Same type and color
- **WHEN** slot 1A with black PLA Matte runs out with `type_color`, 1B holds white PLA Silk, and 1C holds black PLA Basic
- **THEN** the print continues from 1C

#### Scenario: Several spools in turn
- **WHEN** 1A runs out and the print continues from 1B, and later 1B runs out while 1C holds PLA
- **THEN** the print continues from 1C

### Requirement: A Box runout waits for the toolhead sensor
With a USB Box, Valve Oil SHALL ignore QIDI's distance-based runout (`AUTO_RELOAD_FUNC`), so a print uses the filament in the tube and the toolhead sensor takes the runout. It SHALL keep QIDI's `auto_reload_detect` on, so a tool change after a slot runs out purges the rest at the chute. Until saved, `vo_box_runout` SHALL follow the settings it replaced (`vo_box_runout_auto_continue` on is `type`, `auto_reload_detect` on is `type_color`, else `pause`), and Klipper's first start SHALL save it.

#### Scenario: Pause
- **WHEN** a Box slot's tail passes the hub without an order with `pause`
- **THEN** the print carries on without a purge and pauses for the operator when the toolhead sensor runs out, with the pause alert and the slots offered

#### Scenario: The tail leaves the slot's drive
- **WHEN** a Box slot's inlet clears and eight feeds in a row then leave the Box buffer asking for filament, so QIDI's wrap check unties the slot without pausing
- **THEN** the print carries on with the tail in the tube until the toolhead sensor runs out

#### Scenario: The toolhead sensor is off
- **WHEN** a Box slot runs out with the toolhead filament sensor turned off
- **THEN** the print carries on without pausing

#### Scenario: Updating from QIDI's reload
- **WHEN** Klipper starts with `auto_reload_detect` on and `vo_box_runout` unsaved
- **THEN** `vo_box_runout` is saved as `type_color` and `auto_reload_detect` stays on

### Requirement: When a runout doesn't continue by itself
A continue without the operator SHALL be tried once per runout. The print SHALL stay paused, with the pause alert and the slots offered, and `vo_box_runout_continue`'s error SHALL say why, when the filament that ran out has no type, no slot qualifies, or the picked slot doesn't load. After QIDI's own reload failed, or after an external spool runout, it SHALL NOT be tried.

#### Scenario: Nothing to pick
- **WHEN** 1A with PLA runs out with the setting on and the only other loaded slot holds PETG
- **THEN** the print stays paused, the pause alert plays, and the runout card says no other loaded slot holds PLA

#### Scenario: The picked slot doesn't load
- **WHEN** the picked slot fails to load
- **THEN** the print stays paused on the slot it had, with QIDI's reason, and no other slot is tried until the operator picks one

### Requirement: Choose Box backups in order
Between prints, Valve Oil UI and the VO screen SHALL let the operator save, clear and drag to reorder filled Box slots of the same known type regardless of brand or color. The order SHALL survive reconnects and restarts. Cancelling or disconnecting SHALL NOT submit or replay a save.

#### Scenario: Edit backups on the VO screen
- **WHEN** the operator opens Backups and changes the order
- **THEN** the sidebar and top bar remain visible and usable, and Back returns to the slots without saving

#### Scenario: Reorder or clear
- **WHEN** the operator drags 1B ahead of 1D and saves on one interface
- **THEN** the other shows 1B first, and clearing the list restores normal selection without changing global settings

#### Scenario: Invalid edit
- **WHEN** a print is running or paused, or a proposed backup is empty, the source itself, repeated, external or incompatible
- **THEN** the saved order stays unchanged and the printer does not start a load

### Requirement: Follow a Box backup order during a print
The order SHALL override the runout setting for the source and each backup, whether the Box or the toolhead detects the runout first. When the operator picks a spool after an ordered runout, the order SHALL carry on after the picked slot, and a pick that isn't in the order SHALL pause the print when it runs out. Each print SHALL start from the saved orders.

#### Scenario: Order across runouts
- **WHEN** the operator saves 1D followed by 1B for 1A, all PETG, and 1A runs out while 1C holds an identical spool
- **THEN** the print uses 1D first and then 1B if 1D runs out, whatever the runout setting
- **AND** if 1B runs out, the print pauses for manual recovery instead of picking 1C

#### Scenario: The operator picks after an ordered runout
- **WHEN** 1A's order is 1B, 1C, then 1D, 1B fails to load, and the operator picks 1C
- **THEN** the print continues from 1D when 1C runs out
- **AND** had the operator picked a slot that isn't in the order, the print pauses when that slot runs out, even if the runout setting could take another spool

#### Scenario: Changed or empty slots
- **WHEN** a listed slot no longer has filament of the same type at runout
- **THEN** the printer skips it before loading and pauses if none remain, without trying an unlisted slot or retrying a failed load

#### Scenario: The USB Box detects the end of the spool first
- **WHEN** 1A's tail passes the USB Box's hub with 1D listed as its backup and both hold PETG under different profiles
- **THEN** the print uses the rest of 1A's filament and continues from 1D once the toolhead sensor runs out

### Requirement: Status light progress
On printers with QIDI's RGB light, while a print runs and `VO_LIGHT_EFFECT` shows QIDI's status light, the light SHALL fill with the print's progress at least every 10 seconds, whether or not Valve Oil UI or another client is connected.

#### Scenario: A print started on the VO screen
- **WHEN** a print started from the VO screen reaches 76% with no browser open
- **THEN** the status light shows about 76% of the bar lit

#### Scenario: The operator's own effect
- **WHEN** a print runs while the light shows Rainbow
- **THEN** the light keeps showing Rainbow

### Requirement: Finished print light
On printers with QIDI's RGB light, when a print completes while `VO_LIGHT_EFFECT` shows QIDI's status light, the light SHALL breathe through `VO_LIGHT_EFFECT EFFECT=breathe` in the accent saved in Moonraker's database (`identity.color` in `valve_oil_ui`), or in Valve Oil's amber `#f2b05a` when none is saved or Moonraker doesn't answer. A cancelled or failed print, or a light showing another effect or off, SHALL NOT light. `vo_finish_light` `0` turns it off.

#### Scenario: A print completes
- **WHEN** a print completes on a printer whose accent is purple and whose light shows the status light
- **THEN** the light breathes purple, and Valve Oil UI and the VO screen show Breathe

#### Scenario: A cancelled print
- **WHEN** the operator cancels a print
- **THEN** the light doesn't breathe

#### Scenario: The operator's own effect
- **WHEN** a print completes while the light shows Rainbow
- **THEN** the light keeps showing Rainbow

#### Scenario: Klipper restarts after a finish
- **WHEN** Klipper restarts while the light breathes for a finished print
- **THEN** the light shows QIDI's status light and doesn't breathe again

### Requirement: Finished print light ends
The finished print light SHALL go back to the status light, with the colors `VO_LIGHT_EFFECT` had before, when the next print starts or `vo_finish_light` is turned off. An effect or color set meanwhile SHALL be left as set, and turning the light on after turning it off SHALL bring back the status light. Valve Oil UI SHALL offer `vo_finish_light` in Settings → Printer on printers with the RGB light.

#### Scenario: The next print starts
- **WHEN** the next print starts while the light breathes for the last one
- **THEN** the light goes back to QIDI's status light

#### Scenario: The operator changes the light
- **WHEN** the operator picks Solid while the light breathes for a finished print, then starts a print
- **THEN** the light stays Solid

#### Scenario: Turned off and on again
- **WHEN** the operator turns the light off while it breathes for a finished print, then turns it on
- **THEN** the light shows QIDI's status light

### Requirement: Continue after a tangled Box spool
When QIDI's USB Box code pauses a print because the Box can't feed the printing slot (`QDE_004_013`), Valve Oil SHALL treat the pause as a runout of the tool's slot, reported as tangled, with the same automatic continue and choices except the external spool. Continuing SHALL first unload the tangled slot and SHALL load the chosen slot only when the toolhead and hub sensors then read clear.

#### Scenario: Same type takes over
- **WHEN** 1A's PETG spool stops turning with `type`, QIDI's Box code pauses the print, and 1B holds PETG
- **THEN** 1A unloads, 1B loads, the print carries on from 1B at its temperature, and no pause alert plays

#### Scenario: Pause
- **WHEN** the same happens with `pause` and no backups
- **THEN** the print stays paused, the pause alert plays with the reason `tangled`, and 1B is offered but not 1A or the external spool

#### Scenario: The tangled slot doesn't unload
- **WHEN** 1A's filament stays at the toolhead after its unload
- **THEN** nothing else loads, the tool keeps 1A, and the runout card says 1A didn't unload

### Requirement: Tangled Box slots
A Box slot QIDI's Box code paused a print for SHALL be saved as Tangled in `vo_box_tangled`, across restarts, until `VO_BOX_TANGLE_CLEAR SLOT=<n>` clears it or the print resumes from it. A Tangled slot SHALL NOT be offered or picked after a runout, offered as a backup, or loaded with `LOAD_FILAMENT_CONTROL`, and SHALL eject as before.

#### Scenario: Freed by hand
- **WHEN** the operator frees 1A's filament during the pause and resumes
- **THEN** the print carries on from 1A, and 1A is no longer Tangled

#### Scenario: Loading a Tangled slot
- **WHEN** an operator loads a Tangled slot
- **THEN** the load is refused with how to clear the mark, and the slot loads once it's cleared

#### Scenario: Between prints
- **WHEN** QIDI's Box code reports a tangle with no print running
- **THEN** nothing pauses and no slot is marked

### Requirement: A Box load during a pause moves the tool
A Box slot loaded with `LOAD_FILAMENT_CONTROL` while a print is paused SHALL become the running tool's slot for the rest of the print, as a pick after a runout does, so the print resumes from it. A Box load between prints SHALL leave the tools' slots alone.

#### Scenario: Loaded from the Box card
- **WHEN** a print on T0 from 1A is paused and the operator loads 1B from the Box card, then resumes
- **THEN** the print carries on from 1B without unloading it, and T0 uses 1B for the rest of the print
### Requirement: Power-loss resume restores the printer before other commands run
While the vendor power-loss resume restores the printer, other G-code commands SHALL wait for the restore to finish, as they wait between a print's lines, on every printer. A command that holds the G-code lock while it waits for the print to stop, such as a pause or cancel, SHALL get the restore as the vendor runs it. A restore that fails SHALL end the print as a print line that fails does, with the heaters off.

#### Scenario: A command sent during the restore
- **WHEN** the operator sends a command, such as a home or park, while the resume homes, heats, or moves the toolhead back
- **THEN** the command runs once the restore has finished, and the print carries on

#### Scenario: The restore fails
- **WHEN** a command in the restore fails
- **THEN** the print ends with the nozzle and bed heaters off

### Requirement: Power-loss resume doesn't run the start G-code over the part
When the resume record is past the print file's first layer-change line, the `SET_PRINT_STATS_INFO CURRENT_LAYER` line both slicers write before each layer, the resume SHALL restart the file no earlier than that line, on every printer. A record before it, or a file without one, SHALL restart where the vendor resume does.

#### Scenario: Power lost early in the first layer
- **WHEN** power is lost while the first layer prints and the vendor's restart would fall inside the start G-code
- **THEN** the print carries on from the first layer's start without homing, probing, or priming again

#### Scenario: Power lost during the start G-code
- **WHEN** the record is still inside the start G-code
- **THEN** the resume runs the start G-code again, as the vendor resume does

### Requirement: Every resume waits for filament at the toolhead
The operator's `RESUME_PRINT` on a paused print SHALL apply `RESUME`'s filament check. While the toolhead's filament switch reports no filament it SHALL be refused, saying to load filament first, unless Use QIDI Box is off and the operator turned external-spool runout pausing off with `VO_FILAMENT_SENSOR ENABLE=0`. `RESUME_PRINT` run inside `RESUME` or the vendor's `TRY_RESUME_PRINT` SHALL run as before.

#### Scenario: RESUME_PRINT on a runout pause
- **WHEN** the operator sends `RESUME_PRINT` while a print is paused for a runout and the toolhead has no filament
- **THEN** it's refused with `Load filament before resuming the print. The toolhead's filament sensor sees none.`, the print stays paused, and nothing moves

### Requirement: A print ends only through the cancel
`M23`, `SDCARD_PRINT_FILE`, `SDCARD_POWER_OFF_CONTINUES_PINT_FILE`, and `SDCARD_RESET_FILE` SHALL be refused while a print is running, paused, or extracting, from the operator, a macro, or the vendor's code, malformed or not, as Klipper drops the loaded print before each loads or resets a file. That ended a paused print without the cancel and left its heaters on. Once the print has ended they SHALL run as before.

#### Scenario: Reset during a print
- **WHEN** the operator sends `SDCARD_RESET_FILE` while a print is running or paused
- **THEN** it's refused with `SDCARD_RESET_FILE can't run while a print is running or paused. Cancel the print first.` and the print goes on or stays paused

#### Scenario: Another file while paused
- **WHEN** `M23`, `SDCARD_PRINT_FILE`, or `SDCARD_POWER_OFF_CONTINUES_PINT_FILE` is sent while a print is paused, with a file or without
- **THEN** it's refused, the paused print keeps its file, position, and heaters, and resuming finishes it

#### Scenario: A client starts another print during a print
- **WHEN** a client asks Moonraker to start a print, or to download and start one, while a print is running, paused, or extracting
- **THEN** it's refused with Klipper's `SDCARD_PRINT_FILE` refusal before anything in `~/printer_data/.cache` changes, so a power-loss resume still prints the print's own file

#### Scenario: Done after a print
- **WHEN** Valve Oil UI's or the VO screen's Done, or Fluidd's reset, sends `SDCARD_RESET_FILE` after a print has ended
- **THEN** it clears the print as before

### Requirement: The operator's homing and moves wait for the print
While a print runs or is paused, Valve Oil SHALL refuse the homing, probing, leveling, and Z-moving commands the operator sends through Moonraker, and the operator's own macros from Valve Oil UI, and while it runs also the operator's parks, nozzle tools, `G91`, and a `G92` that sets X, Y, or Z, on every printer (`installer/klipper/extras/print_guard.py` lists them). The print file's own commands, and those a macro or the vendor's flows send inside a command, SHALL run as before.

#### Scenario: Homing during a print
- **WHEN** the operator sends `G28`, `BED_MESH_CALIBRATE`, or `Z_TILT_ADJUST` from the touchscreen, Fluidd, or the console while a print runs or is paused
- **THEN** it's refused with `<command> can't run while a print is running or paused. Cancel the print first.`, and nothing moves

#### Scenario: Motors off during a print
- **WHEN** the operator sends `M84`, `M18`, or `PRINT_END` while a print runs or is paused
- **THEN** it's refused, and the print keeps its position

#### Scenario: Rendering a timelapse during a print
- **WHEN** the operator sends `TIMELAPSE_RENDER` while a print runs or is paused
- **THEN** it's refused, and Valve Oil UI's Render and a print file's own `TIMELAPSE_RENDER` still work

#### Scenario: A change of coordinates during a print
- **WHEN** the operator sends `G91`, or a `G92` that sets X, Y, or Z, while a print runs
- **THEN** it's refused with `<command> can't run while a print is running. Pause the print first.`

#### Scenario: Moving the toolhead aside while paused
- **WHEN** the operator jogs, parks, or cleans the nozzle while a print is paused, then resumes
- **THEN** the moves run, and `RESUME` puts back the print's position and coordinates

#### Scenario: The print's own start G-code
- **WHEN** a print's start G-code homes, levels, and probes
- **THEN** it runs as it does without the guard, for stock and Valve Oil slicer G-code

#### Scenario: Valve Oil's moves after a changed frame
- **WHEN** a `G91` or `G92` reached the printer before a cancel, a resume, or the end of a print
- **THEN** Valve Oil's moves to the chute, its wipes, and its park go where they do without it

#### Scenario: An operator's own macro during a print
- **WHEN** the operator sends a macro they added in Valve Oil UI while a print runs or is paused
- **THEN** it's refused with `<NAME> is a macro you added, and it could move the toolhead the print is using. Run it after the print ends.`, and nothing moves
- **AND** the same macro called from the print file or from another macro runs
