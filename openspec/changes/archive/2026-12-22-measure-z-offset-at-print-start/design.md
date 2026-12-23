# Design

## Context

See proposal.md for why. These facts shape the approach.

- Print start homes, levels, homes Z again, and meshes with the nozzle at the probing temperature (140 °C unless configured). `M1002 A1` then applies the saved offset, and the start G-code adds QIDI's temperature compensation as a `G92` shift, except on the Q2.
- The adaptive mesh covers only the print's area plus 5 mm. Outside it Klipper extends the edge values, so the commanded height there can be wrong by the plate's own unevenness.
- QIDI's probe triggers at a fixed `delta_v` of 0.08 mV. That is about 34,000 counts, or roughly 190 gf at the scale Automm3AdaptivePA measured on a Max 4.
- `_km_apply_print_offset SAVE=1` saves the runtime offset at every print's end, so a measured offset would overwrite the operator's saved one unless the two are kept apart.

### Printer runs

Plus 5, 0.4 mm nozzle, textured plate, 2026-12-22. The plate was probed before drawing, and the lines were touched at 140 °C after a wipe, with no mesh or offset. The gap error is the height asked for less the thickness measured. A line's figure is the median of its eight points.

| Filament | Nozzle, bed | Four descending lines, 1.0 mm wide | Flat line, 1.0 mm wide | Operator's saved offset plus QIDI's compensation |
|---|---|---|---|---|
| Elegoo PLA | 220 °C, 50 °C | 0.034 to 0.052 mm, mean 0.042 | 0.042 mm | 0.039 mm |
| PETG | 245 °C, 70 °C | 0.046 to 0.051 mm, mean 0.048 | 0.051 mm | 0.057 mm |

- Both filaments came within 0.010 mm of the offset the operator already prints with. That offset was set by eye, so it is a check and not a reference.
- The height where a fitted line reaches zero thickness was worse. It averaged 0.027 mm for PLA and 0.026 mm for PETG, and spread over 0.039 mm and 0.023 mm between lines.
- Points drawn above about 0.35 mm read up to 0.02 mm more than the rest of their line.
- The fitted slope was 0.83 to 0.97.
- Thickness follows the line's width. An earlier PETG run at 0.25 mm measured 0.173, 0.205, 0.246, and 0.287 mm at 0.6, 1.0, 1.5, and 2.0 mm wide, about 0.008 mm for each 0.1 mm of width. The 1.0 mm width was chosen from that run.
- The bare plate 6 mm beside the lines read a median 0.004 to 0.005 mm lower after the lines were drawn. Neighbouring points on it differ by up to about 0.035 mm from its texture, so each point is compared with the plate probed at the same place.
- In the earlier run a few touches were off by 0.02 to 0.22 mm, and the camera showed a line curled up off the plate at the end.
- `PROBE` zeroes the load cell when the command is read, before queued moves finish. Without `M400` first, the zero is taken with the nozzle still pressed on the plate and the next touch triggers in the air.

The module then ran four times on the same printer in the same PETG at 245 °C, after its own homing, leveling, and wipe.

| Run | Gap error | Offset used | Bare plate beside the line afterwards |
|---|---|---|---|
| `VO_MEASURE_Z_OFFSET` | 0.046 mm | 0.014 mm | 0.019 and 0.020 mm lower |
| Start of a measured print | 0.036 mm | 0.006 mm | 0.035 and 0.018 mm lower |
| Start of a measured print, line in front of the prime line | 0.040 mm | 0.010 mm | 0.026 and 0.033 mm lower |
| The same, 5 mm from the prime line | 0.046 mm | 0.016 mm | 0.011 and 0.028 mm lower |

- The operator's saved offset was 0.025 mm.
- Measuring added 2 minutes 54 seconds to the print start.

## Goals / Non-Goals

**Goals:**

- One measurement that corrects for the probe's own offset, its deflection, and the hot nozzle's growth together, with no per-printer constants.
- The same flow on every printer.
- No result better than a wrong one.

**Non-Goals:**

- Correcting mesh or leveling errors across the bed.
- Choosing the operator's preferred squish. That is the adjustment they make.

## Decisions

### A line that comes down toward the plate

The printer draws one line 60 mm long that comes down evenly. With a 0.4 mm nozzle it is 1.0 mm wide and goes from 0.34 mm to 0.12 mm. The plate is probed before drawing at the same eight points where the line is touched afterwards.

