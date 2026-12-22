# qidi-box-heat-and-spools Specification

## Purpose

A QIDI Box's heater, humidity, and RS-485 link, the spool tags it reads and writes, the filaments it knows, and Spoolman
following its spools.

## Requirements

### Requirement: Moonraker Spoolman accounting for QIDI Box changes
Normal install and update SHALL patch QIDI's Moonraker Spoolman component, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: A newly active spool is charged from the current extruder position
- **WHEN** the active spool changes, including after Klipper restarts and before the toolhead reports a move
- **THEN** the new spool is charged for extrusion past the extruder position at the change, not past the furthest position the previous spool reached

#### Scenario: The Spoolman connection is not pinged on older Tornado
- **WHEN** Moonraker runs with Tornado older than 6.5
- **THEN** its Spoolman websocket is opened without keepalive pings

#### Scenario: A spool picked in Fluidd is the loaded slot's spool
- **WHEN** a client sets the active spool through Moonraker's Spoolman endpoint and Klipper reports a loaded slot through `vo_spoolman`
- **THEN** Moonraker passes the spool to `VO_SPOOLMAN_SLOT` for that slot without delaying the response
- **AND** nothing is sent to Klipper when it has no `vo_spoolman` object or no loaded slot

#### Scenario: Klipper asks for a Box spool tag's spool
- **WHEN** `vo_spoolman` asks Moonraker for the spool of a tag UID read in a Box slot
- **THEN** Moonraker answers `_VO_SPOOLMAN_TAG` with the spool Spoolman lists that UID among the tags of, or with none when Spoolman is disconnected, fails, predates tag links, or links the UID to no spool
- **AND** a slot, tag, or UID that isn't in the form Klipper sends reaches neither Spoolman nor Klipper

#### Scenario: The Box reports a scan
- **WHEN** a Box slot accepts a confirmed tag and the connected Spoolman supports scans
- **THEN** Spoolman receives the UID from a stable reader shared by the same pair of slots on that printer
- **AND** a test, a tag write, a failed read and an unconfirmed UID report no scan

#### Scenario: An earlier release's patched file is updated
- **WHEN** Moonraker's Spoolman component holds an earlier release's patch, with or without the tag lookup
- **THEN** install and update add reader reporting and keep the rest of that patch

#### Scenario: Unrecognized Spoolman sources are preserved
- **WHEN** Moonraker's Spoolman component is missing or does not contain the reviewed source
- **THEN** it is left unchanged and recorded without failing other host patches
- **AND** uninstall restores an unchanged patched file and restarts Moonraker

### Requirement: Configure Spoolman from Valve Oil
Valve Oil SHALL let an operator configure an existing Spoolman server in Settings → Add-ons without installing Spoolman. It SHALL accept HTTP and HTTPS base URLs, including a reverse-proxy path prefix, without embedded credentials, query, or fragment.

#### Scenario: An idle printer applies a reachable address
- **WHEN** an operator saves a new, reachable address while the printer is idle
- **THEN** Valve Oil changes only the `[spoolman]` server setting in Moonraker's configuration and requests a Moonraker restart
- **AND** existing spool assignments and unrelated settings are preserved

#### Scenario: A save cannot safely proceed
- **WHEN** the address is invalid or unreachable, the saved address no longer matches the operator's copy, or the printer is printing, paused, or its state cannot be verified
- **THEN** Valve Oil reports the problem without writing the configuration or restarting Moonraker

#### Scenario: HTTPS identity cannot be verified
- **WHEN** the HTTPS server presents an untrusted certificate or one that does not match the hostname
- **THEN** Valve Oil rejects the address without writing the configuration or downgrading to HTTP

#### Scenario: The HTTP API is reachable but the connection is not ready
- **WHEN** the Spoolman HTTP API responds but Moonraker has not connected to its WebSocket
- **THEN** Valve Oil does not show Spoolman as connected until Moonraker reports it connected

#### Scenario: Moonraker does not restart
- **WHEN** Moonraker refuses the restart, or keeps answering with the previous address for the whole bounded wait
- **THEN** Valve Oil reports that the change was not applied and restores the previous file if no other process has changed it in the meantime

#### Scenario: Moonraker restarts slowly
- **WHEN** Moonraker stops answering after the restart request and has not reported the new address by the end of the bounded wait
- **THEN** Valve Oil keeps the new file, since Moonraker may already have read it, and reports that the address is saved but not yet confirmed

#### Scenario: A saved address was written by hand
- **WHEN** Moonraker's `[spoolman]` server is an address Valve Oil would not accept as new input, such as one with credentials
- **THEN** Valve Oil shows it as written and lets the operator replace it

#### Scenario: The save takes longer than the page waits
- **WHEN** the printer checks Spoolman and waits for Moonraker
- **THEN** a name lookup is limited on its own, the check runs before Valve Oil takes the locks that keep prints from starting, and the service answers before Valve Oil UI stops waiting

### Requirement: The Spoolman setup card reads on events
The Spoolman setup card SHALL read its state when it opens, when Moonraker reports a change in its Spoolman connection or reconnects, when a print starts or ends, and when the tab is shown again. After a save it SHALL read every 3 seconds for up to a minute, until the saved address connects.

#### Scenario: Add-ons left open
- **WHEN** an operator leaves Settings → Add-ons open with Spoolman connected and nothing changes
- **THEN** the card reads its state once

### Requirement: Valve Oil UI keeps Spoolman inventory current through the printer
When Moonraker is connected to Spoolman, Valve Oil UI SHALL show current spool details without depending on the browser's separate access to Spoolman. The UI SHALL recover its inventory after either connection restarts.

#### Scenario: Another client changes a spool
- **WHEN** a spool in the inventory or a Box slot changes in Spoolman while Moonraker remains connected, including during a print or pause
- **THEN** Valve Oil UI shows the changed spool without reloading the page, whether or not the browser can reach Spoolman directly

#### Scenario: An inventory read races with a spool change
- **WHEN** a spool notification arrives after a proxy inventory snapshot but before that read completes, including on initial load or when reading an assigned spool
- **THEN** the newer change remains visible and a deleted spool stays absent

#### Scenario: Filament or vendor details change
- **WHEN** a filament or vendor used by a listed spool changes in Spoolman
- **THEN** Valve Oil UI shows the changed details the next time the picker opens or either connection restarts, without reloading the page

#### Scenario: Printer or Spoolman connection restarts
- **WHEN** Moonraker reconnects or its connection to Spoolman recovers
- **THEN** Valve Oil UI reloads the spool inventory and continues to receive changes without reloading the page

#### Scenario: Older Moonraker has no spool change notifications
- **WHEN** Moonraker can read Spoolman but does not publish spool changes to Valve Oil UI
- **THEN** Valve Oil UI still refreshes spool details every 30 seconds while the page is in view and Spoolman can be read, including spools assigned to Box slots that are absent from the regular list

#### Scenario: Spoolman unavailable to Moonraker
- **WHEN** Moonraker reports that it cannot reach Spoolman, or a read through Moonraker fails
- **THEN** Valve Oil UI shows that Spoolman is unavailable and sends no Spoolman requests on a timer
- **AND** it reads Spoolman again once Moonraker reports it back or the printer reconnects, and after a failed read also when the page comes back into view

#### Scenario: Spoolman sends a spool the UI cannot show
- **WHEN** one spool in Spoolman's list lacks the fields Valve Oil UI needs
- **THEN** that spool is left out and the rest of the list shows

#### Scenario: An operator leaves the picker
- **WHEN** only the active spool and Box slots are in view
- **THEN** the card reads those spools when they are assigned and keeps them current from Moonraker's spool changes, without polling or downloading the entire catalog
- **AND** the picker reads the entire catalog once when it opens
- **AND** a hidden page reads nothing and catches up on return

#### Scenario: An old connection replies late
- **WHEN** the printer reconnects with a different inventory, even one reusing spool IDs
- **THEN** late replies from the previous connection cannot change the active spool, inventory or links

