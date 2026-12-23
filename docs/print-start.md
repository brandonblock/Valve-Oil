# Print start and end

[← Back to the README](../README.md)

Prints sliced with this project's [start G-code](install.md#slicer-start-g-code) use Valve Oil's start. Files sliced with QIDI's stock G-code still print the stock way.

## What's faster

- **Homing:** print preparation doesn't home anything twice. On the Max 4, X and Y home faster and back off less, and QIDI's closed-loop homing checks stay in place.
- **Leveling and bed mesh:** the moves between probe points run at your printer's top speed and full acceleration instead of QIDI's slower limits. On the Q2 they run at 500 mm/s instead of QIDI's 150 mm/s for Z tilt and 100 mm/s for the bed mesh.
- **Filament handling:** less fixed waiting around the cutter, chute wipes, and saving settings. The [QIDI Box](qidi-box.md#load-and-unload-speed) loads and unloads faster.
- **Filament stays loaded** between prints, so the next print with the same slot skips the unload and reload. See [below](#end-of-print-filament).
- **Filament changes** to a slot that's already loaded skip heating to the filament-change temperature and cooling back down, saving about 25 seconds per change.

The start also cleans the nozzle at the rear chute and scrapes it on the rear of the bed before leveling, homes Z again after leveling on the Max 4 and Plus 5, and draws the front prime line just ahead of your print when there's room, ending in front of the part the print starts on. The prime line's retract is put back right before the print first extrudes, so the first line starts where it should.

### No input shaper calibration

If an axis has no input shaper, for example because no calibration is saved, Klipper uses QIDI's stock calibration for your printer. Nothing is written to `printer.cfg`, so your own calibration replaces it as soon as it runs.

Until a calibration is saved for both axes, leveling and bed mesh moves run at QIDI's acceleration of 10000 mm/s². Fluidd shows a red banner, and the console warns at startup and after every home:

`WARNING: No input shaper calibration is saved. Valve Oil is utilizing Qidi's default shaper and limiting acceleration during homing and meshing to 10000 mm/s².`

A calibration you've just run counts before `SAVE_CONFIG`. If `printer.cfg` has no `[input_shaper]` section, the warning says `Input shaping is off.` instead.

QIDI's calibration is close on most printers but not tuned to yours, so run [input shaper calibration](tools.md#input-shaper-calibration). Accelerations your slicer sets during a print aren't limited.

## Following the start

While the start runs, the print card on Valve Oil UI's Home lists its stages in the order this start runs them, with the current one marked, whether the print came from Valve Oil UI, a slicer, Fluidd, or the touchscreen. Done stages are ticked. The heating stages show their targets, and **Loading filament** shows the Box slot. The list depends on the start. A Box print loads its slot first. With filament kept loaded, the bed heats before the nozzle is cleaned. [Staggered heating](#staggered-heating) heats the bed and chamber before homing. The Max 4 and Plus 5 level the bed and home Z again before the mesh. With [Measure Z offset before each print](#measure-the-z-offset-before-each-print) on, **Measuring the Z offset** comes after the mesh.

The last stage, **Heating and prime line**, covers heating the nozzle to the first layer's temperature and drawing the prime line. Files you've already sliced show the stages too.

## Reuse a saved bed mesh

By default, each print start measures a fresh adaptive mesh over the area being printed. Every printer does this the same way. It probes the parts the file defines plus 5 mm around them, no farther apart than a whole-bed mesh's points, with at least 3 points a side. A file that defines no parts gets a whole-bed mesh. `BED_MESH_CALIBRATE` sent between prints, such as from Valve Oil UI's **Calibrate**, probes the whole bed. A `BED_MESH_CALIBRATE` of your own in another config file, such as `printer.cfg`, runs instead, and a printer warning names that file. Remove it and restart Klipper to use Valve Oil's.

To load a saved Klipper bed-mesh profile instead, save its exact name:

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

## Schedule a print

To start a print later, such as overnight, choose **Later** under **Start** in Valve Oil UI's print dialog or the VO screen's print options, pick a date and time up to 7 days ahead, and touch **Schedule**. The slots, mesh, and polar cooler you chose apply when it starts. Home shows the scheduled print until then, with **Cancel schedule**. Clear the bed before you schedule, since nobody is there when it starts.

One print can be scheduled at a time, and scheduling another replaces it. A print can't be scheduled while one runs or is paused. The scheduled print still starts at its time after a Klipper restart or a power cut.

It doesn't start if:

- another print starts first, since that print's part is then on the bed.
- the printer is off or Klipper is stopped from its time until 10 minutes after it. It never starts late.
- its start is still refused 10 minutes after its time, such as while filament dries on the bed. The printer tries again until then.

Home then says why, until you touch **OK**.

## Polar cooler

The Max 4 and Plus 5 take QIDI's polar cooler, but the printer can't tell whether one is plugged in, so Valve Oil offers it unless you say there's none. If no polar cooler is plugged in, turn off **Polar cooler attached** in Settings → Printer in Valve Oil UI or on the VO screen, or:

```gcode
SAVE_VARIABLE VARIABLE=vo_polar_cooler_attached VALUE=0
```

Turned off, the print dialog doesn't offer the polar cooler, and its switch is gone from Valve Oil UI's Fans and lights and the VO screen's **Tune** and **Control → Fans**.

The print dialog offers the polar cooler for each print. It opens on the setting QIDI's app saved, `enable_polar_cooler`, which Valve Oil's OrcaSlicer and QIDI Studio start G-code also follow when no choice is made. To change that setting, run `SAVE_VARIABLE VARIABLE=enable_polar_cooler VALUE=1`, or `VALUE=0`, in the console. Turned off, the cooler stays off for that whole print, even where the file turns it on.

During a print, **Polar cooler** on the VO screen's **Tune** and **Control → Fans** switches the cooler on or off at once, as the switch on Valve Oil UI's Fans and lights card does. The end of the print, or a cancel, turns it off.

## Bed mesh fade

The bed mesh follows the bed in full up to 1 mm and fades out by 10 mm. Above 10 mm the toolhead moves flat, which saves work on every move. QIDI's configuration applied the mesh at every height. This is Klipper's own `fade_start` and `fade_end`.

Set the height with `vo_bed_mesh_fade_end`, or **Bed mesh fade height** in Valve Oil UI's [Settings → Printer](valve-oil-ui.md#printer-settings). It takes effect when Klipper next restarts. `0` applies the mesh at every height again:

```gcode
SAVE_VARIABLE VARIABLE=vo_bed_mesh_fade_end VALUE=0
```

Heights between `0` and `5` count as `5`. Klipper refuses a mesh with a point further from Z0 than the fade distance, so a print start's mesh would fail. A `fade_start`, `fade_end`, or `fade_target` in `printer.cfg`'s `[bed_mesh]` takes precedence, and the setting isn't used.

## Bed mesh area and probe points

The bed mesh probes the area and number of points in `printer.cfg`'s `[bed_mesh]`. A warped bed can need more points for a good first layer. Set them in **Bed mesh minimum**, **Bed mesh maximum**, and **Bed mesh probe points** in Settings → Printer in Valve Oil UI or on the VO screen, or:

```gcode
SAVE_VARIABLE VARIABLE=vo_bed_mesh_probe_count VALUE=[11,11]
SAVE_VARIABLE VARIABLE=vo_bed_mesh_min VALUE=[30,30]
SAVE_VARIABLE VARIABLE=vo_bed_mesh_max VALUE=[290,290]
```

They take effect when Klipper next restarts, and Valve Oil and QIDI firmware updates keep them. The adaptive mesh at print start scales its points from these too. **Reset to** in the settings, or `VALUE=None`, goes back to `printer.cfg`'s value.

The area stays inside `printer.cfg`'s `mesh_min` and `mesh_max`, which keep every point on the plate, and is at least 20 mm a side. Probe points can be 4 to 11 along each side, or 3 to 6 on printers whose mesh uses `lagrange` (the Smart 5, Q2, and Q2C, unless `printer.cfg` changes it). A value outside these isn't used, and `printer.cfg`'s is. A `zero_reference_position`, `relative_reference_index`, or `faulty_region` in `[bed_mesh]` leaves the mesh as `printer.cfg` sets it, and the settings aren't shown.

## Minimum chamber temperature

Needs OrcaSlicer 2.4.2 or later with this project's start G-code.

Set the filament profile's chamber **Target** and **Minimal** temperatures. With Target `60°C` and Minimal `50°C`, leveling and printing begin once the chamber reaches `50°C`, while heating continues toward `60°C`. The first tool's filament sets the minimum, and a minimum above the target is capped at the target.

A Minimal of `0`, QIDI Studio, and older start G-code all keep the usual wait for 3 °C below the target.

On the Q2, QIDI holds the chamber at 65 °C, below its heater's limit of 70 °C. A higher Target heats to 65 °C, print start then waits for 62 °C at most, and the [bed soak test](tools.md#bed-soak-test) heats to 65 °C as well.

## Auxiliary fan while heating the chamber

While print start waits for the chamber, the auxiliary fan runs at 50% to move the bed's heat around the chamber, then goes back to the speed it had. A fan already running faster, as a temperature preset can leave it, keeps its speed. Change the speed in Valve Oil UI's [Settings → Printer](valve-oil-ui.md#printer-settings) or the VO screen's [Settings → Printer](vo-screen.md#printer-settings), or with:

```gcode
SAVE_VARIABLE VARIABLE=vo_chamber_heat_aux_fan VALUE=100
```

`0` leaves the fan as it is. Max 4, Plus 5, and Q2, the printers with a chamber heater.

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

## Finished print light

On the Max 4, Plus 5, and Smart 5, the RGB light breathes in the printer's color when a print finishes, so you can see it's done from across the room. The color is the one picked in Valve Oil UI's **Settings → General → Color** or the VO screen's **Settings → Screen**. Without one, it's Valve Oil's amber. Valve Oil UI and the VO screen show the light as **Breathe**.

It keeps breathing until the next print starts, then goes back to the printer's status light. Picking another effect or color, or turning the light off, ends it there. A cancelled print, or one that stopped on an error, doesn't light. If you've picked your own light effect, it stays as it is.

To turn it off, use **Breathe the RGB light when a print finishes** in Settings → Printer in Valve Oil UI or on the VO screen, or:

```gcode
SAVE_VARIABLE VARIABLE=vo_finish_light VALUE=0
```

## Stopping a print

When you stop or cancel a print from Fluidd, the touchscreen, or the console (`CANCEL_PRINT`), the nozzle heater turns off and the part fan runs at 100% straight away. The bed then drops 20 mm, or to the bottom of its travel if that's closer, and the toolhead moves into the waste chute. On the Smart 5 it then comes straight forward to Y 169, clear of the rear window, as it does at the end of a print. The part fan keeps running until the nozzle is below 170°C. If you change the part fan's speed meanwhile, or a new print starts, it's left as set.

A cancel never homes. It moves only the axes Klipper has homed. If X and Y aren't homed the toolhead stays where it is, and if Z isn't homed the toolhead goes to the chute at its current height, which can take the nozzle across the top of the print. A print resumed after a power loss counts as homed.

When a print stops on an error, such as a failed probe during print start, the heaters and fans turn off and the bed drops 50 mm, or to the bottom of its travel if that's closer. Nothing else moves, so the toolhead stays over the print. If Z isn't homed the bed stays where it is.

Cancelling from Fluidd or Valve Oil UI while print start meshes the bed ends the mesh within a few seconds. `CANCEL_PRINT` typed in the console still waits for the command running to finish.

On the Q2 the cancel also drops the bed 20 mm and goes into the waste chute, along QIDI's own Q2 path and one axis at a time, so it never cuts diagonally into or out of the chute's pocket behind the bed: from over the bed it goes to X85, then to Y260, then into the chute. From behind the bed, outside X85 to X112, it first comes straight forward to Y270. While a home has set positions it hasn't found yet, the cancel moves nothing.

## A print that pauses on its own

When a print pauses without you asking, the printer plays the [load alert](qidi-box.md#load-alert)'s tune on its beeper and breathes the RGB light amber, a second after the pause, again 20 seconds later, then every 45 seconds for 5 minutes. It stops when you resume or cancel. Valve Oil UI's Home and the VO screen's Printing screen say why the print paused and what to do:

- The external spool ran out at the toolhead. Load it, then resume. With a Box attached you can also continue from a Box slot. See [When the external spool runs out](qidi-box.md#when-the-external-spool-runs-out).
- A Box slot ran out. See [When a slot runs out during a print](qidi-box.md#when-a-slot-runs-out-during-a-print).
- The Box couldn't reload after a slot ran out, or a Box step stopped, with the Box's error.
- A motor slipped. **Resume** homes X and Y first.
- The print file or a macro paused, such as a filament change at a layer.

Your own pause stays quiet: **Pause** in Valve Oil UI, the VO screen, or Fluidd, and `PAUSE`, `M601`, or `M25` typed alone in a console. A runout that [carries on by itself](qidi-box.md#when-a-spool-runs-out) doesn't sound either. The tune and the light are the load alert's, so turning them off under **Alerts** in Valve Oil UI's [Settings → Printer](valve-oil-ui.md#printer-settings) or on the VO screen's [Settings → Printer](vo-screen.md#printer-settings) silences both.

## Long pauses

A print left paused for 72 hours is cancelled, as Fluidd's **Cancel** does, and the console says why. Moving the toolhead during the pause starts the count again.

To change how long, in hours:

```gcode
SAVE_VARIABLE VARIABLE=vo_pause_timeout_hours VALUE=24
```

It applies from the next pause.

When the printer has sat idle for 12 hours with no print paused, QIDI's idle timeout turns the heaters and the part fan off, and the console says so.

## Homing and leveling during a print

While a print runs or is paused, the printer refuses homing, probing, and leveling sent from the touchscreen, Fluidd, or the console, and the console says `G28 can't run while a print is running or paused. Cancel the print first.` This covers `G28`, `G29`, `BED_MESH_CALIBRATE`, `Z_TILT_ADJUST`, probing, QIDI's bed screw moves (`MOVE_SCREW1` to `MOVE_SCREW4`), QIDI's calibrations `M4029` to `M4032` and `M901`, and the calibrations and nozzle tools that home first. Each would move the toolhead the print is using, or home Z onto the part. The print's own start G-code still homes, levels, and meshes.

While the print runs, `PARK`, `G27`, QIDI's `CLEAR_NOZZLE` and `CUT_FILAMENT_1`, `G91`, and a `G92` that sets X, Y, or Z are refused too, since they would move the toolhead off the print or send its next moves somewhere else. While it's paused, you can park, clean the nozzle, cut filament, or move the toolhead aside, and the print resumes where it paused.

Also refused while a print runs or is paused:

- `M23`, `SDCARD_PRINT_FILE`, QIDI's power-loss resume `SDCARD_POWER_OFF_CONTINUES_PINT_FILE`, and `SDCARD_RESET_FILE`, from anything that sends them. Each would end a paused print without the cancel and leave the heaters on, and a print started over a paused one ignored its own pauses. A print start from a client is refused before it deletes the print's cached copy, which a power-loss resume prints from. Cancel the print first. **Done** after a print still clears it.
- QIDI's `TRY_INTO_EXTRUDER` and `FILAMENT_IN_OUT_HOTEND`, which push filament out where the toolhead is, over the part.
- QIDI's `TOOL_CHANGE_START`, which the print file sends to start a filament change. Sent from the console, the printer skipped the print's moves after it.
- `M84`, `M18`, and `PRINT_END`, which turn the motors off. The print then lost its position, and its next pause could home Z onto the part.
- A tool change to a tool whose slot is on no connected QIDI Box, such as `T4` with one Box. The console says `T4 not run: it uses 2A, which is on no connected QIDI Box.`
- `RESUME_PRINT` while the toolhead's filament sensor sees no filament, as **Resume** does. The console says `Load filament before resuming the print. The toolhead's filament sensor sees none.`

## Motors off between prints

Five minutes after the last move or command, the motors turn off unless a print is running or paused, and the console says so. This follows a home, a move, a calibration, or a Box load as well as a print. The bed stays where it is, as at the end of a print, and the mainboard fan, which runs while the Z motors are on or the nozzle is heating, stops with them unless the nozzle is still heating. Heaters and fans are left as they are. Home again before moving the toolhead.

Choose 5, 10, 30, or 60 minutes, or **Never**, under **Motors off when idle** in Valve Oil UI's Settings → Printer or the VO screen's Settings → Printer. A change applies from the next move or command. **Never** leaves the motors on until QIDI's 12-hour idle timeout turns them off with the heaters. On the Q2, whose idle timeout leaves the motors on, **Never** leaves them on until a print ends or is cancelled.

## Cleaning the nozzle outside a print

QIDI's `CLEAR_NOZZLE` heats the nozzle, purges at the chute, and wipes it. Run on its own, from Fluidd's macros or the console, it now turns the nozzle heater off when it ends or stops with an error. Inside a print, print start, or calibration, it leaves the nozzle at 140 °C as QIDI's does.

## Z offset

Your Z offset, including adjustments made on the touchscreen during a print, is kept through the start's homing, leveling, and mesh. Cancelling a print during its start no longer wipes the saved offset to `0`. The console shows `Z offset not saved` instead.

At the end of a print, finished or cancelled, the printer saves your Z offset with the adjustments made during the print from the touchscreen, Valve Oil UI, Fluidd, or the console. Adjustments the print file makes itself, such as `SET_GCODE_OFFSET Z_ADJUST=` in a filament profile's start G-code, aren't saved. They apply to that print only, and a cancelled print no longer adds them to the saved offset each time. A filament profile that takes its adjustment back in its end G-code works as before.

### Measure the Z offset before each print

The printer can measure the Z offset itself at the start of each print. It prints an 80 mm test line in front of the prime line, lets the nozzle cool and wipes it, then measures the line's height with the nozzle's load cell. The print then uses the offset that puts the nozzle at the height your slicer asks for. It's off by default, because each start takes about 3 minutes longer.

1. Set the slicer to the nozzle size that's fitted. The test line is different for 0.2, 0.4, 0.6, and 0.8 mm nozzles, and there is none for other sizes. Only the 0.4 mm one has been checked on a printer, so with the others watch the first layer and adjust it if you need to.
2. Turn on **Measure Z offset before each print** in Settings → Printer in Valve Oil UI or on the VO screen, or run:

```gcode
SAVE_VARIABLE VARIABLE=vo_measure_z_offset VALUE=1
```

It works with Valve Oil's [start G-code](install.md#slicer-start-g-code), including in files you've already sliced. Files sliced with QIDI's aren't measured and don't pause. They use the saved Z offset.

The console shows the offset the print uses.

If the measurement fails, the print pauses before the prime line with the nozzle off, and the console says why. The line may not have stuck, there may be no room for it on the plate, or the result may be more than 0.1 mm from your saved Z offset, so set that by eye first. **Resume** prints with your saved Z offset, including any change you make to it during the pause. To measure again, cancel, clear the plate, and start the print again.

To have the print go on with your saved Z offset instead of pausing, turn off **Pause if the Z offset can't be measured** under the setting, or run:

```gcode
SAVE_VARIABLE VARIABLE=vo_measure_z_offset_pause VALUE=0
```

If you'd like the first layer closer or higher, adjust the Z offset during a measured print as usual. That adjustment is added to every later measurement. Your saved Z offset doesn't change, and prints use it again when you turn the setting off.

To measure without printing, load filament, clear the plate, and run this with your filament's first layer temperatures and your nozzle size. It homes, levels, prints a test line, and shows the offset without changing anything:

```gcode
VO_MEASURE_Z_OFFSET NOZZLETEMP=220 BEDTEMP=60 NOZZLE=0.4
```

### The probe's Z offset

Set how high the nozzle prints only with the Z offset above, the print Z offset. The probe's own Z offset, `z_offset` in `printer.cfg`'s `[probe_air]`, is a factory value for the nozzle's load cell. `PROBE_CALIBRATE` and `SAVE_CONFIG` change it, and Valve Oil UI's Tune used to offer that.

The first Valve Oil update with this change puts a probe Z offset that isn't QIDI's back to QIDI's value: -0.05 mm on the Max 4, -0.075 mm on the Plus 5, -0.11 mm on the Smart 5, and -0.07 mm on the Q2. That moves the nozzle on every print, so Valve Oil UI, the VO screen, and Fluidd show a dialog with the old and new values and how much to change the print Z offset to print as before. Prints won't start until you press **I understand** in one of them, or run `VO_PROBE_OFFSET_ACKNOWLEDGE` in the console. A printer whose probe offset was already QIDI's gets no dialog. If `SAVE_CONFIG` had moved QIDI's value to the bottom of `printer.cfg`, it moves back to `[probe_air]`. Later updates leave the probe offset alone.
