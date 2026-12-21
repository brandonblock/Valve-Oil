# Valve Oil's Klipper

[← Back to the documentation](README.md)

Valve Oil runs its own Klipper. It is upstream Klipper v0.14 with QIDI's changes for these printers and Valve Oil's fixes. QIDI's Klipper stays installed and unchanged, and [uninstalling Valve Oil](#uninstalling) goes back to it.

It runs from the restart that ends the install. On a printer where an earlier release ran QIDI's Klipper, the install or update says `QIDI's Klipper is no longer a choice. Valve Oil's Klipper runs from the next Klipper start.`

## What changes

- Klipper's main loop does about half the work while printing, because v0.14 generates motor steps on separate threads.
- Motion is the same as with QIDI's Klipper to within a few microsteps, Z moves are identical, and the QIDI Box, load cell, closed-loop motors, lights and 3MF printing work as they do with QIDI's Klipper.
- Klipper sends the boards motor steps about 2 seconds ahead, as QIDI's Klipper does, instead of upstream's half second, which let the Max 4's X and Y motors slip when Klipper was briefly busy. A pause, a cancel, or a speed or flow change takes effect after up to 2.5 seconds of moves already planned, as with QIDI's Klipper.
- If something holds Klipper for longer than that while the toolhead moves, the boards run out of steps and run the late ones at once, which can shift X or Y. The console then says `the boards ran out of steps while X and Y were moving`, with how late the steps were. On the Max 4 the [X/Y step-loss monitor](tools.md#xy-step-loss-monitor) checks both motors straight away and pauses a print only if one slipped. On the Plus 5, Smart 5 and Q2 nothing is paused, so check the print for a layer shift at that point.
- Upstream fixes and features since QIDI's August 2024 Klipper come with it, among them input shaper calibration that sweeps as it shakes.
- `PROBE` reports `Result: at X,Y estimate contact at z=…` instead of `Result is z=…`, and `PROBE` and `PROBE_ACCURACY` give the height where the nozzle touches the bed, so their values read higher by the probe's `z_offset` (0.05 mm on the Max 4, 0.075 mm on the Plus 5, 0.11 mm on the Smart 5, 0.07 mm on the Q2). Range and standard deviation are the same. Bed meshes, Z offsets and homing don't change.
- `BED_MESH_CALIBRATE` writes its table of probe points to `klippy.log` instead of the console.
- `G2` and `G3` arcs follow the curve to within 0.0125 mm at any radius. `resolution` under `[gcode_arcs]` in `printer.cfg` still sets the longest line an arc is split into, 1 mm as QIDI ships it.
- [`RELOAD_GCODE_MACROS`](tools.md#reloading-macros) puts macros you edited into use without restarting Klipper.
- [Input shaper calibration](tools.md#input-shaper-calibration) names the fans running when it starts, since their vibration can show up in the result.

## Which printers

It runs on the firmware whose QIDI modules were checked against it, which is every firmware Valve Oil installs on:

| Printer | QIDI firmware |
|---|---|
| QIDI Max 4 | `01.01.07.01`, `01.01.07.02` |
| QIDI Plus 5 | `01.01.02.01`, `01.01.02.02` |
| QIDI Smart 5 | `01.01.02.01` |
| QIDI Q2 | `01.01.03.04` |

On an older Max 4 firmware, `01.01.06.03` to `01.01.06.05`, the install [updates the QIDI firmware](install.md#qidi-firmware-updates) first. If that update doesn't start, nothing is installed.

If QIDI's modules in `~/klipper/klippy` aren't the ones Valve Oil's Klipper was checked with, for example because an older firmware left one behind, the installer says `QIDI's Klipper modules on this printer aren't the ones Valve Oil's Klipper was checked with.` and installs nothing. An update leaves the installed release as it is. It writes what differs to `vo_klipper_modules.json` in Fluidd's **Logs** and prints a link to a prefilled [support issue](https://github.com/thelegendtubaguy/valve-oil/issues/new?template=printer-support.yml). Open it and attach that file so a release can support your printer. The file goes away once an install finds modules it was checked with.

## Modules you added to Klipper

Add Klipper modules, such as TMC autotune, LED effects, or an NFC spool reader, to QIDI's Klipper in `~/klipper/klippy/extras`. Valve Oil's Klipper loads them from there too. They keep working after Valve Oil updates and QIDI firmware updates, with nothing to link again.

- **Put the module in `~/klipper/klippy/extras`,** as a `.py` file or a folder with an `__init__.py`, linked or copied there. Most projects' installers already put it there.
- **Never put anything in `~/vo-klipper`.** Every Valve Oil update replaces that folder, so a module added there is gone after the next update, and Klipper stops with an error such as `Section 'led_effect' is not a valid config section`. Move the module to `~/klipper/klippy/extras` and restart Klipper.
- **Put its settings in the config folder,** in `printer.cfg` or in a file of their own with an `[include]` line in `printer.cfg`. A [QIDI firmware update](install.md#qidi-firmware-updates) puts back your files and the sections you added.
- **Install the Python packages it needs in `~/klippy-env`,** which Klipper runs from.
- **Restart Klipper** after adding or changing a module.

Some modules don't work with Valve Oil's Klipper:

- **A compiled module,** a `.so` file, built for QIDI's Klipper may not load. The printer warning says `QIDI's Klipper modules changed since Valve Oil's Klipper was installed.` Remove the file and restart Klipper.
- **A module with the name of one of Valve Oil's Klipper's own modules** isn't loaded. Valve Oil's Klipper uses its own module of that name.
- **A project that changes Klipper's own files,** rather than adding a module, changes only QIDI's Klipper, which doesn't run.
- **A module written for an older Klipper** may not work with v0.14. Its error shows in Valve Oil UI when Klipper starts.

QIDI firmware updates and uninstalling Valve Oil leave the modules you added in `~/klipper/klippy/extras`.

### Writing an installer for a Klipper module

An installer for a module doesn't need anything specific to Valve Oil. It should install the module into `~/klipper/klippy/extras` and restart Klipper, as on any other Klipper printer. It shouldn't write into `~/vo-klipper`.

## If it doesn't match what was installed

Every time Klipper starts, Valve Oil's Klipper runs. When something changed since it was installed, a printer warning says what, followed by `Install Valve Oil again to put it back.` It says so when:

- QIDI's firmware, or QIDI's modules in its Klipper, changed since Valve Oil's Klipper was installed, as after installing QIDI's own package from a USB drive;
- Valve Oil's Klipper is missing, incomplete, or its files changed since they were installed.

`VO_KLIPPER` in the console says which release of Valve Oil's Klipper is running, and what changed.

If Klipper doesn't start, for example after one of these changes, installing or updating Valve Oil still runs. It puts Valve Oil's Klipper back and restarts Klipper. See [Klipper is stopped with an error](troubleshooting.md#the-installer-stopped).

## Uninstalling

Uninstalling Valve Oil goes back to QIDI's Klipper and removes Valve Oil's. See [what the installer changes](under-the-hood.md#valve-oils-klipper) for the files involved.