```
asked      toolhead Z while drawing, less the plate probed before heating
measured   line top less the plate probed before heating,
           corrected by how far two bare points beside the line have moved since

E                = median over the points of (asked - measured)
offset to apply  = E + operator's adjustment - G92 compensation in effect
```

E is the hot nozzle's growth less the probe's own error, in one number. The heights are measured from the plate at the test line, so the plate's unevenness outside the mesh doesn't reach the result. Probing the same points before and after takes out the plate's texture. QIDI's temperature compensation is read from the print file and taken out, so it isn't counted twice and the Q2, which has none, needs no case of its own.

The line comes down so the measurement can check itself. Thickness has to follow the height asked for along the whole line. A flat line gave the same E, but a missing line, a blob, a clogged nozzle, or a line lifted evenly can look like a flat line at the wrong height.

### Every nozzle size

Thickness depends on the line's width, speed, and flow, so each nozzle size has its own fixed recipe. The slicer's nozzle size comes from the print file, since `printer.cfg` says 0.4 mm whatever is fitted. The recipes start as the 0.4 mm one scaled by the nozzle's diameter in width and heights. The 0.6 and 0.8 mm ones draw slower, since their lines need more plastic for each millimetre. The 0.2 mm one stops at 0.09 mm rather than the scaled 0.06 mm.

Scaling alone isn't proof, because the force on the nozzle doesn't scale the same way, and only the 0.4 mm recipe has been checked on a printer. The maintainer chose to ship every size, with the docs saying which one has been checked. The others can be checked later without judging a first layer. The probe finds the plate with the nozzle that prints, so the nozzle's length drops out, and E on one hotend at one temperature should be the same for every size. A run that draws lines at several widths then gives the size's width, the one whose E matches the 0.4 mm nozzle's.

A size between two recipes, or a file that doesn't say, uses the saved offset.

*Alternative: fit a line and use the height where it reaches zero thickness.* It should cancel plastic that squashes by a share of its thickness, but it spread about two to five times as much between lines in the printer runs and landed further from the operator's offset.

*Alternative: adjust until the thickness equals the height asked for.* It takes several heat cycles for the same answer.

### Sequence

```
mesh, at probing temperature
  |
  v
filament prep: M1002 A1 done, print file read
  |
  v
touch plate at 8 points and 2 beside them   the draw heights start from the real plate
heat to first-layer temperature
prime a few mm, draw the line down to its lowest height, retract, lift
cool to probing temperature, hold until steady
wipe at the chute
touch the line at the 8 points, and the plate at the 2 beside them
  |
  v
check -> apply offset, or keep the saved one
  |
  v
heat, prime line, print
```

The filament prep runs it last, and Klipper puts the line right in front of the prime line, so both come off the plate together. Their middles are 5 mm apart, which leaves about 2 mm between them, since the prime line comes out up to 6 mm wide. The bare points beside the test line are where the prime line goes afterwards, so they need no room of their own. It takes 15 mm of the mesh's area in front of the first layer, 5 mm more than the prime line itself. Without it, the line goes to the closest free spot, clear of the print, the prime line, the cutter, and the chute's approach. With no spot free, the print uses the saved offset. The line's distance from the print doesn't matter, since its thickness is measured from the plate under it.

*Alternative: draw the line during the hot purge after a Box load, to save the extra heat cycle.* Leveling and homing Z afterwards change the Z frame the line was drawn in, the bed is still heating, and starts with filament kept loaded or an external spool have no hot purge. Every printer and start would need a different path.

### Nothing new in the slicer

Many operators never update their start G-code, and a setting that then does nothing looks broken. The measurement runs at the end of `OPTIMIZED_START_PRINT_FILAMENT_PREP`, which Valve Oil's start G-code already calls, and that command has the first layer's temperature. The print file has the rest.

- The start G-code left to run adds the compensation with `G92`, `G92_`, or `M1006`. The reader follows it to take the compensation out before it's applied.
- The first layer is every extruding move at the first height after `SET_PRINT_MAIN_STATUS MAIN_STATUS=printing`, which ends Valve Oil's start G-code. It covers the skirt, the brim, and the wipe tower. Parts printed one at a time start later in the file, so their labels' outlines and the brim's width are added.
- `_VO_PRIME_LINE_START` says where the prime line goes. Without it, that's taken as 10 mm in front of the first layer.
- OrcaSlicer and QIDI Studio write the nozzle size in the settings at the file's end.

