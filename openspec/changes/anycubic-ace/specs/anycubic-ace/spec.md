# Spec Delta

## Purpose

Running an Anycubic ACE Pro or ACE 2 Pro in place of a QIDI Box, with the flows, commands, and screens a Box has, wherever the ACE differs from one: its USB connection, its moves, its feed during a print, its dryer, and its tags.

## ADDED Requirements

### Requirement: An ACE takes a QIDI Box's place
With **Anycubic ACE** on and an ACE Pro or ACE 2 Pro attached, Valve Oil SHALL run the ACE's four slots as slots 1A to 1D on every supported printer. Every requirement for a Box slot SHALL hold for an ACE slot, with the same commands, saved slot state, tool mappings, and errors, except where this spec says otherwise. The setting SHALL be off by default.

#### Scenario: A multi-filament print
- **WHEN** a print sliced for a QIDI Box, with Valve Oil's or QIDI's slicer G-code, starts with an ACE in use
- **THEN** it starts, changes filament, and ends with the G-code it has for a Box

#### Scenario: A slot runs out
- **WHEN** the ACE slot printing runs out
- **THEN** the print uses the filament left in the tube, then pauses or continues from another ACE slot as the runout setting and backup order say

#### Scenario: The setting is off
- **WHEN** an ACE is attached with **Anycubic ACE** off
- **THEN** Valve Oil sends it nothing, and the printer works as one with no Box

### Requirement: The ACE is found on USB
Valve Oil SHALL find an ACE by its USB identity, and SHALL open a serial adapter only when **Anycubic ACE** is on and the adapter is the ACE Pro's or of the kind in the ACE 2 Pro's cable. It SHALL use an ACE only once the unit has answered. Klipper SHALL start and print from the external spool whether or not an ACE is there.

#### Scenario: Attached or switched on after Klipper started
- **WHEN** an ACE is attached or switched on while Klipper runs
- **THEN** its slots come into use without a Klipper restart

#### Scenario: An adapter that isn't an ACE
- **WHEN** an adapter of the ACE 2 Pro's kind doesn't answer as an ACE
- **THEN** Valve Oil closes it and doesn't use it, and a printer warning says that no ACE was found

#### Scenario: A QIDI Box is attached too
- **WHEN** Klipper starts with a QIDI Box in its configuration and **Anycubic ACE** on
- **THEN** the Box is used, the ACE is left alone, and a printer warning says so

#### Scenario: More than one ACE
- **WHEN** more than one ACE is attached
- **THEN** Valve Oil keeps using the one it used last, or the first it finds, and a printer warning says that one is used

### Requirement: ACE load to the toolhead
An ACE slot's load SHALL feed fast to just short of the slot's learned length, then at an approach speed until the toolhead sensor detects filament, and SHALL confirm that the ACE has stopped. It SHALL then make the Box load's recovery and load-cell check with the ACE feeding the extruder. A slot with no learned length SHALL load at the approach speed throughout, and each load and pull back SHALL save the length the slot's next load feeds.

#### Scenario: A slot's first load
- **WHEN** a slot with no learned length loads
- **THEN** it feeds at the approach speed until the toolhead sensor detects filament, and its next load feeds fast first

#### Scenario: The filament never arrives
- **WHEN** the toolhead sensor detects nothing within the load's limit and after the recovery
- **THEN** the step fails with the Box load's error, the ACE has stopped, and `FLOW_RETRY` and `FLOW_STOP` apply

#### Scenario: The ACE doesn't confirm a stop
- **WHEN** the ACE still reports a feed after it was told to stop
- **THEN** the stop is sent again, and the step fails if the ACE still feeds

#### Scenario: The ACE refuses or drops a feed
- **WHEN** the ACE reports an error or ends a feed before the toolhead sensor detects filament
- **THEN** the feed is tried again, and the step fails with the ACE's error if it keeps failing

### Requirement: ACE unload from the toolhead
An ACE slot's unload SHALL stop the feed, pull the filament out of the extruder as a Box unload does with the ACE letting it move, and only once the toolhead sensor is clear pull its tip back out of the shared tube. It SHALL save the slot parked once the ACE has finished the pull.

#### Scenario: A tool change
- **WHEN** a print changes from one ACE slot to another
- **THEN** the first slot's filament is out of the shared tube before the second slot feeds

#### Scenario: Filament caught at the toolhead
- **WHEN** the toolhead sensor still detects filament after the extruder's pulls
- **THEN** the ACE doesn't pull, and the step fails as a Box unload does

