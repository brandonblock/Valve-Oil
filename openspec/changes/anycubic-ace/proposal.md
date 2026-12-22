# Proposal

This change starts once [PR #857](https://github.com/thelegendtubaguy/valve-oil/pull/857) (issue #856) is in `dev`. It builds on that PR's flow engine and can't be built on QIDI's flows.

## Why

Multi-filament printing on these printers needs a QIDI Box. The maintainer wants the Anycubic ACE Pro and ACE 2 Pro to work in its place, after seeing [Open Creator](https://github.com/FlashForge-C5-Modding-Group/OpenCreator) do it on the FlashForge Creator 5. No issue asks for it yet.

Open Creator shows that both units can be driven from Klipper with their stock firmware, over USB, with no Klipper board in them. What it finished isn't what a QIDI printer needs, though. The Creator 5 has a toolhead for each slot, and Open Creator still marks several slots feeding one toolhead as in testing. Every QIDI printer has one toolhead. Single-toolhead use has been shown on a few other printers, mostly by one person each, with prints of up to 164 filament changes.

Until #857, a second kind of unit would have had to imitate QIDI's compiled Box code. With #857, Valve Oil runs every flow itself, and only the moves at the Box's end depend on the Box.

## What Changes

- An operator can connect one ACE Pro or ACE 2 Pro by USB in place of a QIDI Box and turn it on with one setting, **Anycubic ACE**, off by default. It is the same on every supported printer.
- The ACE's four slots are slots 1A to 1D. Load, unload, eject, tool change, print start, pause, resume, runout, Same as, and the slicer G-code work as they do with a QIDI Box and use the same commands.
- Valve Oil's flows keep the parts that belong to the printer, which are the heat, cut, chute, load-cell check, load recovery, and wipe. The moves at the unit's end go through one interface that the QIDI Box and the ACE each implement.
- With no hub sensor, Valve Oil records which slot's filament is out in the shared tube and learns each slot's length to the toolhead sensor from its loads.
- A plain 4-in-1 splitter joins the four tubes. QIDI's hub works with its cable unplugged, and so does any other. The operator can save the length of tube from the splitter to the toolhead, so that unloads park the filament just behind the splitter. Without it, filament goes all the way back to the ACE.
- During a print the ACE's own feed assist feeds the loaded slot. A slot it can't feed pauses the print as a tangled spool.
- A print pauses when the ACE is gone too long, and Klipper never stops because of one.
- The ACE's dryer runs from the Box heat controls, within the unit's own limit.
- A spool with an Anycubic tag sets its slot's filament.
- Valve Oil UI and the VO screen show the ACE where they show a Box, by its own name, and leave out what an ACE doesn't have.

Left out, each until someone needs it:

- **More than one unit, or an ACE beside a QIDI Box.** They need more slots, a larger splitter, and rules for which unit holds the tube.
- **Flashing ACE firmware.** Stock firmware is enough. The open ACE 2 firmware (ace2k) makes the unit a Klipper board, and losing its USB link would then shut Klipper down in a print.
- **QIDI's hub sensor and buffer.** Only a QIDI Box can read them. The ACE has its own buffers, and the record of the slot in the tube takes the sensor's place.
- **Turning spools while drying, slot jogs, and ejecting a spare slot during a print.** The ACE makes one move at a time, and that move has to stay free for the slot printing.
- **Writing tags, and tags other than Anycubic's.** The ACE reads its own tags and gives no raw access that the drivers studied use.
- **Speed settings for the ACE.** Its speeds are fixed, and the length each load feeds is learned. A setting can follow once someone needs one.
- **AFC, which Open Creator runs.** The design says why.

## Capabilities

### New Capabilities

- `anycubic-ace`: running an ACE Pro or ACE 2 Pro in place of a QIDI Box, from finding it on USB to its flows, feed, dryer, tags, lost connection, and screens.

### Modified Capabilities

- `qidi-box-heat-and-spools`: an ACE's USB adapter isn't taken for QIDI RS-485 hardware.

## Impact

- **Klipper modules** (`installer/klipper/extras/`): new modules for the ACE's protocols, connection, and moves. `box_motion*.py` calls the unit's moves through one interface. `macro_status.py`, `box_runout_continue.py`, `box_loaded_slot.py`, `box_flow_recovery.py`, `box_heat.py`, `spoolman.py`, `printer_warnings.py`, and `box485_monitor.py` read slots, inlets, and the shared tube from it.
- **Macros** (`installer/klipper/macros/filament.cfg`): the slot count comes from Valve Oil's status rather than QIDI's saved `box_count`.
- **Installer**: the new modules in `installer/package.yaml`, the new settings, and what uninstall leaves in saved variables.
- **Valve Oil UI and the VO screen**: the slot count, slot presence, climate, and unit name, in every language.
- **Safety contract**: an exception to S2.6 for pausing a print when the ACE is lost, which the maintainer agreed to.
- **Tests**: an ACE stand-in for both protocols, the `gcode_flow` flows, and the safety ordering check run with an ACE.
- **Docs**: a page for the ACE, `docs/settings.md`, `docs/under-the-hood.md`, `README.md`, `CHANGELOG.md`, and `THIRD_PARTY_NOTICES.md`.
- **Code from elsewhere**: the protocol code is adapted from [Kobra-S1/ACEPRO](https://github.com/Kobra-S1/ACEPRO), which is GPLv3.