It reads 16 KB at a time and lets Klipper run in between, as the prime line's placement does. A file that doesn't say prints with the saved offset.

*Alternative: ask for it in the start G-code, which knows all of these.* It's simpler, but every operator would have to update their slicer and slice again.

### Ooze is handled by cooling and comparing, not by stopping it

The nozzle retracts, cools to the temperature print start already probes at, and is wiped at the chute, as the mesh's nozzle is. What remains is on the nozzle for the plate and the line alike and cancels, as long as it stays the same. The two bare points beside the line show whether it did. The hold after cooling is there because QIDI's Z home false-triggers within seconds of a fast temperature change.

### When a measurement is refused

The measurement isn't used and the console names the reason when:

- the bare points beside the line moved by more than their limit.
- the points spread too far around their median, or the thickness doesn't follow the height asked for. This covers no line, a blob, a line that lifted, and filament too soft to measure.
- a touch lands far from where the plate or line should be. That touch is repeated once first.
- there is no recipe for the nozzle size the file was sliced for.
- the test line has no free spot on the plate.
- the resulting offset is outside a fixed limit from the saved one. A wrong reading in this direction would drive the nozzle into the plate.
- a probe, move, or heater wait fails with a command error.

The module catches these errors itself, so none reach the print file. A Klipper shutdown still ends the print, as anywhere else. A cancel ends the measurement between touches. The limits start from the spreads in the printer runs, in one place in the module.

### A refused measurement pauses the start

An operator who has turned the measurement on stops watching first layers, so a print that quietly falls back to a bad saved offset would gouge the plate with nobody there. Print start pauses instead, unless `vo_measure_z_offset_pause` is 0. It pauses for every reason, also one that has nothing to do with the plate, such as a nozzle size without a recipe.

The pause comes at the end of the filament prep, since the print file stops only after the prep's line. Everything but the prime line is done by then, so resuming heats the nozzle and prints. It uses the runtime offset as it is, so an adjustment made during the pause counts and is saved as for any unmeasured print. It doesn't measure again, because the failed line is still on the plate where the next one would go.

### The operator's adjustment is saved apart from the measurement

While a print's offset was measured, `SAVE=1` saves the runtime offset less the measured part to its own saved variable, and leaves `z_offset` alone. Without this, the next measurement would cancel whatever the operator adjusted.

The measured part lives in the offset macro's variables, next to the flag that says this print's offset was applied, and the next print start clears it. A Klipper restart loses both. A print resumed after a power cut keeps the vendor's restored offset, and its end saves nothing, as for any resumed print today.

*Alternative: apply the measurement as a `G92` shift and leave the runtime offset alone.* The operator's adjustment would then go to `z_offset`, where the measurement cancels it at the next print.

### One module with two callers

The print start command and the console command run the same code. The console command homes, levels where the printer has it, asks for the temperature, reports every touch and the offset it would apply, and applies nothing. It is refused during a print like the other calibrations.

## Risks / Trade-offs

- [Thickness depends on how the line is drawn, and only one printer, nozzle, PLA, and PETG have been measured.] → Each nozzle size's recipe is fixed, the docs say only the 0.4 mm one has been checked, a result more than 0.1 mm from the saved offset isn't used, the setting is off by default, and every result is logged with its touches so reports from other printers can be compared.
- [Soft filament gives way under a 140 °C nozzle at about 190 gf.] → PLA on a 50 °C bed and PETG on a 70 °C bed measured well. TPU and hotter beds haven't been measured, and the spread and slope checks are what refuses them.
- [The low end could scrape the plate when the saved offset is far too low.] → Heights start from the plate as just probed, not from the mesh or the saved offset, and with a 0.4 mm nozzle the line stops at 0.12 mm, above the largest temperature correction QIDI applies. A 0.2 mm nozzle's scaled line would stop at 0.06 mm, below that correction at 300 °C, so it stops at 0.09 mm instead.
- [The hotend may still be growing when the line is drawn.] → Prime before drawing. The four lines of each run, drawn one after another, showed no steady rise.
- [A wrong offset scrapes the plate.] → The refusal rules, the pause when one applies, the limit from the saved offset, and off by default.
- [Every measured start costs a heat cycle.] → Operators choose it, and logged results show whether measuring less often is enough.
- [The test line stays on the plate next to the print.] → It is as thin as the prime line and comes off with it.
- [Automm3AdaptivePA is under PolyForm Strict.] → No code or text comes from it.