#### Scenario: An assigned spool is archived
- **WHEN** an assigned spool moves to the archive
- **THEN** it remains visible on its slot but cannot be picked as a new assignment until restored

### Requirement: Spoolman spools follow the loaded QIDI Box slot
Valve Oil's configuration SHALL keep an operator-assigned Spoolman spool for each QIDI Box slot and the external spool, SHALL keep each spool in at most one slot, and SHALL make the loaded slot's spool Moonraker's active spool whenever the slot recorded as loaded changes. A Box slot QIDI records going from holding filament to empty SHALL lose its spool. The external spool has no inlet sensor and SHALL keep its spool.

#### Scenario: A slot is loaded
- **WHEN** at least one slot or tag has a spool and the slot recorded as loaded changes
- **THEN** that slot's spool becomes the active spool, or no spool is active when that slot has none
- **AND** the external spool's spool applies when no Box slot is loaded or the Box is disabled

#### Scenario: A spool is taken out of a Box slot
- **WHEN** at least one slot or tag has a spool and QIDI records a Box slot that isn't loaded going from holding filament to empty, by an eject or with the spool pulled out, including while Klipper was stopped
- **THEN** the slot loses its spool and the tag last read in it, the console names the spool it lost, and the slot isn't listed as needing a spool
- **AND** the spool stays its tag's, so the same spool put back gives the slot its spool again
- **AND** a spool given to an empty slot stays when it goes in, and a tag with no spool read in the slot then becomes that spool's

#### Scenario: The loaded slot runs out
- **WHEN** QIDI records the loaded Box slot empty, as when it runs out during a print
- **THEN** the slot keeps its spool, through a pause and a Klipper restart, so the filament already fed is charged to it
- **AND** it loses its spool once it is recorded holding filament again or stops being the loaded slot, unless it read a tag or was given a spool after it ran out

#### Scenario: No slot spools are assigned
- **WHEN** no slot and no tag has a spool
- **THEN** the active spool is left alone, and tag reads print nothing to the console
- **AND** clearing the last spool or tag, or `RESET=1`, clears the spool this feature made active, so extrusion stops being charged to a spool no slot has

#### Scenario: Moonraker is unavailable
- **WHEN** Moonraker is not connected or has no Spoolman section
- **THEN** the change is applied once Moonraker accepts it, without console errors

#### Scenario: Assigning spools
- **WHEN** the operator runs `VO_SPOOLMAN_SLOT` with a slot number and spool ID, with only a spool ID, or with `RESET=1`
- **THEN** the named slot, the loaded slot, or every slot is assigned or cleared, the assignment is saved, and the active spool is updated immediately
- **AND** a spool assigned to a slot leaves any other slot, and `RESET=1` also forgets every tag's spool
- **AND** without parameters the command lists the assignments and the loaded slot, and names a missing Moonraker Spoolman connection

### Requirement: Spoolman spools follow spool tags
On USB Boxes running the Valve Oil Box firmware, and for the external spool read on a USB tag reader, a spool assigned to a slot SHALL become the spool of the tag last read in that slot, a tag read in a slot SHALL give the slot that tag's spool, and tags SHALL be told apart by their UIDs without the UIDs being recorded. A tag Spoolman links to a spool SHALL have that spool, whatever Valve Oil had recorded for it, and the UID SHALL go only to the configured Spoolman.

#### Scenario: A tagged spool is inserted
- **WHEN** QIDI's read of a slot accepts a tag that has a spool, or the USB tag reader applies one to the external spool
- **THEN** that spool becomes the slot's spool and leaves any other slot

#### Scenario: A tag linked in Spoolman is inserted
- **WHEN** QIDI's read of a slot accepts a tag that Spoolman 0.27 or later links to a spool, or the USB tag reader applies one to the external spool, with or without any slot spools set
- **THEN** that spool becomes the tag's spool and the slot's, and leaves any other slot, once Spoolman answers
- **AND** an answer that arrives after the slot read again, the tag was read in another slot, or the operator gave the slot a spool changes nothing

#### Scenario: A spool with a new tag replaces a slot's spool
- **WHEN** QIDI's read of a slot accepts a tag, or the USB tag reader applies one to the external spool, that has no spool and Spoolman links to none, while any slot or tag has one and no new spool is registered, other than the first read after a spool given to the empty slot goes in
- **THEN** the slot's spool is cleared so the spool it held is not charged, the console says how to choose one, and Valve Oil UI lists the slot as needing a spool until one is given
- **AND** while Spoolman is asked, for at most 15 seconds, the console message and the listing wait for its answer

#### Scenario: Spoolman can't be asked
- **WHEN** Moonraker is not connected, has no Spoolman section, or Spoolman doesn't answer or predates tag links
- **THEN** the read uses the spools Valve Oil recorded for its tags, as for a tag Spoolman links to nothing

#### Scenario: A read finds no tag
- **WHEN** QIDI's read of a slot ends without accepting a tag, or its two confirming reads came from different tags, or the USB tag reader's tag is taken away
- **THEN** the read changes no slot's spool

#### Scenario: A new spool in an empty inventory
- **WHEN** automatic creation is enabled and Spoolman confirms the tag is unlinked, the Box or the USB tag reader identifies the filament and the starting weight is known
- **THEN** Spoolman gains one tagged spool and any missing vendor and filament, and both interfaces show the assignment for that slot
- **AND** a later read reuses the spool and its remaining weight, even in a different slot

#### Scenario: Choosing how to register new spools
- **WHEN** Spoolman is configured
- **THEN** Valve Oil UI and the VO screen let the operator turn automatic creation on or off and set an optional starting weight in grams for all slots
- **AND** creation starts off, turning it off keeps the starting weight, and both interfaces show the printer's saved choice after a reconnect or restart

#### Scenario: A missing weight
- **WHEN** neither the operator nor the matching filament in Spoolman supplies a starting weight
- **THEN** Valve Oil creates no vendor, filament or spool and leaves the unlinked tag as New spool for manual selection without prompting for grams

#### Scenario: Preserving ownership
- **WHEN** creation is off, a tag belongs to a filament or archived spool, the tag already has a local assignment, or the lookup is inconclusive
- **THEN** no new spool is created and no existing remote link is replaced
- **AND** an operator can still assign an existing spool, and with registration enabled a fresh unlinked tag can be linked to that choice

#### Scenario: A registration is interrupted
- **WHEN** a service disconnects or restarts during registration, including during a print or pause
- **THEN** printing and slot reads continue, no unconfirmed new assignment takes effect and another scan cannot blindly repeat an uncertain spool creation

### Requirement: QIDI Box processor temperature
Valve Oil's configuration SHALL provide a temperature sensor named `BoxN_MCU` for the processor of each USB QIDI Box Klipper is configured with, numbered as that Box's MCU, and none when no Box is configured. These sensors SHALL set no temperature limits.

#### Scenario: One sensor per configured Box
- **WHEN** Klipper starts with zero to four USB Boxes configured
- **THEN** Fluidd's temperature card and graph show one `BoxN_MCU` sensor for each of them and no others

#### Scenario: A Box processor temperature never stops a print
- **WHEN** a Box processor temperature reads unusually high or low
- **THEN** the reading is reported and no shutdown or print error results from it

### Requirement: Optional QIDI Box link monitor evidence
The optional QIDI Box link monitor SHALL stay inert until its saved variable enables it. While enabled, it SHALL record each Box's reset reason labeled with the Box that reported it, link counters and print, heater, and Box processor temperature context for up to four Boxes, and, at the first link-failure line in `klippy.log`, each Box's recent sent and received messages with their times together with the kernel USB lines.

#### Scenario: Reset reasons name the reporting Box
- **WHEN** the monitor is enabled on a printer with two or more Boxes and Klipper connects
- **THEN** each Box's reset reason is recorded under that Box's name