#### Scenario: The pull back stops short
- **WHEN** the ACE reports an error or stops before the pull is done
- **THEN** the step fails with the ACE's error, no other slot feeds, and the filament is still recorded as in the shared tube

### Requirement: Where ACE filament parks
Valve Oil SHALL let the operator save **Splitter to toolhead**, the length of tube from the 4-in-1 splitter to the toolhead sensor. An unload SHALL pull the filament back that length plus 100 mm, so that its tip parks behind the splitter. With the length unset, or longer than the slot's learned length, the unload SHALL pull the filament back to where the ACE first held it. It SHALL be unset by default and bounded.

#### Scenario: The length is saved
- **WHEN** a slot unloads with **Splitter to toolhead** saved as 300 mm
- **THEN** its filament is pulled back 400 mm, and its next load feeds fast over that shorter way

#### Scenario: The length isn't saved
- **WHEN** a slot unloads with no length saved
- **THEN** its filament goes all the way back to the ACE, and tool changes work with any splitter

#### Scenario: Changed between prints
- **WHEN** the operator changes the length with filament already parked
- **THEN** the next unload of each slot uses the new length, and loads of the parked slots still stop on the toolhead sensor

### Requirement: The slot in the shared tube is recorded
An ACE has no hub sensor, so Valve Oil SHALL save which slot's filament may be in the shared tube before that slot feeds, and SHALL clear it only once the filament is pulled back or found gone. No other slot SHALL feed while one is recorded. The record SHALL be what tells a slot's filament at the toolhead from the external spool's.

#### Scenario: Power lost during a load or unload
- **WHEN** Klipper restarts after stopping partway through an ACE load or unload
- **THEN** the slot is still recorded, and the next load of another slot pulls it back first

#### Scenario: Pulled back out of the slot
- **WHEN** a pull back runs the filament out of its slot
- **THEN** the pull stops, the slot is saved empty, the record is cleared, and the console says to push the filament in again

#### Scenario: The external spool
- **WHEN** the toolhead sensor detects filament with no slot recorded
- **THEN** the filament is the external spool's

### Requirement: ACE insertion and eject
Filament inserted in an ACE slot SHALL be taken in by the ACE itself, and Valve Oil SHALL show the slot as having filament without moving it. An eject SHALL pull a slot's filament back until its inlet clears. An ACE slot SHALL NOT be ejected while a print is printing.

#### Scenario: Filament inserted during a print
- **WHEN** filament is inserted in another slot while a print prints from an ACE slot
- **THEN** the slot printing is fed again as soon as the ACE has taken the filament in, and no runout is counted

#### Scenario: The ACE has just connected or reset
- **WHEN** an ACE reports a slot empty just after connecting or resetting
- **THEN** no runout is counted and the slot isn't saved empty until the ACE keeps reporting it empty

### Requirement: ACE feeding during a print
While a print prints from an ACE slot, the ACE's feed assist SHALL feed that slot. It SHALL start on load, resume, and print start, and SHALL stop before any other move of the ACE and on pause, cancel, print end, unload, and Klipper start. Valve Oil SHALL start it again when it ends by itself during a print.

#### Scenario: The assist stops by itself
- **WHEN** the ACE ends its feed assist while the print is printing
- **THEN** Valve Oil starts it again without pausing the print

#### Scenario: Klipper restarts with the ACE still feeding
- **WHEN** Klipper starts and the ACE answers
- **THEN** any feed, pull, or assist it was running is stopped before anything else is sent

### Requirement: An ACE slot that can't feed
When the ACE reports that it can't feed the slot printing, or an ACE Pro's assist has run without a break for longer than a print can draw filament, Valve Oil SHALL stop the assist and pause the print as a tangled spool of that slot, as for a Box slot. With the slot's inlet clear it SHALL let the toolhead sensor take the runout instead.

#### Scenario: A tangled spool
- **WHEN** a spool tangles during a print and its slot still has filament at the inlet
- **THEN** the print pauses, the slot is marked Tangled, and the runout setting says whether it continues from another slot

### Requirement: A lost ACE connection
When the connection to the ACE is lost, Valve Oil SHALL look for the unit again and use it once it answers, whatever name it comes back under. While a print prints from an ACE slot, Valve Oil SHALL pause it when the ACE isn't back within 5 s for an ACE 2 Pro, which holds filament it isn't feeding, or 30 s for an ACE Pro. A flow step that loses the ACE SHALL fail.

#### Scenario: Back in time
- **WHEN** the ACE answers again within that time during a print
- **THEN** its feed assist starts again on the slot printing, and the print doesn't pause

#### Scenario: Not back in time
- **WHEN** the ACE doesn't answer within that time during a print
- **THEN** the print pauses, and both screens say that the ACE isn't connected

