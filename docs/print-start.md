# Print start and end

[← Back to the README](../README.md)

Prints sliced with this project's [start G-code](install.md#slicer-start-g-code) use Valve Oil's start. Files sliced with QIDI's stock G-code still print the stock way.

## What's faster

- **Homing:** print preparation doesn't home anything twice. On the Max 4, X and Y home faster and back off less, and QIDI's closed-loop homing checks stay in place.
- **Leveling and bed mesh:** the moves between probe points run at your printer's top speed and full acceleration instead of QIDI's slower limits.
- **Filament handling:** less fixed waiting around the cutter, chute wipes, and saving settings. The [QIDI Box](qidi-box.md#load-and-unload-speed) loads and unloads faster.
- **Filament stays loaded** between prints, so the next print with the same slot skips the unload and reload. See [below](#end-of-print-filament).
- **Filament changes** to a slot that's already loaded skip heating to the filament-change temperature and cooling back down, saving about 25 seconds per change.

The start also cleans the nozzle at the rear chute and scrapes it on the rear of the bed before leveling, homes Z again after leveling on the Max 4 and Plus 5, and draws the front prime line just ahead of your print when there's room. The prime line's retract is put back right before the print first extrudes, so the first line starts where it should.

### No input shaper calibration

If an axis has no input shaper, for example because no calibration is saved, Klipper uses QIDI's stock calibration for your printer. Nothing is written to `printer.cfg`, so your own calibration replaces it as soon as it runs.

Until a calibration is saved for both axes, leveling and bed mesh moves run at QIDI's acceleration of 10000 mm/s². Fluidd shows a red banner, and the console warns at startup and after every home:

`WARNING: No input shaper calibration is saved. Valve Oil is utilizing Qidi's default shaper and limiting acceleration during homing and meshing to 10000 mm/s².`

A calibration you've just run counts before `SAVE_CONFIG`. If `printer.cfg` has no `[input_shaper]` section, the warning says `Input shaping is off.` instead.

QIDI's calibration is close on most printers but not tuned to yours, so run [input shaper calibration](tools.md#input-shaper-calibration). Run it on its own, since the touchscreen's calibration page runs bed leveling first when both are checked. Accelerations your slicer sets during a print aren't limited.

## Following the start

While the start runs, the print card on Valve Oil UI's Home lists its stages in the order this start runs them, with the current one marked, whether the print came from Valve Oil UI, a slicer, Fluidd, or the touchscreen. Done stages are ticked. The heating stages show their targets, and **Loading filament** shows the Box slot. The list depends on the start. A Box print loads its slot first. With filament kept loaded, the bed heats before the nozzle is cleaned. [Staggered heating](#staggered-heating) heats the bed and chamber before homing. The Max 4 and Plus 5 level the bed and home Z again before the mesh.

The last stage, **Heating and prime line**, covers heating the nozzle to the first layer's temperature and drawing the prime line. Files you've already sliced show the stages too.

## Reuse a saved bed mesh

By default, each print start measures a fresh adaptive mesh over the area being printed. To load a saved Klipper bed-mesh profile instead, save its exact name:

```gcode
SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='"default"'
```

To go back to a fresh mesh each print:

```gcode
SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='""'
```

This works with files you've already sliced. The console says which one the start is using. The profile must exist, or Klipper stops the print start. To use another mesh for one print, see [Mesh and polar cooler for one print](#mesh-and-polar-cooler-for-one-print).

## Mesh and polar cooler for one print

Valve Oil UI's print dialog chooses the **Bed mesh** for the print it starts, a fresh adaptive mesh of the print's area or any saved mesh. It opens on the [saved mesh setting](#reuse-a-saved-bed-mesh). On a printer with a [polar cooler](#polar-cooler), it also has a **Polar cooler** switch.

The choice applies to that one print and changes no setting. Later prints, and prints started from a slicer, the touchscreen, or Fluidd, use the printer's settings. A choice made for a file that doesn't start within 30 seconds is dropped.

## Polar cooler

The Max 4 and Plus 5 take QIDI's polar cooler, but the printer can't tell whether one is plugged in. Once one is, turn on **Polar cooler attached** in Valve Oil UI's Settings → Printer, or:

```gcode
SAVE_VARIABLE VARIABLE=vo_polar_cooler_attached VALUE=1
```

The print dialog then offers the polar cooler for each print. It opens on for an OrcaSlicer file, since Valve Oil's OrcaSlicer start G-code turns the cooler on, and otherwise on the touchscreen's polar cooler setting. Turned off, the cooler stays off for that whole print, even where the file turns it on.

## Bed mesh fade

The bed mesh follows the bed in full up to 1 mm and fades out by 10 mm. Above 10 mm the toolhead moves flat, which saves work on every move. QIDI's configuration applied the mesh at every height. This is Klipper's own `fade_start` and `fade_end`.

Set the height with `vo_bed_mesh_fade_end`, or **Bed mesh fade height** in Valve Oil UI's [Settings → Printer](valve-oil-ui.md#printer-settings). It takes effect when Klipper next restarts. `0` applies the mesh at every height again:

```gcode
SAVE_VARIABLE VARIABLE=vo_bed_mesh_fade_end VALUE=0
```

Heights between `0` and `5` count as `5`. Klipper refuses a mesh with a point further from Z0 than the fade distance, so a print start's mesh would fail. A `fade_start`, `fade_end`, or `fade_target` in `printer.cfg`'s `[bed_mesh]` takes precedence, and the setting isn't used.

## Minimum chamber temperature

Needs OrcaSlicer 2.4.2 or later with this project's start G-code.

Set the filament profile's chamber **Target** and **Minimal** temperatures. With Target `60°C` and Minimal `50°C`, leveling and printing begin once the chamber reaches `50°C`, while heating continues toward `60°C`. The first tool's filament sets the minimum, and a minimum above the target is capped at the target.

A Minimal of `0`, QIDI Studio, and older start G-code all keep the usual wait for 3 °C below the target.

## Exhaust fan at print start and end

With no chamber target, print start turns the exhaust fan on at full speed after the purge or nozzle cleaning. With this project's OrcaSlicer start G-code, it turns off again before the print begins. During the print it runs only when a filament in the print has **Activate air filtration** and **During print** on, at the highest of those filaments' **During print** speeds. After the print, it runs at the **On completion** speed only when the last filament has **Activate air filtration** and **On completion** both on. QIDI Studio sets the exhaust fan for the print itself, and its end G-code doesn't run the exhaust after the print.

## Exhaust fan while heating the chamber

Turning on the exhaust fan (`M106 P3`) no longer turns off the chamber heater, as QIDI's did without saying so. The heater keeps its target, and the console warns:

`WARNING: Exhaust fan turned on at 40% while the chamber heater is set to 60°C. The heater stays on. If your filament profile turned it on, turn off the profile's exhaust fan (air filtration) to heat the chamber fully.`

The exhaust pulls heat out of the chamber. If the chamber falls too far behind, Klipper would stop the print with `Heater chamber not heating at expected rate`. Before that can happen, Valve Oil turns the exhaust fan off and the console warns:

`WARNING: Exhaust fan turned off. The chamber is at 54°C against its 60°C target and isn't keeping up; if it stays more than 5°C below for long, Klipper stops the print with 'Heater chamber not heating at expected rate'. The print file can't turn it back on during this print; the console, Fluidd, Valve Oil UI, or the touchscreen can.`

For the rest of that print, the print file's requests to turn the exhaust on are skipped while the chamber heater is on. The end-of-print exhaust still runs. You can still turn it on yourself, and it's turned off again if the chamber falls behind. The next print starts fresh. For filaments that need a heated chamber, turn off the exhaust fan in the filament profile.

## Staggered heating

Off by default. Heats the bed, then the chamber, then the nozzle, with a pause between stages:

```gcode
SAVE_VARIABLE VARIABLE=vo_staggered_start_heating VALUE=1
SAVE_VARIABLE VARIABLE=vo_staggered_start_heating_dwell_seconds VALUE=10
```

The pause is in seconds. `0` keeps the order without pausing. With a [minimum chamber temperature](#minimum-chamber-temperature), the nozzle starts heating once the chamber reaches the minimum. Turn it off with:

```gcode
SAVE_VARIABLE VARIABLE=vo_staggered_start_heating VALUE=0
```

Needs files sliced with the current start G-code from this repo or the OrcaCloud bundle.

## End-of-print filament

After a completed print, the Box filament stays loaded. The installer turns this on unless you've already chosen, and updates keep your choice.

The next print reuses it only if it starts from the same slot and that slot's filament and vendor haven't changed since. Otherwise the Box unloads and loads as usual.

To cut and unload after each print the way QIDI does:

```gcode
SAVE_VARIABLE VARIABLE=vo_keep_loaded_between_prints VALUE=0
```

To keep filament loaded again:

```gcode
SAVE_VARIABLE VARIABLE=vo_keep_loaded_between_prints VALUE=1
```

This works with files you've already sliced and survives Klipper restarts.

## Stopping a print

When you stop or cancel a print from Fluidd, the touchscreen, or the console (`CANCEL_PRINT`), the nozzle heater turns off and the part fan runs at 100% straight away. The bed then drops 20 mm, or to the bottom of its travel if that's closer, and the toolhead moves into the waste chute. The part fan keeps running until the nozzle is below 170°C. If you change the part fan's speed meanwhile, or a new print starts, it's left as set.

A cancel never homes. It moves only the axes Klipper has homed. If X and Y aren't homed the toolhead stays where it is, and if Z isn't homed the toolhead goes to the chute at its current height, which can take the nozzle across the top of the print. A print resumed after a power loss counts as homed.

When a print stops on an error, such as a failed probe during print start, the heaters and fans turn off and the bed drops 50 mm, or to the bottom of its travel if that's closer. Nothing else moves, so the toolhead stays over the print. If Z isn't homed the bed stays where it is.

Cancelling from Fluidd or Valve Oil UI while print start meshes the bed ends the mesh within a few seconds. `CANCEL_PRINT` typed in the console still waits for the command running to finish.

## A print that pauses on its own

When a print pauses without you asking, the printer plays the [load alert](qidi-box.md#load-alert)'s tune on its beeper and breathes the RGB light amber, a second after the pause, again 20 seconds later, then every 45 seconds for 5 minutes. It stops when you resume or cancel. Valve Oil UI's Home and the VO screen's Printing screen say why the print paused and what to do:

- The external spool ran out at the toolhead. Load it, then resume. With a Box attached you can also continue from a Box slot. See [When the external spool runs out](qidi-box.md#when-the-external-spool-runs-out).
- A Box slot ran out. See [When a slot runs out during a print](qidi-box.md#when-a-slot-runs-out-during-a-print).
- The Box couldn't reload after a slot ran out, or a Box step stopped, with the Box's error.
- A motor slipped. **Resume** homes X and Y first.
- The print file or a macro paused, such as a filament change at a layer.

Your own pause stays quiet: **Pause** in Valve Oil UI, the VO screen, Fluidd, or QIDI's app, and `PAUSE`, `M601`, or `M25` typed alone in a console. A pause that QIDI's automatic reload takes over from by itself doesn't sound either. The tune and the light are the load alert's, so turning them off under **Alerts** in Valve Oil UI's [Settings → Printer](valve-oil-ui.md#printer-settings) silences both.

## Long pauses

A print left paused for 72 hours is cancelled, as Fluidd's **Cancel** does, and the console says why. Moving the toolhead during the pause starts the count again.

To change how long, in hours:

```gcode
SAVE_VARIABLE VARIABLE=vo_pause_timeout_hours VALUE=24
```

It applies from the next pause.

When the printer has sat idle for 12 hours with no print paused, QIDI's idle timeout turns the heaters and the part fan off, and the console says so.

## Motors off between prints

Five minutes after the last move or command, the motors turn off unless a print is running or paused, and the console says so. This follows a home, a move, a calibration, or a Box load as well as a print. The bed stays where it is, as at the end of a print, and the mainboard fan, which runs while the Z motors are on, stops with them. Heaters and fans are left as they are. Home again before moving the toolhead.

Choose 5, 10, 30, or 60 minutes, or **Never**, under **Motors off when idle** in Valve Oil UI's Settings → Printer or the VO screen's Settings → Printer. A change applies from the next move or command. **Never** leaves the motors on until QIDI's 12-hour idle timeout turns them off with the heaters.

## Cleaning the nozzle outside a print

QIDI's `CLEAR_NOZZLE` heats the nozzle, purges at the chute, and wipes it. Run on its own, from Fluidd's macros or the console, it now turns the nozzle heater off when it ends or stops with an error. Inside a print, print start, or calibration, it leaves the nozzle at 140 °C as QIDI's does.

## Z offset

Your Z offset, including adjustments made on the touchscreen during a print, is kept through the start's homing, leveling, and mesh. Cancelling a print during its start no longer wipes the saved offset to `0`. The console shows `Z offset not saved` instead.

At the end of a print, finished or cancelled, the printer saves your Z offset with the adjustments made during the print from the touchscreen, Valve Oil UI, Fluidd, or the console. Adjustments the print file makes itself, such as `SET_GCODE_OFFSET Z_ADJUST=` in a filament profile's start G-code, aren't saved. They apply to that print only, and a cancelled print no longer adds them to the saved offset each time. A filament profile that takes its adjustment back in its end G-code works as before.

### The probe's Z offset

Set how high the nozzle prints only with the Z offset above, the print Z offset. The probe's own Z offset, `z_offset` in `printer.cfg`'s `[probe_air]`, is a factory value for the nozzle's load cell. `PROBE_CALIBRATE` and `SAVE_CONFIG` change it, and Valve Oil UI's Tune used to offer that.

The first Valve Oil update with this change puts a probe Z offset that isn't QIDI's back to QIDI's value: -0.05 mm on the Max 4, -0.075 mm on the Plus 5, -0.11 mm on the Smart 5, and -0.07 mm on the Q2. That moves the nozzle on every print, so Valve Oil UI, the VO screen, and Fluidd show a dialog with the old and new values and how much to change the print Z offset to print as before. Prints won't start until you press **I understand** in one of them, or run `VO_PROBE_OFFSET_ACKNOWLEDGE` in the console. A printer whose probe offset was already QIDI's gets no dialog. If `SAVE_CONFIG` had moved QIDI's value to the bottom of `printer.cfg`, it moves back to `[probe_air]`. Later updates leave the probe offset alone.