#### Scenario: A link failure records what preceded it
- **WHEN** the monitor is enabled and `klippy.log` reports `Got EOF when reading from device`, `Timeout with MCU`, or `shutdown:`
- **THEN** the monitor log gains, once per Klipper connection, each Box's recent message history with host times, a clock reference for aligning them with kernel times, and the recent kernel USB lines

#### Scenario: Disabled monitor records nothing
- **WHEN** the monitor's saved variable is absent or false
- **THEN** no monitor log is written and printing is unaffected

### Requirement: QIDI RS-485 device evidence
Valve Oil's configuration SHALL detect QIDI RS-485 Boxes, buffers, and racks without changing how QIDI's code talks to them. Once detected, it SHALL record RS-485 frames in both directions, QIDI's RS-485 log lines, and status changes outside `klippy.log`, keep a shareable report current, and ask once per Klipper start for an issue. Chip ids and USB serial numbers SHALL be salted hashes. `VO_RS_BOX_REPORT` SHALL write the report on demand.

#### Scenario: Printer without RS-485 hardware
- **WHEN** no RS-485 adapter, device, or non-Klipper USB serial adapter is present
- **THEN** no RS-485 log, report, or salt file is written unless `VO_RS_BOX_REPORT` runs
- **AND** QIDI's code retries its missing adapter every 30 s instead of every 2 s, and detection runs every minute instead of every 10 s, until RS-485 hardware is seen

#### Scenario: RS-485 hardware is attached
- **WHEN** QIDI's RS-485 code opens its adapter, an RS-485 device registers or sends traffic, or a non-Klipper USB serial adapter appears
- **THEN** every frame in both directions is recorded with its time, address, command, and payload, identical repeats are counted rather than repeated, and the console asks once for an issue with the report and log

#### Scenario: Only saved RS-485 Box ids or leases
- **WHEN** saved variables hold RS-485 Box ids or address leases and nothing else points to RS-485 hardware
- **THEN** nothing is recorded and the console asks for nothing, and a report written by `VO_RS_BOX_REPORT` lists them with the ids as salted hashes

### Requirement: RS-485 report keeps Klipper's main loop free
Keeping the RS-485 report current, and writing it for `VO_RS_BOX_REPORT`, SHALL hold Klipper's main loop only to read the printer's state. Hashing QIDI's modules, reading the kernel log, and writing the report SHALL happen outside it, and the hashes and kernel log SHALL be read again only when the modules or the USB serial devices change.

#### Scenario: Report rewritten while recording
- **WHEN** RS-485 hardware is being recorded and the report is due
- **THEN** Klipper's main loop reads the printer's state and moves on, and the report file is written without holding it

#### Scenario: Report asked for
- **WHEN** `VO_RS_BOX_REPORT` runs, while printing or not
- **THEN** it reads the kernel log again and writes the report outside Klipper's main loop, and answers once the report is written
- **AND** the report at shutdown reads the kernel log again and is written before Klipper goes on

### Requirement: QIDI RS-485 code stays off Klipper MCU ports
Valve Oil's configuration SHALL keep QIDI's RS-485 code from opening a serial port that belongs to a Klipper MCU, and SHALL say in the console how to fix `[box485] serial_port`.

#### Scenario: `[box485]` points at a Klipper MCU
- **WHEN** `[box485] serial_port` resolves to the port of a configured `[mcu]` or names a Klipper USB device
- **THEN** QIDI's RS-485 code never opens it, Klipper keeps that MCU's connection, and the console names the MCU and the stock `serial_port` value

### Requirement: Missing RS-485 adapter is logged hourly
QIDI's `Can not find 485 device` SHALL reach `klippy.log` at most once an hour, with the number of lines held back since the last one.

#### Scenario: No RS-485 adapter is attached
- **WHEN** QIDI's RS-485 code looks for its adapter every 2 seconds and doesn't find it
- **THEN** `klippy.log` gains one `Can not find 485 device` line an hour, the later ones with a repeat count

### Requirement: QIDI Box heater refresh
Valve Oil's configuration SHALL give each USB QIDI Box heater QIDI's 5 s heater limit on the Box MCU, with QIDI's Klipper or Valve Oil's, and SHALL make it resend an unchanged output at most about one second after the last one it sent, so that a Klipper main-loop stall of up to about three seconds does not let that limit expire. Other heaters, their limits, and heater verification SHALL be unchanged.

#### Scenario: Steady Box heater through a host stall
- **WHEN** a Box heater holds a steady output, including full power, and Klipper's main loop stalls for up to about three seconds
- **THEN** the Box heater output is refreshed before its MCU limit expires and the Box stays connected

#### Scenario: Box heater limit on Valve Oil's Klipper
- **WHEN** Valve Oil's Klipper configures the Box MCUs
- **THEN** each Box heater's limit is 5 s, and the bed, chamber, and extruder heaters keep Valve Oil's Klipper's limit

#### Scenario: Other heaters keep Klipper's timing
- **WHEN** the extruder, bed, or chamber heater holds a steady output
- **THEN** it is resent on Klipper's normal schedule

### Requirement: QIDI Box heating plate limit
While either NTC sensor on a USB QIDI Box's heating plate reads above 110 °C, Valve Oil's configuration SHALL hold that Box heater's output to at most the share left between the hotter reading and 120 °C, out of the 10 °C from 110 °C, with QIDI's Klipper or Valve Oil's, and SHALL publish a printer warning naming the Box until 60 s after the last output it held back. Up to 110 °C the output SHALL be unchanged, and the heater's target and checks SHALL be unchanged.

#### Scenario: Normal heat
- **WHEN** a Box heats to 45 °C and its plate stays below 110 °C
- **THEN** the heater's output is what it would be without the limit, and no warning shows

#### Scenario: Hot plate
- **WHEN** a Box heats to 65 °C and its hotter plate sensor reads 115 °C
- **THEN** the heater runs at no more than half power, a printer warning names the Box, and the plate stays below 120 °C

#### Scenario: Plate cools
- **WHEN** the plate falls back to 110 °C or below
- **THEN** the heater runs at full output again and the warning clears a minute later

#### Scenario: Heat that stops gaining
- **WHEN** a held-back heater stops gaining temperature until QIDI's heater check gives up
- **THEN** the Box heat ends with `QDE_005_001` and the printer and any print carry on

### Requirement: Off QIDI Box heaters read their sensor every 10 s
While a USB QIDI Box heater's target is 0 and its output is 0, Valve Oil's configuration SHALL read that Box's AHT20 every 10 s instead of at QIDI's rate, with QIDI's Klipper or Valve Oil's. A heater whose target drops to 0 SHALL keep QIDI's rate until its output is 0. A target above 0, from any command, SHALL read the sensor at once and return to QIDI's rate. Between the slower reads the Box heater's temperature SHALL be its last reading, not 0.

#### Scenario: Box heater off
- **WHEN** a Box heater has no target and no output, between prints or during one
- **THEN** the Box's temperature and humidity update every 10 s, and its fans run on the last temperature between updates

#### Scenario: Box heat starts
- **WHEN** a Box heater target is set above 0, by drying, Valve Oil UI, the VO screen, QIDI's app, or the console
- **THEN** the sensor is read at once and then at QIDI's rate while the heater has a target or an output, and heating starts as it does on stock

#### Scenario: Box heat ends
- **WHEN** a heating Box heater's target is set to 0
- **THEN** the sensor keeps QIDI's rate until the heater's output has been set to 0, then reads every 10 s

### Requirement: QIDI Box heater switching speed
Valve Oil's configuration SHALL let the saved variable `vo_box_heater_pwm_cycle_time` set the PWM cycle time of every USB QIDI Box heater, from 0.01 s to 0.1 s and no longer than the heater sensor's report time, taking effect when Klipper next configures the Box MCUs. Without the variable, or with any other value, Box heaters SHALL keep QIDI's 0.1 s. Other heaters SHALL be unchanged.