#### Scenario: Resuming
- **WHEN** the operator resumes a print paused for a lost ACE
- **THEN** it resumes once the ACE answers and feeds the slot, and otherwise stays paused and says why

#### Scenario: Lost outside a print
- **WHEN** the ACE is lost with no print running, or during a print from the external spool
- **THEN** nothing pauses, and its slots show as not connected

### Requirement: An ACE never stops Klipper
No answer, error, delay, or missing answer from an ACE SHALL shut Klipper down, raise an internal error, or hold up a print's moves.

#### Scenario: Unplugged mid-command
- **WHEN** the ACE is unplugged or switched off during a feed, a pull, or a status request
- **THEN** Klipper keeps running and its heaters and motion are unaffected

#### Scenario: Damaged answers
- **WHEN** the ACE sends broken, cut-off, or unknown data
- **THEN** the data is dropped and logged a limited number of times, and the ACE counts as lost if no good answer follows

### Requirement: ACE drying
The Box heat controls and `BOX_START_DRYING` and `BOX_STOP_DRYING` SHALL run the ACE's own dryer for the hours asked, up to 55 °C on an ACE Pro and 65 °C on an ACE 2 Pro. Valve Oil SHALL stop it when the time has run and when it first reaches the ACE after Klipper starts. A print's start, end, or cancel SHALL NOT stop it.

#### Scenario: Too hot for the unit
- **WHEN** drying is asked for above the unit's limit
- **THEN** it is refused, and the console gives the limit

#### Scenario: The ACE refuses or faults
- **WHEN** the ACE refuses to start drying or reports a dryer fault
- **THEN** drying shows as off, and the console and both screens give the ACE's reason

#### Scenario: Klipper restarts while the ACE dries
- **WHEN** Klipper starts again and the ACE answers
- **THEN** the dryer is stopped, and it stays off until an operator starts it again

### Requirement: ACE spool tags
When the ACE reads an Anycubic tag on a spool, Valve Oil SHALL set the slot's filament and color from it as a Box tag read does, following the same rules for tag reads on insertion and during a print. It SHALL offer no tag write for an ACE slot.

#### Scenario: A tag the library knows
- **WHEN** a spool with an Anycubic tag is inserted between prints with tag reads on insertion on
- **THEN** the slot gets the tag's filament and color, and both screens show them as read from the tag

#### Scenario: No tag, or one the ACE can't read
- **WHEN** the ACE reports no tag for a slot
- **THEN** the slot keeps the filament the operator set

### Requirement: ACE firmware and heater protections are left alone
Valve Oil SHALL send an ACE only the commands that identify it, read its state and tags, move filament, and run its dryer. It SHALL NOT send commands that update its firmware or drive its heaters past the unit's own protections.

#### Scenario: Any use of the ACE
- **WHEN** Valve Oil runs with an ACE, whatever the operator sends
- **THEN** no command outside that list reaches the unit

### Requirement: An ACE on both screens
Valve Oil UI and the VO screen SHALL show an ACE where they show a QIDI Box, named as the unit it is, with its slots, filaments, dryer, and connection, and with the same states and wording on both. They SHALL leave out what an ACE doesn't have, which is the hub, slot jog, load and unload motion, tag writing, spool turning, Box firmware, and a humidity reading on an ACE Pro. Both SHALL offer **Splitter to toolhead** only with an ACE in use.

#### Scenario: An ACE in use
- **WHEN** an ACE answers with the setting on
- **THEN** both screens show its four slots with the Box's Load, Unload, and Eject where each applies, and a switch to use it for prints

#### Scenario: Turning the setting on or off
- **WHEN** an operator changes **Anycubic ACE** in either screen's printer settings
- **THEN** both screens show the change and offer the Klipper restart it needs, and it can't be changed during a print

### Requirement: Changing units keeps the printer consistent
When the printer goes from a QIDI Box to an ACE, from an ACE to a Box, or to neither, Valve Oil SHALL treat filament at the toolhead as the external spool's and keep each slot's saved filament and tool mappings. Uninstalling with an ACE in use SHALL leave saved variables that QIDI's software reads as a printer with no Box.

#### Scenario: From a Box to an ACE with filament loaded
- **WHEN** Klipper first starts with an ACE in use and filament a Box slot had loaded is at the toolhead
- **THEN** it is shown and unloaded as the external spool's, and no ACE slot moves for it

#### Scenario: Uninstalled
- **WHEN** Valve Oil is uninstalled with an ACE in use
- **THEN** QIDI's software starts and prints from the external spool
