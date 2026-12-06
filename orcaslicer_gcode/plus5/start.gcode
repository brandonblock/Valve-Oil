;===== PRINT_PHASE_INIT =====
SET_PRINT_STATS_INFO TOTAL_LAYER=[total_layer_count]
SET_PRINT_MAIN_STATUS MAIN_STATUS=print_start
M220 S100
M221 S100
DISABLE_ALL_SENSOR
M1002 R1
M107
CLEAR_PAUSE
G29.0
OPTIMIZED_PRINT_START_HOME BEDTEMP=[bed_temperature_initial_layer_single] CHAMBER=[chamber_temperature] CHAMBER_MIN_TEMP={chamber_minimal_temperature[initial_tool]}

;===== BOX_PREPAR =====
OPTIMIZED_START_PRINT_FILAMENT_PREP EXTRUDER=[initial_no_support_extruder] FIRSTLAYERTEMP=[nozzle_temperature_initial_layer] PURGETEMP={nozzle_temperature_range_high[initial_tool]} BEDTEMP=[bed_temperature_initial_layer_single] CHAMBER=[chamber_temperature] CHAMBER_MIN_TEMP={chamber_minimal_temperature[initial_tool]}

;===== PRINT_START =====
; Turn on Polar cooler, comment out if you don't want this
M106 P4 S255
; Select the initial tool before the front prime line.
T[initial_tool]
; Set bed target temperature (do not wait).
M140 S[bed_temperature_initial_layer_single]
; Set chamber target temperature (do not wait).
M141 S[chamber_temperature]
; Use absolute coordinates for the front prime line.
G90
; Move to a known Z reference before applying nozzle-temperature compensation.
G1 Z10 F600
; Apply QIDI's nozzle-temperature compensation from the first-layer target.
M1006 Z{10 - ((nozzle_temperature_initial_layer[initial_tool] - 130) / 14 - 5.0) / 100}
; Move to the adaptive front prime start point when the first layer leaves room.
{if first_layer_print_min[1] - 10 >= print_bed_min[1]}
{if first_layer_print_min[0]+45 <= print_bed_max[0]}
G1 X{first_layer_print_min[0]+45} Y{first_layer_print_min[1]-10} F20000
{else}
G1 X180 Y0 F20000
{endif}
{else}
G1 X180 Y0 F20000
{endif}
; Wait for nozzle to be fully back at first-layer temperature at the prime start.
M109 S[nozzle_temperature_initial_layer]
; Tell Valve Oil UI the prime line is next.
_VO_START_STAGE STAGE=prime
; Use relative extrusion for the prime line.
M83
; Reset extruder position before priming.
G92 E0
; Draw a fat front prime line to consume high-temp ooze from the final heat-up.
G1 Z0.5 F900
G1 Z{initial_layer_print_height} F1200
; Load the nozzle no faster than the filament's max volumetric speed.
{if filament_max_volumetric_speed[initial_tool] > 0}
G1 F{min(300, filament_max_volumetric_speed[initial_tool]/(filament_diameter[initial_tool]*filament_diameter[initial_tool]*3.14159/4)*60)}
{else}
G1 F300
{endif}
G1 E6
M106 S200
; Draw the line (0.5 mm of filament per mm) no faster than the filament's max volumetric speed.
{if filament_max_volumetric_speed[initial_tool] > 0}
G1 F{min(1200, filament_max_volumetric_speed[initial_tool]/(filament_diameter[initial_tool]*filament_diameter[initial_tool]*3.14159/4)*60*2)}
{else}
G1 F1200
{endif}
{if first_layer_print_min[1] - 10 >= print_bed_min[1]}
{if first_layer_print_min[0]+45 <= print_bed_max[0]}
G1 X{first_layer_print_min[0]+5} E20
; Taper the last 5 mm (0.16 mm of filament per mm) no faster than the filament's max volumetric speed.
{if filament_max_volumetric_speed[initial_tool] > 0}
G1 F{min(6000, filament_max_volumetric_speed[initial_tool]/(filament_diameter[initial_tool]*filament_diameter[initial_tool]*3.14159/4)*60*6.25)}
{else}
G1 F6000
{endif}
G1 X{first_layer_print_min[0]} E0.8
{else}
G1 X140 E20
; Taper the last 5 mm (0.16 mm of filament per mm) no faster than the filament's max volumetric speed.
{if filament_max_volumetric_speed[initial_tool] > 0}
G1 F{min(6000, filament_max_volumetric_speed[initial_tool]/(filament_diameter[initial_tool]*filament_diameter[initial_tool]*3.14159/4)*60*6.25)}
{else}
G1 F6000
{endif}
G1 X135 E0.8
{endif}
{else}
G1 X140 E20
; Taper the last 5 mm (0.16 mm of filament per mm) no faster than the filament's max volumetric speed.
{if filament_max_volumetric_speed[initial_tool] > 0}
G1 F{min(6000, filament_max_volumetric_speed[initial_tool]/(filament_diameter[initial_tool]*filament_diameter[initial_tool]*3.14159/4)*60*6.25)}
{else}
G1 F6000
{endif}
G1 X135 E0.8
{endif}
; Pull the filament back for the travel to the first part; Klipper puts it back when the print first extrudes.
_VO_PRIME_RETRACT
; Lift off after the tapered finish.
G1 Z1 F1200
; Turn the part cooling fan back off after the prime line.
M106 S0
; Reset extruder position for the print proper.
G92 E0
; Restore absolute extrusion mode for sliced moves.
M82
; Tell Valve Oil UI the start is over.
_VO_START_STAGE DONE=1
; Mark printer status as actively printing after startup completes.
SET_PRINT_MAIN_STATUS MAIN_STATUS=printing
; Turn the exhaust fan off after the purge. OrcaSlicer writes its own M106 P3 right after this when a filament has air filtration on during the print.
M106 P3 S0