#### Scenario: Faster Box heater switching
- **WHEN** `vo_box_heater_pwm_cycle_time` is `0.02` and Klipper restarts
- **THEN** each USB Box heater is configured with a 0.02 s cycle and the bed, chamber, and extruder heaters keep theirs

#### Scenario: Unusable setting
- **WHEN** `vo_box_heater_pwm_cycle_time` is missing, not a number, or outside 0.01 s to 0.1 s
- **THEN** Box heaters keep a 0.1 s cycle and `klippy.log` says why for a value that was set

### Requirement: Timed QIDI Box heat
On USB QIDI Boxes, Valve Oil configuration SHALL run QIDI's drying start commands (`BOX_START_DRYING`, and `ENABLE_BOX_DRY` where the firmware has it) as timed heat, which sets the Box heater target and turns it off once the time has run. QIDI's drying timer and its slot turns SHALL NOT run. The printer's status SHALL report when each timed heat ends. Prints and timed heat SHALL NOT refuse each other's start.

#### Scenario: Print started during a timed heat
- **WHEN** a print starts while Box 1 heats with 3 hours left
- **THEN** the print starts, and Box 1 keeps its target and its end time

#### Scenario: Timed heat started during a print
- **WHEN** `BOX_START_DRYING BOX=2 TEMP=50 TIME=8` runs while a print runs or is paused
- **THEN** Box 2's heater target is 50 °C and its heat ends 8 hours later, and the print carries on

#### Scenario: Drying stopped
- **WHEN** `BOX_STOP_DRYING`, or `DISABLE_BOX_DRY` where the firmware has it, runs for a Box on a timer
- **THEN** that Box's heater target is set to 0 and its timer ends

#### Scenario: The time runs out
- **WHEN** a timed heat's time runs out, with or without a print running
- **THEN** that Box's heater target is set to 0 and nothing else changes

#### Scenario: The heater set by another command
- **WHEN** a Box heater target on a timer is set to 0 by any command other than print end, cancel, or Klipper's idle timeout
- **THEN** its timer ends
- **AND** a target set to another nonzero value keeps the timer running at the new target

#### Scenario: A print ends, is cancelled, or the printer goes idle
- **WHEN** a print ends or is cancelled, or Klipper's idle timeout runs, while Box 1 heats on a timer and Box 2 heats without one
- **THEN** Box 2's heater target is 0 afterwards, and Box 1 keeps its target and its end time

#### Scenario: Started again
- **WHEN** a drying start command runs for a Box that already heats on a timer
- **THEN** its target and end time are replaced by the new ones

#### Scenario: Klipper restart or power loss
- **WHEN** Klipper starts again after a restart or a power loss during a timed heat
- **THEN** no Box heats or turns a spool until an operator starts it again, including when QIDI's saved drying record says a Box was drying

### Requirement: Turning empty QIDI Box slots' spools while the Box heats
While a USB QIDI Box heater has a nonzero target, Valve Oil configuration SHALL turn each empty slot of that Box back 25 mm at 20 mm/s every 300 s, one slot at a time, starting 300 s after the target is set. A slot is empty only when its saved vendor state is `0`, it is neither `slot_sync` nor `last_load_slot`, and its inlet sensor reads no filament. Turns SHALL NOT hold back or reorder toolhead motion.

#### Scenario: Box heat on during a print
- **WHEN** a print runs from a Box slot with that Box's heater target set, and other slots of the Box hold spools with no filament fed
- **THEN** each of those slots turns its spool every 300 s, scheduled on the slot motor's own motion queue after every step Klipper has already generated, and the print does not pause or slow
- **AND** slots with filament at the inlet, parked at the hub, or loaded do not move

#### Scenario: Turning switched off or not due
- **WHEN** the Box heater target is 0, the print is paused, or a vendor Box task or tool change is running
- **THEN** no slot of that Box starts a turn

#### Scenario: The motor after a turn
- **WHEN** a turn has run
- **THEN** the slot motor is handed back to the vendor Box code, disabled again if it was disabled
- **AND** a motor the vendor Box code took during the turn stays enabled and gets its vendor kinematics back once the vendor's moves have run

### Requirement: QIDI Box humidity warning
When a print's vendor Box print start (`BOX_PRINT_START EXTRUDER=`) or tool change (`T_MANAGER T=`) takes a QIDI Box slot whose filament type takes up moisture, while that Box's `aht20_f heater_box<N>` humidity is at or above `vo_box_humidity_threshold`, Valve Oil configuration SHALL warn in the console and as a printer warning, unless `vo_box_humidity_warning` is `0`. The vendor command SHALL run unchanged, and the check SHALL NOT wait, pause, stop, heat, or start drying.

#### Scenario: Moisture-sensitive filament in a humid Box
- **WHEN** a print's tool change takes slot 1C, whose filament type is PETG, while Box 1 reads 52 % humidity with the default warning level
- **THEN** the console and the printer warnings name Box 1, 1C, the filament, and 52 %
- **AND** the tool change and the print run as they would without the check

#### Scenario: No warning
- **WHEN** the slot's filament type is PLA, ABS, or ASA, the Box reads below the warning level, the tool prints from the external spool, the tool change comes outside a print, or `vo_box_humidity_warning` is `0`
- **THEN** nothing is said and no printer warning is raised

### Requirement: QIDI Box humidity warning slots and filament types
The humidity warning SHALL map a tool to its slot by `value_t<tool>`. A tool without a mapping SHALL map to `slot<tool>` where the vendor `multi_color_controller` is loaded, and to the external spool otherwise, which SHALL NOT be checked. A filament type takes up moisture when its family, the part of the vendor filament type before its first dash or space, is PA, PA6, PA11, PA12, PAHT, PPA, UltraPA, PET, PETG, TPU, TPE, TPEE, PEBA, PVA, BVOH, PC, or PPS.

#### Scenario: Unmapped tool without the multi-color controller
- **WHEN** a print's tool change takes a tool with no `value_t<tool>` on firmware without the vendor `multi_color_controller`
- **THEN** the tool is taken as the external spool and nothing is checked

#### Scenario: Filament kinds share their family
- **WHEN** the slot's filament type is PETG-CF, PA12-CF, or TPU-AERO 64D in a humid Box
- **THEN** it warns as PETG, PA12, or TPU would

### Requirement: QIDI Box humidity warning level, lifetime, and report
The warning level SHALL be the saved variable `vo_box_humidity_threshold` from 10 to 90 % RH, and 40 otherwise. A humidity warning SHALL last until the next print start, until that Box's humidity falls below the warning level, or until the check is turned off. `VO_BOX_HUMIDITY` SHALL report each Box's humidity, temperature, time at or above the warning level, and drying state, and both settings.

#### Scenario: Box dries after the print
- **WHEN** a print raised a humidity warning for Box 1 and Box 1 then reads below the warning level
- **THEN** the warning is gone

### Requirement: Box temperatures in status updates
Valve Oil's status update pass SHALL report each Box's `box_extras` `aht20_temp` as its last reported value until the reading moves 0.1 °C from it. Macros SHALL read the current value.

#### Scenario: Box temperature wobble
- **WHEN** a Box's temperature changes by less than 0.1 °C from the value last reported and nothing else in the Box status changes
- **THEN** no `box_extras` update is sent; once it moves 0.1 °C, or another Box field changes, the update carries the Box list with the temperatures last reported or newly moved

### Requirement: Box heater sensors stop polling after a shutdown
Once Klipper has shut down, a failed read of a Box heater's AHT20 SHALL stop that sensor's polling instead of raising, so Klipper stays in its shutdown state with the original reason. While Klipper is not shut down, sensor read errors SHALL propagate unchanged.

#### Scenario: Box stays connected through a shutdown
- **WHEN** Klipper shuts down while a Box running the shutdown-fix firmware stays connected and refuses sensor reads
- **THEN** Klipper remains in its shutdown state showing the original reason and does not restart itself

