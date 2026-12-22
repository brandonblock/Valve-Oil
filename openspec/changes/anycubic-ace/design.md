# Design

## Context

See proposal.md for why. This was written on 2026-12-22 against PR #857 at `b0185cc4`. Names under `box_motion*` are that PR's and may move before it merges.

### What Open Creator did

- It wrote no ACE driver. It runs [AFC](https://github.com/AFCProject/AFC-Klipper-Add-On) with AFC's own ACE Pro and ACE 2 units, plus config files and thin macros. The ACE is off until the operator uncomments an include.
- The Creator 5 has a toolhead for each slot. Its "direct" mode, a slot for each toolhead, is marked finished. "Multiplexing", several slots into one toolhead, is marked as in testing. QIDI printers are always the second case.
- Its repositories also hold a DEV branch that adds the QIDI Box to AFC. That is the opposite direction, and it is marked as not verified on hardware.

### What the units are

From the public drivers and protocol notes. Facts marked † come from one installation or from disassembly, and nothing here was measured on a QIDI printer.

| | ACE Pro | ACE 2 Pro |
|---|---|---|
| Link | USB serial, 115200 baud, JSON in a framed packet | RS-485 at 230400 baud through a CH343 USB adapter in Anycubic's Kobra 3/S1 cable, protobuf in a framed packet |
| USB name | `usb-ANYCUBIC_ACE_1-if00` | `usb-1a86_USB_Single_Serial_<serial>-if00` (`1a86:55d3`) |
| Silence it tolerates | about 3 s, then it drops off USB and comes back | about 3.5 s, then it loses its address, and resets if it was assisting |
| Moves | one slot at a time | one slot at a time is the safe plan |
| Filament sensing | inlet and buffer sensors, no encoder | inlet and buffer sensors, encoder, feed errors |
| Filament when not feeding | lets go† | held by its rollers† |
| Dryer limit | 55 °C | 65 °C |
| Air readings | temperature | temperature and humidity |

- Both run from mains power, have four slots, and feed at up to 100 mm/s. A loaded ACE 2 Pro reaches about 77–80 mm/s†.
- Both need a passive 4-in-1 splitter, a toolhead filament sensor, and preferably a cutter. QIDI printers have the last two on the printer's own toolhead board, so they stay without a Box.
- Neither unit knows where the splitter or the toolhead is. The Box's hub sensor, buffer switch, and toolhead feed sensor input leave with the Box.

### What #857 gives

- `vo_box_motion` registers the flow commands itself and needs none of QIDI's controller, so its flows can run on a printer with no Box objects.
- The flow engine runs named steps. `BOX_HEAT`, `BOX_CUT`, and `BOX_WIPE` touch only the printer. `BOX_LOAD`, `BOX_UNLOAD`, and `BOX_EJECT` mix the printer's part with the slot's moves.
- The slot's moves are reached through `box.motion` (borrow, home, move, gear, ungear), `box.feed` (usable, fed, arm, stop), `box.motion.hardware.slots`, and each slot's inlet state.

## Goals / Non-Goals

**Goals:**
- One set of flows. An ACE adds moves, not flows, macros, or slicer G-code.
- A QIDI Box behaves exactly as before the change.
- Nothing an ACE does or fails to do can stop Klipper.

**Non-Goals:**
- Supporting AMS-like units in general. The interface has the two units that use it and no plug-in mechanism.
- Tool changes as fast as a Box's. The first version pulls filament all the way back to the ACE.

## Decisions

### D1. The ACE runs under Valve Oil's flow engine, not AFC

AFC brings its own lanes, macros, tool commands, saved state, and screens' data. Running it beside the Box's flows would give two filament systems with different behavior, against the rule that every printer runs the same flows. Its ACE files need the whole framework. Valve Oil already owns the cut, chute, load-cell check, recovery, runout policy, and both screens.

Also rejected:
- **Presenting the ACE as QIDI's Box objects** (`box_stepper`, `box_extras`, or a controller adapter). #857 stops running that code, so there is nothing left to imitate.
- **ace2k firmware**, which makes the ACE 2 Pro a Klipper board. Losing its USB link would shut Klipper down in a print.

### D2. One unit interface, with the Box and the ACE behind it

`box_motion*.py` asks a unit for its slot moves. The unit is picked once at `klippy:ready`. The Box's version is today's code moved, with no change in behavior. The interface holds only what the flows call:

| Call | QIDI Box | ACE |
|---|---|---|
| `slots()`, `inlet(slot)`, `usable(slot)` | Box objects and firmware check | the unit's last status, and whether it is connected |
| `tube_filament()`, `tube_slot()` | hub sensor and hub record | the saved record (D3) |
| `to_toolhead(slot)` | home to the hub, then the toolhead sensor | fast feed, slow approach, confirmed stop (D4) |
| `push(slot, length)` | home on the toolhead sensor | feed watched by the toolhead sensor |
| `follow(slot, direction)`, `unfollow(slot)` | gear to the extruder, ungear | feed assist forward, or the ACE 2 Pro's rollback assist back (D5) |
| `pull_back(slot)` | home until the hub clears, then park | roll back the learned length |
| `eject(slot)` | home until the inlet clears | roll back until the inlet clears |
| `arm(slot)`, `stop(slot)` | the Box's feed | feed assist (D6) |

The shared steps keep the heating, cut, chute moves, retry positions, shakes, load-cell check, wipe, saved state, errors, and retry. The alternative was a second set of `BOX_LOAD`, `BOX_UNLOAD`, and `BOX_EJECT` steps for the ACE. It needs less change to the Box's code, but it copies the recovery and load-cell code, and the two copies would drift.

### D3. A saved record stands in for the hub sensor

- `flow_for()` chooses a flow from the toolhead sensor, the hub sensor, and the loaded slot. For an ACE, "filament at the hub" means a slot is recorded in the shared tube, so the table stays as it is.
- The record is saved before a feed that could enter the tube and cleared after a finished pull back, after a purge that clears the toolhead sensor on a slot that ran out, or once the slot's inlet clears during a pull back. A crash can therefore only leave it saying "in the tube" when it isn't, which costs one needless pull back. The reverse would push two filaments into the splitter.
- A pull back after a crash doesn't know how far the filament went in, so it can pull it out of the slot. The pull stops when the inlet clears, and the operator pushes the filament in again.

### D4. Loads learn each slot's length

- The tube from the ACE to the toolhead is the operator's own, so no printer default can be right. A first load runs at the approach speed until the toolhead sensor trips and saves the length fed. A pull back saves how far it pulled, which is what the slot's next load has to feed. Later loads run fast to 100 mm short of the saved length, then approach.
- Starting values are 80 mm/s fast, 25 mm/s approach, and a 3000 mm limit. They come from the units' published limits and Valve Oil's Max 4 approach speed.
- The switch is on Klipper's side and the motor isn't, so the stop goes over the serial link. The module acts on the switch event rather than polling for it, sends the stop, checks the unit's state, and sends it again up to three times, as AFC does. An ACE 2 Pro ignores a stop sent within about 250 ms of a move's start†, so a stop that early is always sent again.
- Filament that runs on past the switch goes into the extruder's gears, which the next step turns. How far it runs on hasn't been published.
- Loads need no setting. The Box's `VO_BOX_MOTION` settings don't apply to an ACE and aren't shown for one.

### D5. The ACE lets filament move while the extruder pulls

An ACE 2 Pro holds filament whenever it isn't feeding. An extruder pulling against it slips, and on a Kobra X a 100 mm retract moved the filament about 40 mm†. So `follow(slot, back)` starts its rollback assist for the extruder's pulls and stops it before the pull back. An ACE Pro lets go by itself, so there it only stops the feed assist. The caught-filament rule stays the Box's, and the ACE never pulls while the toolhead sensor sees filament.

Where the tip parks depends on where the splitter is, which only the operator knows. One saved setting holds it:

- **Splitter to toolhead** (`vo_ace_splitter_length`, 50 to 2000 mm) is the tube from the splitter's outlet to the toolhead sensor, measured with a tape. An unload pulls back that length plus 100 mm, so the tip parks behind the splitter. Open Creator has the same setting for its shared toolheads (`multiplex_park_distance`).
- Unset, the default, an unload pulls back the slot's whole learned length less 50 mm. The tip returns to where the ACE first left it, which is slow and needs no measuring.
- A setting longer than the slot's learned length also gives the whole pull back, so a wrong large value can't pull the filament out of the slot. A value that is too small leaves the tip in the splitter, where the next slot jams on it. The 100 mm covers a measuring error, not a wrong number, so the docs show what to measure.
- The splitter belongs close to the toolhead. With 300 mm after it, a pull back is 400 mm and takes about 5 s at 80 mm/s, against about 19 s for a whole 1.5 m tube.

The splitter can't be close to the ACE. On insertion each unit feeds a new spool out by itself while it looks for a tag. An ACE Pro pushes out about 500–550 mm†. An ACE 2 Pro ends about 400 mm out, or up to 750 mm, and can run to 1700 mm on a tag it can't decode†. So the docs ask for at least 600 mm of tube between the ACE and the splitter. A second setting for that tube, with a pull back after each insertion as KLIPPACE does, was rejected while a longer tube does the same.

### D6. Feed assist is the feed during a print

- `arm()` and `stop()` start and stop the unit's feed assist at the points where the Box's feed starts and stops. A status check during a print starts it again if the unit ended it, which an ACE Pro does when another slot takes in filament.
- An ACE Pro reports how long its assist has run without a break. More than 4 s counts as a tangle, which is Open Creator's default for its optional check. An ACE 2 Pro reports stuck, tangled, and assist errors, which count as one. The sources disagree on whether an ACE 2 Pro raises them during assist or only during a feed, so its run time is checked too where it reports one.
- A tangle goes through `box_runout_continue` as a Box's does, under the exception to S2.6 that #857 records for the feed.

### D7. One thread owns the serial port

- New modules, in the pattern of `vo_usb_tag_reader`:
  - `ace_protocol.py`: frames, checksums, and both message formats, with no Klipper imports. Adapted from Kobra-S1/ACEPRO's protocol files at `600a1396`, with its notices.
  - `ace_link.py`: a thread that finds, opens, polls, and reopens the port.
  - `ace_unit.py`: the unit of D2, on the reactor.
- The thread sends a status request every second, and five times a second during a move, which keeps both units awake. It hands results to the reactor with `register_async_callback`. Klipper's main loop never opens, reads, writes, or looks for a port, since looking can block for seconds.
- Each unit answers for itself, so any exception in the thread closes the port and starts the search again, with a growing wait up to 30 s and one log line per change. Every entry from the reactor catches its own errors, because an uncaught one shuts Klipper down.
- Frames to an ACE Pro stay under 1024 bytes, since a longer one freezes it. The port's hang-up signal is off, since closing it can reset the unit.
- The sender takes commands from a fixed list. The ACE 2 Pro's commands 65 and 75, which bypass its heater protections, and the firmware commands aren't in the code.
- A service outside Klipper was rejected. It would keep Python work out of Klipper's process, but a load would depend on two processes and a socket to stop on the toolhead switch.

### D8. One setting turns it on

- `vo_ace` (**Anycubic ACE**) is a saved variable, 0 by default, read at Klipper start. It has a row in both screens' printer settings beside the other hardware choices, which is hidden while a QIDI Box is attached.
- Finding the unit without a setting was rejected. The ACE 2 Pro's adapter is a common USB chip, and opening an unknown device's port at every start isn't safe.
- An ACE Pro is known by its USB name. A `1a86:55d3` adapter is taken only once the unit answers the ACE 2 Pro's discovery.
- A QIDI Box in `box.cfg` wins over the setting, so a wrong setting can't take a working Box away.
- QIDI's RS-485 adapter is `usb-1a86_USB_Serial-if00-port0`, a different name, so QIDI's code doesn't open the ACE's port. `box485_monitor.py` counts any USB serial adapter that isn't Klipper's as RS-485 hardware, so it has to skip the ACE's.

### D9. Saved state

- `box_count` stays QIDI's Box count. Valve Oil's own service saves it from the USB Boxes at every Klipper start and would put it back to 0. Macros and screens that use it to count slots read a slot count published by `vo_box_motion` instead, 4 with an ACE in use.
- `enable_box`, `slotN`, `value_tN`, `filament_slotN`, `color_slotN`, `last_load_slot`, and `extrude_state` keep their meaning for slots 0 to 3. `vo_ace_length_slotN` holds a learned length, and the tube record uses `vo_box_hub_slot`.
- Klipper saves which kind of unit it last used. When that changes, `last_load_slot` becomes `slot16` and the tube record is cleared.
- Uninstall with an ACE in use saves `last_load_slot` `slot16` and `enable_box` 0. Without that, QIDI's print start could look for a slot that no Box has.

### D10. The dryer is the unit's, the timer is Valve Oil's

`box_heat` keeps its end time and sends the start and stop to the unit, with the time in the unit's own units so that it also ends by itself if Klipper goes away. An ACE 2 Pro is known to run that timer alone†. For an ACE Pro this isn't known, so the docs say to switch the unit off if the printer goes down while it dries. The first contact after a Klipper start always sends a stop, which keeps the rule that no unit heats after a restart until an operator starts it.

### D11. Tags come through the unit

The ACE reports an Anycubic tag's type, SKU, and colors. They go through the filament match that Box reads of Anycubic tags use. The ACE gives no tag ID that the drivers studied use, so a tag can't link a Spoolman spool. The operator picks the spool, as for a spool with no tag.

### D12. The screens read one status

`vo_box_motion` publishes the unit's kind and name, whether it is connected, its slot count, each slot's inlet, and its climate, in the same shape for a Box and an ACE. `ui/src/state/box-model.ts` and the VO screen's `box_model.rs` read slots and climate from it, rather than from `box_stepper`, `heater_generic heater_boxN`, and `aht20_f`. Text that says "QIDI Box" about the unit in use takes its name from the status, in every language.

### D13. Tests use a stand-in for the unit

A stand-in speaks both protocols at the byte level over a pseudo-terminal, with four slots, a tube length, a toolhead switch, delays, resets, new names after a reset, and each failure in the spec. The `gcode_flow` harness runs the flows on it on every printer, and the safety ordering check gets an ACE among its actors. The Box's existing tests must pass without being changed, which is what shows that D2 moved code and nothing else.

## Risks / Trade-offs

- **[Nothing here has run on a QIDI printer with an ACE]** → The stand-in covers the protocol and the failures others saw. Overshoot at the switch, slipping, and how a cut tip passes the splitter need a real unit, and the starting values in D4 may change.
- **[Reworking the Box's moves right after #857]** → The interface comes first, with the Box behind it and no ACE code, and the Box's tests decide whether it is right.
- **[A cut tip catches in the splitter or in the ACE's buffer]** → Drivers for other printers cut before every unload and still list splitters that work badly. A load that catches fails with its recovery and a retry, as a Box's does.
- **[A false tangle on an ACE Pro]** → Open Creator leaves its run-time check off by default on the ACE Pro and on for the ACE 2 Pro. A wrong pause costs a resume, and a missed tangle costs the print, so the check stays on here. Its 4 s may need to rise for prints that draw filament fast.
- **[A spool with an unreadable tag runs into the splitter]** → An ACE 2 Pro may push it out as far as 1700 mm on insertion†, into a tube another slot is using. Valve Oil can't prevent it on stock firmware. The docs say to insert spools between prints, and a load that finds the tube blocked fails with its recovery and a retry.
- **[Slow tool changes with the setting unset]** → D5's setting shortens them, and the docs give it as a step of the setup.
- **[The feed thread shares Klipper's Python process]** → It waits on the port nearly all the time and handles small messages. No project has published its CPU use, so it isn't known.
- **[ACE Pro resets on its own]** → Its slots read empty for a while afterwards. Valve Oil ignores that for 30 s after a connection, as AFC does, so a real runout in that time is caught by the toolhead sensor.
- **[Wiring the ACE's USB 5 V to the printer]** → The driver projects warn against it. The docs say to leave that wire unconnected, before anything else about connecting.

## Migration Plan

Nothing to migrate. The setting is off, and a printer with a QIDI Box or none runs as before. Turning the setting off, or going back to the previous release, returns the printer to the external spool.

## Decided by the maintainer

- **A lost ACE may pause a print** (2026-12-22). It is an exception to S2.6 for the ACE's connection, beside #857's exception for a spool the Box can't feed.
- **A plain 4-in-1 splitter joins the tubes** (2026-12-22). QIDI's hub works with its cable unplugged, and so does any other. The ACE has its own buffers, so the hub's isn't needed, and no QIDI Box has to be connected.
- **The operator says where the splitter is** (2026-12-22), since nothing on the printer can tell (D5).

## Open Questions

1. **Who tests it?** The maintainer has neither ACE. Nothing in the stand-in can show overshoot at the switch, slipping, how far each unit pushes a new spool in, or QIDI's hub with its spring in line with the ACE's buffer. A release needs someone with a unit and a supported printer.
2. **Can each unit change filament while it dries?** If one can't, its dryer has to pause for a tool change, or drying has to be refused during a print from that unit.

A search on 2026-12-22 found no published ACE on a QIDI printer. It covered GitHub, the main ACE drivers' issues, YouTube, and the web, but not Reddit, which refused the search, nor Discord and Facebook. Other single-toolhead builds use a passive 4-in-1. [ACEPROSV08](https://github.com/szkrisz/ACEPROSV08) adds a filament sensor at its outlet, and [KLIPPACE](https://github.com/Yheffe/KLIPPACE) on a Voron 2.4 uses none there and parks the tip about 50 mm before it.