### Requirement: QIDI Box reads vendor spool tags
On a USB Box running the Valve Oil Box firmware, Valve Oil configuration SHALL answer QIDI's RFID reads by reading the tag according to its type, decoding Anycubic, Elegoo, Bambu Lab, Creality, TigerTag, OpenTag3D, OpenSpool, and Snapmaker tags to a filament database ID and colors, and handing QIDI's parser the result in QIDI's v1 layout. QIDI's confirmation, slot saving, and clients SHALL stay unchanged, and a Box on any other firmware SHALL keep QIDI's read.

#### Scenario: QIDI spool is recognized
- **WHEN** QIDI reads a Box slot holding a QIDI-tagged spool
- **THEN** the slot's filament and color are set exactly as QIDI's own read sets them

#### Scenario: Anycubic or Elegoo spool is recognized
- **WHEN** QIDI reads a Box slot holding an Anycubic or Elegoo spool whose tag passes the reader
- **THEN** the slot's filament is the database entry with that brand and material name, falling back to the brand's base material, then Generic's entry by name, then a Generic or QIDI entry of that material type, and its color is the tag's

#### Scenario: TigerTag or OpenTag3D spool is recognized
- **WHEN** QIDI reads a Box slot holding a spool with a TigerTag or OpenTag3D tag that passes the reader
- **THEN** the slot's filament is found from the tag's brand and material as for Anycubic and Elegoo spools, and its colors are the tag's up to four

#### Scenario: OpenSpool spool is recognized
- **WHEN** QIDI reads a Box slot holding a spool with an OpenSpool tag, with or without the Snapmaker U1 extension's subtype and extra colors
- **THEN** the slot's filament is found from the tag's brand, or Generic without one, and its type and subtype as for Anycubic and Elegoo spools, also trying the brand's filament named by the subtype alone, and its colors are the tag's up to four
- **AND** the tag's temperatures, weight, and diameter are left to the filament entry

#### Scenario: Other tags read no further
- **WHEN** QIDI reads an NFC Type 2 tag whose NDEF message isn't a JSON record running past its first 128 bytes of user memory
- **THEN** no more of the tag is read than those 128 bytes

#### Scenario: Bambu Lab spool is recognized
- **WHEN** QIDI reads a Box slot holding a Bambu Lab spool whose tag passes the reader
- **THEN** the tag is read with the MIFARE keys derived from its UID, or the default key on a copy written to a blank tag, and never written
- **AND** the slot's filament is the database entry named for the tag's Bambu filament ID, falling back to the tag's material name as for other brands, and its colors are the tag's one or two colors

#### Scenario: Creality spool is recognized
- **WHEN** QIDI reads a Box slot holding a Creality spool whose tag passes the reader
- **THEN** the tag is opened with the MIFARE key Creality derives from its UID, as key A or key B, or the default key on a copy, and its encrypted record is decrypted and never written
- **AND** the record's material code picks the Creality or Generic filament it names

#### Scenario: Snapmaker spool is recognized
- **WHEN** QIDI reads a Box slot holding a Snapmaker spool whose tag passes the reader
- **THEN** the tag is opened with the MIFARE keys Snapmaker derives from its UID and never written
- **AND** the slot's filament is found from the tag's vendor and its filament's type and subtype as for other brands, and its colors are the tag's up to four

#### Scenario: Bambu copy opens with QIDI's key
- **WHEN** QIDI's default-key login opens a tag whose block 4 holds text rather than a QIDI block
- **THEN** the tag is read as a Bambu Lab tag, and its text is never handed to QIDI's parser

#### Scenario: Unusable tag is not misread
- **WHEN** the tag opens with none of the known MIFARE keys, or its layout is not recognized
- **THEN** QIDI's parser receives empty data, never an earlier tag's, and the slot keeps its saved filament

#### Scenario: Tag leaves the reader mid-read
- **WHEN** a tag stops answering partway through its read
- **THEN** QIDI's parser receives no tag, so QIDI keeps polling

#### Scenario: Stock Box firmware
- **WHEN** a Box runs QIDI's firmware or the earlier shutdown-fix build
- **THEN** RFID reads behave exactly as stock

### Requirement: Startup tag read waits for the vendor Box controller
Valve Oil's configuration SHALL keep `INIT_RFID_READ` from raising an internal error when it runs before the vendor Box controller's ready callback, by running the vendor command once the controller has its saved variables and Box adapter. If the controller has neither within 60 seconds, or Klipper shuts down first, the startup read SHALL be left out and logged.

#### Scenario: Startup read runs before the controller is ready
- **WHEN** the vendor startup macro runs `INIT_RFID_READ` before the vendor Box controller's ready callback has run
- **THEN** Klipper does not shut down
- **AND** the vendor `INIT_RFID_READ` runs once after the controller is ready

#### Scenario: Controller is ready
- **WHEN** `INIT_RFID_READ` runs after the vendor Box controller's ready callback
- **THEN** the vendor command runs at once, unchanged

### Requirement: Startup tag read during an install
While an install runs on the current boot, Valve Oil's configuration SHALL leave out `INIT_RFID_READ` with a console line saying so, and the read SHALL run again from the next Klipper start after the install ends or the printer reboots. With a Box configured, the console SHALL say when the startup read starts and how long it took, and an install waiting for Klipper to be ready and idle SHALL say when it is waiting for that read.

#### Scenario: Klipper restarts during an install
- **WHEN** an install restarts Klipper and the vendor startup macro runs `INIT_RFID_READ`
- **THEN** the vendor read does not run, and the console says it is skipped until the next Klipper start

#### Scenario: Install interrupted by a reboot
- **WHEN** an install ends without finishing and the printer reboots
- **THEN** the startup read runs at the next Klipper start

### Requirement: Blank spool tag question
On a USB Box with the Valve Oil Box firmware, a slot read that QIDI accepts no tag from, of a slot with filament at its inlet, during which exactly one blank tag was away from the reader for the read's first or last three polls, SHALL list the slot in `vo_box_rfid` `blank_tags`. `VO_BOX_RFID_BLANK_TAG SLOT= FILAMENT= COLORS=` SHALL set the slot's filament and colors at once and write that tag when it next comes past in a read of the slot. `IGNORE=1` SHALL never ask about that tag again.

#### Scenario: Blank tag comes past
- **WHEN** a blank tag comes past the reader while a slot with filament is read and QIDI accepts no tag
- **THEN** Valve Oil UI and the VO screen ask which filament the slot's spool is

#### Scenario: The other slot's blank tag
- **WHEN** a blank tag stays at the reader for most of the read
- **THEN** nothing is asked for the slot being read

#### Scenario: Answered tag that doesn't move
- **WHEN** an answered tag wasn't away from the reader for three polls in a row in a read of its slot
- **THEN** it isn't written in that read

#### Scenario: Answer
- **WHEN** the operator picks a filament and colors for the slot
- **THEN** the slot is set to them at once, a read of the slot starts unless a print runs, filament is loaded from the Box or at its hub, or the Box is busy, and the tag is written and read back as it comes past, so QIDI's read takes the written filament

#### Scenario: Answer during a print
- **WHEN** a running print uses the slot or may switch to it
- **THEN** Valve Oil UI and the VO screen don't ask, and the command refuses the answer

#### Scenario: Write stopped partway
- **WHEN** a read of the slot finds the answered tag holding a block other than the answer's
- **THEN** the tag is written again as it comes past, and QIDI's read doesn't take the partial block

#### Scenario: Tag refuses the write
- **WHEN** the answered tag can't be written, such as one with its lock bits set
- **THEN** the question ends, that tag isn't asked about again, the console says so, and the slot keeps the answer

#### Scenario: Write not read back
- **WHEN** the read that writes the tag ends before the written tag comes past again
- **THEN** Valve Oil reads the slot once more

#### Scenario: Question ends
- **WHEN** the operator chooses not to be asked for that spool, the slot's filament leaves its inlet, or a read of the slot finds a tag QIDI accepts
- **THEN** the slot is no longer listed
### Requirement: Slots read from a tag
On a USB Box with the Valve Oil Box firmware, a slot read that QIDI accepts a tag from SHALL list the slot in `vo_box_rfid` `slot_tags` with the tag's format, kept across restarts, until a read of the slot accepts no tag or the slot's inlet sensor shows its filament gone. Valve Oil UI and the VO screen SHALL each show a chip on the slot's tile and beside its filament, and name the format in the slot's details.

#### Scenario: Tagged spool read
- **WHEN** QIDI's read of a slot accepts the filament on its spool's tag
- **THEN** both screens show the chip on that slot

#### Scenario: Chip ends
- **WHEN** a read of the slot accepts no tag, or the slot's filament leaves its inlet
- **THEN** the chip goes

#### Scenario: Spool read on an empty slot's rollers
- **WHEN** a read accepts the tag of a spool whose filament isn't fed into the slot, and Klipper restarts
- **THEN** the chip stays until filament fed into the slot leaves it

### Requirement: Start-up tag read leaves out untagged slots
On a USB Box with the Valve Oil Box firmware, QIDI's start-up tag read SHALL leave out each slot whose last two reads found no tag while filament was at its inlet and whose inlet sensor hasn't changed since, with a console line naming the slots. A read of the slot that QIDI takes a tag from, or a change of its inlet sensor while Klipper runs, SHALL return it to the start-up read, and the slot's own read SHALL stay unchanged.

#### Scenario: Slot read no tag
- **WHEN** Klipper starts and a slot whose last two reads found no tag still has its filament at the inlet
- **THEN** QIDI's start-up read neither feeds nor reads that slot
- **AND** the console names the slot and says to read its tag from the slot after a spool change with the printer off

#### Scenario: Spool changed while Klipper runs
- **WHEN** the slot's inlet sensor changes while Klipper runs
- **THEN** the next start-up read reads the slot

#### Scenario: One tagless read
- **WHEN** a slot's last read found no tag and the one before it named a tag, or there was none
- **THEN** the next start-up read reads the slot

#### Scenario: Box on QIDI's firmware
- **WHEN** a slot's Box no longer runs the Valve Oil Box firmware
- **THEN** the start-up read reads the slot, as QIDI's does

#### Scenario: Tagged slot
- **WHEN** a slot's last read named a tag
- **THEN** the start-up read reads it at every start, as QIDI's does

#### Scenario: Read from the slot
- **WHEN** the operator reads a left-out slot's tag
- **THEN** the read feeds and reads the slot as before, and a tag it names returns the slot to the start-up read

### Requirement: Spool tag reports
Valve Oil's configuration SHALL save a report in Klipper's log folder for each distinct tag a Box with the Valve Oil Box firmware reads but cannot use, and `VO_BOX_RFID_REPORT SLOT=`, also answering to its earlier name `TLTG_BOX_RFID_REPORT`, SHALL read a slot's tag without slot motion into a report. Reports MUST NOT contain tag UID bytes.

#### Scenario: Unknown tag during a QIDI read
- **WHEN** QIDI reads a tag whose layout is unknown, that opens with no known key, or whose type is unsupported
- **THEN** one report with the tag's type and readable data is saved for that tag contents

#### Scenario: Report on request
- **WHEN** an operator runs `VO_BOX_RFID_REPORT` and turns the spool past the slot's reader
- **THEN** the full readable tag memory and its decoding are saved without the spool's serial number, and the console names the file

### Requirement: Box tag scan
On a USB Box with the Valve Oil Box firmware, `VO_BOX_RFID_SCAN SLOT=` SHALL turn the spool on a slot QIDI counts empty, with no filament at its inlet, backward up to 700 mm, polling the slot's reader every 10 mm, stop when a tag comes past, and run QIDI's own slot read on it. A tag at the reader before the turn SHALL count only after 200 mm without it. The scan MUST NOT turn a slot with filament, or start a read while QIDI reads on the reader.

#### Scenario: Tag comes past
- **WHEN** the operator scans an empty slot whose spool's tag faces the reader
- **THEN** the spool stops with its tag at the reader, QIDI's read sets the slot's filament, and the console names it

#### Scenario: No tag in a full turn
- **WHEN** no tag comes past in 700 mm
- **THEN** the scan stops and the console says to turn the spool over or put a tag on the side facing the reader

#### Scenario: The other slot's tag at the reader
- **WHEN** the tag of the spool in the reader's other slot stays at the reader through the turn
- **THEN** the scan doesn't stop for it and sets nothing from it

#### Scenario: QIDI reads the other slot during the turn
- **WHEN** QIDI starts a read on the slot's reader while the spool turns, such as for filament put in the other slot
- **THEN** the spool stops, QIDI's read carries on, and the console says to scan again when it finishes

#### Scenario: Blank tag
- **WHEN** a tag comes past but QIDI's read accepts no filament from it
- **THEN** the console says so and points to `VO_BOX_RFID_WRITE` for the slot

#### Scenario: Slot with filament
- **WHEN** the operator scans a slot with filament at its inlet or loaded
- **THEN** nothing turns and the console says only a spool with no filament fed is turned

### Requirement: A USB tag reader sets the external spool
Valve Oil's Klipper SHALL read spool tags on a USB CCID contactless reader plugged into the printer, decode them as a Box slot's read decodes them, and give the external spool a recognized tag's filament and colors, as choosing them in either UI does. A tag SHALL be applied once each time it comes to the reader. A reader that fails or is missing MUST NOT stop Klipper starting or a print.

#### Scenario: A recognized tag is held to the reader
- **WHEN** no print is running or paused and a tag the Box would recognize comes to the reader
- **THEN** the external spool's filament and colors become the tag's, as for a Box slot reading that tag
- **AND** the console names the filament
- **AND** the tag staying on the reader applies nothing more until it is taken away and held to it again

#### Scenario: A tag that can't be used
- **WHEN** the tag's layout is unknown, it opens with no known key, its type is unsupported, or no filament entry matches it
- **THEN** the external spool keeps its filament, the console says the tag wasn't recognized, and a spool tag report is saved as for a Box read

#### Scenario: The tag leaves the reader mid-read
- **WHEN** the tag stops answering partway through its read
- **THEN** nothing changes and the console says to hold the tag on the reader until it is read

#### Scenario: A tag during a print
- **WHEN** a tag comes to the reader while a print is running or paused
- **THEN** nothing changes and the console says tags are read only between prints

#### Scenario: The reader is plugged in, unplugged, or fails
- **WHEN** a reader is plugged in or unplugged while Klipper runs, including during a print, Klipper restarts, or the reader stops answering
- **THEN** a reader plugged in is found and read from within a few seconds, without a Klipper restart, a service restart, or a command
- **AND** an unplugged reader is let go within a few seconds and is found again when plugged back in, as often as that happens
- **AND** with no reader, or one that keeps failing, Klipper starts and prints as without this feature

#### Scenario: Readers the Klipper user can open
- **WHEN** Valve Oil is installed or updated
- **THEN** the Klipper user can open a supported USB reader plugged in afterwards without a reboot or a change to its groups, and one plugged in during the install once it is plugged in again
- **AND** uninstall removes that access with the rest of Valve Oil

### Requirement: Both UIs show the USB tag reader
Valve Oil UI and the VO screen SHALL show on the external spool's card, while a USB tag reader is connected, the Valve Tag mark, that the reader is ready, and the result of its last read since Klipper started. Neither SHALL show the reader while none is connected.

#### Scenario: A reader is connected
- **WHEN** a USB tag reader is connected and either UI shows the external spool's card
- **THEN** the card shows the Valve Tag mark and the reader, with the filament it last read, or that its last tag wasn't recognized or was read during a print

#### Scenario: No reader is connected
- **WHEN** no USB tag reader is connected, or Klipper isn't ready
- **THEN** neither UI shows the reader or the mark

#### Scenario: A reader is plugged in or unplugged
- **WHEN** a reader is plugged in or unplugged while either UI is open
- **THEN** the reader appears on or leaves the external spool's card within a few seconds, without reloading the page or leaving the screen

### Requirement: Writing a slot's filament to a spool tag
On a USB Box running the Valve Oil Box firmware, Valve Oil configuration SHALL, on operator request, write a filament from the printer's filament database, by default the slot's own, and up to four colors to the tag of the spool in that slot, in QIDI's layout or as an OpenSpool record, then read the tag back and report whether the write took. It MUST NOT write a tag that is locked, a Bambu Lab tag, or a tag holding another brand's data.

#### Scenario: Blank tag is written
- **WHEN** an operator asks to write a slot's filament and a spool with a blank MIFARE Classic 1K or NTAG213/215/216 tag comes past the slot's reader
- **THEN** the tag holds the filament and colors, the read-back confirms it, and QIDI's next read of that spool sets the slot from it

#### Scenario: Tag in QIDI's layout is written
- **WHEN** an operator asks to write a slot's filament to a tag holding QIDI's original material, color, and maker codes padded with zeros or `0xFF`, as QIDI's spools and other tag apps write them, opened with the default key or QIDI's `D3F7D3F7D3F7`
- **THEN** the tag holds the filament and colors, the read-back confirms it, and QIDI's next read of that spool sets the slot from it
- **AND** a tag whose QIDI block sits beside other data is not written

#### Scenario: OpenSpool tag is written
- **WHEN** an operator asks to write a slot's filament as OpenSpool and a blank NTAG215 or NTAG216, or one holding QIDI's layout or OpenSpool data, comes past the slot's reader
- **THEN** the tag holds an OpenSpool record of the filament's brand, type, the rest of its name as the subtype, its colors, and its nozzle range, the read-back confirms it, and the console names the filament the Box sets from it
- **AND** each filament Valve Oil ships reads back as itself

#### Scenario: OpenSpool tag is written in QIDI's layout
- **WHEN** an operator asks to write a slot's filament in QIDI's layout to a tag holding OpenSpool data
- **THEN** the tag holds the filament and colors in QIDI's layout, the read-back confirms it, and QIDI's next read of that spool sets the slot from it

#### Scenario: Tag without room for OpenSpool
- **WHEN** an operator asks to write as OpenSpool and the tag is a MIFARE Classic tag, an NTAG213, or another tag without room for the record
- **THEN** nothing is written, and the console says the tag can't hold OpenSpool and to use an NTAG215 or NTAG216

#### Scenario: Tag leaves mid-write
- **WHEN** a tag leaves the reader partway through an OpenSpool write
- **THEN** the tag reads as blank, and a later write may write it

#### Scenario: Empty slot's spool is turned
- **WHEN** the slot is empty and its spool sits on the rollers with no filament fed
- **THEN** the slot's motor turns the spool backward until the tag is written or about one turn has passed

#### Scenario: Slot with filament fed
- **WHEN** filament is fed from the slot
- **THEN** no slot motor moves, and the operator turns the spool by hand while the write waits for the tag

#### Scenario: Tag names an entry this printer holds under another ID
- **WHEN** a written tag carries its entry's name and this printer's filament database has an entry of that name with another ID
- **THEN** reading the spool sets the slot to this printer's entry for that name

#### Scenario: Tag can't be written
- **WHEN** the tag is locked, is a Bambu Lab tag, holds another brand's data, or leaves the field before the read-back confirms the write
- **THEN** no further data is written and the console says why

#### Scenario: Box without the Valve Oil Box firmware
- **WHEN** an operator asks to write a tag in a Box on any other firmware
- **THEN** nothing is written and the console says the Box firmware is needed

### Requirement: Choosing a slot's Spoolman spool from either UI
While Moonraker has its Spoolman component, Valve Oil UI and the VO screen SHALL each let an operator give a QIDI Box slot with filament, or the external spool, one of Spoolman's unarchived spools or none, with the command Valve Oil UI sends for it. The VO screen SHALL show each slot's spool and what's left on it, and offer the choice from Home's Loaded card and the Box tab. Both UIs SHALL give the slot a spool with one tap or click, and show the same states and actions in the same words.

#### Scenario: A spool chosen on the touchscreen
- **WHEN** an operator chooses a spool for a Box slot on the VO screen
- **THEN** the slot has that spool, the spool leaves any other slot, and Valve Oil UI shows the same spool for that slot
- **AND** when the slot is loaded, that spool becomes the active spool

#### Scenario: A chosen spool sets the slot's filament
- **WHEN** an operator gives a slot a spool in either UI, or Valve Oil UI's Change spool gives it to the loaded slot, while the slot's filament could be edited
- **THEN** the slot takes the spool's color and the filament library's filament of the spool's material, whatever the case: the one the spool's vendor and name make, else the slot's own when it is that material from that vendor or the spool has no vendor, else the vendor's first of that material, else Generic's, else QIDI's, else the first of that material
- **AND** a spool whose material the library lacks, or a slot whose filament can't be edited while a print runs or is paused, keeps the slot's filament and color

#### Scenario: Changing the loaded slot's spool during a print
- **WHEN** a print is running or paused and an operator chooses a spool for the loaded slot in either UI
- **THEN** the UI first asks to continue when the spool's material isn't one the file was sliced for, or the spool may not have enough left for the rest of the print, in Valve Oil UI's words, and changes nothing unless the operator continues

#### Scenario: No spool chosen
- **WHEN** an operator chooses no spool for a slot in either UI
- **THEN** the UI asks first whether to print without filament tracking, and the slot has no spool once the operator continues
- **AND** the action is Unassign spool when the slot has a spool and Without tracking when a new tag waits for one, and a slot with neither shows no such action

#### Scenario: A new tag needs a spool
- **WHEN** a slot's tag has no spool yet
- **THEN** Valve Oil UI and the VO screen both show the slot as needing a spool and offer the choice
- **AND** choosing Without tracking stops the slot needing a spool until it reads another tag, through reads of the same tag and restarts, and a spool given to the slot later still becomes the tag's spool

#### Scenario: Spoolman can't be reached
- **WHEN** Spoolman doesn't answer, or Moonraker's connection is lost, while either UI's spool choice is open
- **THEN** it says Spoolman isn't available and gives Moonraker's reason, no slot's spool changes, and the list is read again when the choice opens once more
- **AND** the operator can retry a failed request while Moonraker is connected and offers Spoolman

#### Scenario: No available spools
- **WHEN** Spoolman returns no unarchived spools to either UI
- **THEN** the operator can refresh it without leaving the slot, and a slot awaiting a spool still offers the choice to continue without tracking

#### Scenario: No matches
- **WHEN** a search or material filter hides every available spool in either UI
- **THEN** the operator can clear both filters without changing the slot's assignment

#### Scenario: RFID settings apply to all slots
- **WHEN** an operator opens RFID settings from a slot on the VO screen
- **THEN** the screen identifies the settings as shared by all slots and returning keeps the slot and filters

### Requirement: Setting the filament left on a Spoolman spool
Valve Oil UI's Spool selection and the VO screen's spool page SHALL each let an operator set how much filament is left on the spool the slot or the active spool has, in whole grams between none and the spool's initial weight, and Spoolman SHALL record it. A spool whose initial weight Spoolman doesn't know SHALL offer no way to set it.

#### Scenario: Filament left set after weighing
- **WHEN** an operator sets the filament left on a slot's spool in either UI
- **THEN** Spoolman records that weight, and both UIs show it for the spool

#### Scenario: Spoolman refuses the weight
- **WHEN** Spoolman doesn't answer or refuses the new weight
- **THEN** the UI shows Spoolman's error and the spool keeps the weight it had

#### Scenario: Spool with no initial weight
- **WHEN** Spoolman knows neither the spool's nor its filament's weight
- **THEN** neither UI offers to set the filament left on it

### Requirement: Manual Box tag reads with filament loaded
Valve Oil UI and the VO screen SHALL offer a manual tag read only for a Box slot with filament at its inlet and SHALL explain when the Box controller needs filament unloaded first.

#### Scenario: No filament at the inlet
- **WHEN** the operator selects a slot with no filament at its inlet
- **THEN** neither interface offers a read

#### Scenario: Another slot is loaded
- **WHEN** 1A is loaded and the operator selects 1B with filament at its inlet or edits its filament between prints
- **THEN** both views say to unload 1A before reading the tag and send neither a read nor an unload command

#### Scenario: The external spool is loaded
- **WHEN** the external spool is loaded between prints and a Box slot has filament at its inlet
- **THEN** both interfaces offer a controller read with the hub clear and withhold it if the hub detects filament

#### Scenario: The path clears
- **WHEN** the operator unloads the filament and the Box is idle with filament at the selected inlet
- **THEN** the explanation clears and the operator can request a read without an automatic retry

### Requirement: Valve Oil filament library
Valve Oil SHALL keep its filament library in its own database on the printer, outside QIDI's folders, and every filament list Valve Oil shows or reads SHALL come from it. An entry SHALL hold an ID in QIDI's `QF` shape, brand, name, material type, nozzle temperatures, Box heat limit, Box drying temperature and time, and bed drying temperature and time. Every printer SHALL get the same shipped entries for its target firmware.

#### Scenario: A QIDI firmware update
- **WHEN** a QIDI firmware update replaces QIDI's filament files
- **THEN** the library, with the operator's entries and edits, is unchanged

#### Scenario: Same list on every printer
- **WHEN** an operator opens the filament list on a Max 4, Plus 5, Smart 5, or Q2, with or without a Box
- **THEN** each shows the same shipped entries that the printer's nozzle can reach

#### Scenario: IDs are never reused
- **WHEN** a release adds, renames, or retires a shipped entry
- **THEN** no ID that any earlier release shipped is given to a different filament

### Requirement: Shipped bed drying temperatures
A shipped library entry's bed drying temperature SHALL be Valve Oil's for its material type, not QIDI's.

#### Scenario: Bed drying PLA
- **WHEN** QIDI's filament file gives QIDI PLA Basic a 70 °C bed drying temperature
- **THEN** the shipped library gives it 50 °C, below the temperature a PLA spool softens at, and gives PETG 65 °C, ABS and ASA 80 °C, and nylons, PC, PET, and PPS 90 °C

### Requirement: Operator filaments are kept across updates
Each library entry SHALL be Valve Oil's, Valve Oil's edited by the operator, or the operator's own. An install or update SHALL replace only Valve Oil's unedited entries with the release's, SHALL keep every edit and every operator entry, and SHALL keep a retired shipped entry that a saved slot, the external spool, or an edit still uses. An edited entry SHALL show where it differs from Valve Oil's and SHALL reset to Valve Oil's on request.

#### Scenario: Release changes an unedited entry
- **WHEN** a release changes Generic PETG's nozzle temperatures and the operator never edited it
- **THEN** the printer's Generic PETG has the release's temperatures after the update

#### Scenario: Release changes an edited entry
- **WHEN** a release changes Generic PETG's nozzle temperatures and the operator had edited its drying time
- **THEN** the operator's entry is kept, and the filament list shows it differs from Valve Oil's and that Valve Oil's has changed

#### Scenario: Reset
- **WHEN** the operator resets an edited entry
- **THEN** it takes Valve Oil's current values and no longer shows a difference

#### Scenario: An operator entry's ID taken by a release
- **WHEN** a release ships an entry whose ID an operator entry on that printer already holds
- **THEN** the operator's entry keeps the ID, the shipped entry isn't added on that printer, and the filament list says which shipped entry was left out and why

### Requirement: QIDI's Box code reads the library
On QIDI Box firmware Valve Oil supports, Valve Oil configuration SHALL give QIDI's Box code in Klipper the library's entries for every filament lookup, so slot status, temperature comparisons, and loads use the library's values. It SHALL NOT write QIDI's filament files. If the library can't be read, QIDI's code SHALL keep its own list and the console SHALL say so.

#### Scenario: An operator filament in a Box slot
- **WHEN** a slot holds an operator entry that QIDI's files don't have, and the Box loads it
- **THEN** the load heats to that entry's nozzle temperatures, and the slot status names it

#### Scenario: Library unreadable
- **WHEN** Klipper starts and the library database is missing or damaged
- **THEN** Box operations run on QIDI's own list, the console says the library couldn't be read, and the filament list offers to restore the library from the install's backup

### Requirement: Migration into the library
The first install of the library SHALL import, before Klipper restarts and before any QIDI firmware update the install starts, every entry of QIDI's filament files that differs from QIDI's stock files for that firmware, every entry Valve Oil had moved out for the nozzle limit, and every filament a saved slot or the external spool uses, keeping each one's ID. It SHALL then put QIDI's files back to QIDI's stock contents, keeping the files as found in the install's backup.

#### Scenario: Operator-added filament
- **WHEN** QIDI's 0.4 mm file has an entry that is neither QIDI's stock nor Valve Oil's catalog
- **THEN** it becomes an operator entry with the same ID and values, and slots holding that ID show the same filament

#### Scenario: Edited stock or catalog filament
- **WHEN** QIDI's file has QIDI PLA Basic or a catalog filament with values that differ from the shipped ones
- **THEN** it becomes Valve Oil's entry edited by the operator, with the operator's values

#### Scenario: Name or ID clash
- **WHEN** an operator entry's ID or name clashes with a shipped entry it doesn't match
- **THEN** the operator's entry keeps the ID, and Valve Oil UI lists the clash with what it did

#### Scenario: Unreadable QIDI file
- **WHEN** QIDI's filament file isn't valid JSON
- **THEN** the install carries on with the shipped library, leaves QIDI's file as it is, and Valve Oil UI says the file couldn't be imported and where its copy is

#### Scenario: Install interrupted
- **WHEN** the printer loses power during the migration
- **THEN** Box operations use QIDI's files as they are until the next install, which finishes the migration without importing any entry twice

#### Scenario: Already migrated
- **WHEN** a later install or update runs
- **THEN** QIDI's files aren't read or written

### Requirement: Uninstall leaves saved filaments resolvable
Uninstall SHALL add to QIDI's 0.4 mm filament file each library entry that a saved Box slot or the external spool uses and QIDI's file lacks, so stock QIDI code can resolve every saved filament. It SHALL leave the library database in place for a later install.

#### Scenario: Slot holding an operator filament
- **WHEN** Valve Oil is uninstalled while slot 2 holds an operator entry
- **THEN** QIDI's file has that entry with its ID and values, and loading slot 2 on stock firmware heats to its temperatures

#### Scenario: Installed again
- **WHEN** Valve Oil is installed again after an uninstall
- **THEN** the library comes back as it was, and the entries uninstall added to QIDI's file are taken out again

### Requirement: Library filaments beyond the nozzle are hidden
Valve Oil SHALL leave out of every filament picker and tag decode each library entry whose nozzle maximum is above the printer's `[extruder]` `max_temp`, and the filament list SHALL show such entries as out of the nozzle's reach. A saved slot holding one SHALL still resolve to it.

#### Scenario: Smart 5
- **WHEN** an operator picks a filament on a Smart 5, whose `max_temp` is 315 °C, and the library holds PPS-CF at 300–350 °C
- **THEN** PPS-CF isn't offered, and the filament list shows it as beyond the nozzle

#### Scenario: Limit raised
- **WHEN** Klipper starts with a `max_temp` that reaches an entry
- **THEN** pickers offer it again
