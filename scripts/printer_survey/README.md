# Printer survey

`survey_printer.py` gathers everything adding a printer needs from a real one, in one session with its owner. The owner's side is in [community-supported printers](../../docs/community-printers.md#surveying-the-printer). It runs on the printer from a download of this repository, under the printer's own Python 3.9, and needs nothing installed.

It moves nothing itself. Every move is one the owner starts on the touchscreen, so the trace shows QIDI's own paths, not ours.

## What it does

1. Reads the printer's software, settings, Klipper state, hardware, services, and logs.
2. Reads the board firmware the way the installer does (`board_firmware.read_session`). Klipper and the touchscreen stop for under a minute.
3. Puts `vo_survey_trace.py` into `~/klipper/klippy/extras/` and restarts Klipper. Its config file goes into a folder that `printer.cfg` already includes with a matching pattern (`klipper-macros-qd/*.cfg` on QIDI's stock config). Without one, a single `[include vo_survey_trace.cfg]` line goes at the top of `printer.cfg`.
4. Walks the owner through homing, a Box load, an extruder jog, an unload, an eject, a print with a pause, a resume, and a runout, and a cancelled print. Steps that need a Box, or need there to be none, are marked not applicable.
5. Takes the tracer out (only that line, if it added one), restarts Klipper, copies the printed files, and packs `~/vo-survey-<time>.tar.gz`.

State is kept in `~/vo-survey/<time>/state.json`, and a second run goes on with an unfinished survey. Ctrl-C takes the tracer out unless a print is running. A dropped connection leaves the printer as it is, and `--cleanup` takes the tracer out of a survey that was abandoned.

## The archive

| Path | What it is |
|---|---|
| `summary.json` | Steps and their outcomes, the printed files, the board reports, and every event from `steps.jsonl` |
| `steps.jsonl` | Each step's start, prompts, the owner's answers, print state changes, and end, by Unix time |
| `steps/<step>-before.json`, `-after.json` | Every Klipper object's status around each step |
| `vo_survey_trace.log` | The trace (below) |
| `collect/config/` | The whole config folder, including QIDI's generated `box.cfg` and `MCU_ID.cfg` |
| `collect/vendor/` | QIDI's text files from `~/update` (the firmware manifest) and `~/QIDI_Client` |
| `collect/hashes/` | SHA-256 and size of every file in Klipper, Moonraker, QIDI's app, and the web UIs, for comparing with the defaults mirror |
| `collect/klippy/` | Klipper's Python sources as installed |
| `collect/api/` | Moonraker's views, including `objects.json` with every object's status and `gcode-help.json` |
| `collect/commands/`, `collect/units/`, `collect/python/`, `collect/usb.json` | System, USB and serial layout, services and their unit files, Python versions and packages |
| `collect/logs/`, `end/logs/` | The newest part of each log at the start and at the end |
| `boards/` | `summary.json` and each board tool's snapshot (bootloader and application reads) |
| `printed/` | The G-code files the owner printed |

## Reading the trace

Each line starts with the Unix time, the local time, and `[gN]`, the reactor greenlet that wrote it. Indentation shows what ran inside what.

| Line | Meaning |
|---|---|
| `dump objects {...}` | Every printer object, its class and module, and whether QIDI compiled it, with QIDI objects' attributes |
| `dump commands {...}` | Every G-code command with the function that handles it. A handler in a QIDI module is a vendor command, which needs a stand-in in `installer/tests/gcode_flow/qidi.py` |
| `dump endpoints`, `dump event_handlers`, `dump timers` | What QIDI's modules registered |
| `> UNLOAD_FILAMENT ...` / `< UNLOAD_FILAMENT after 12.3s` | A G-code command and its duration. A print file's own G0 to G3 moves are only counted (`file_moves` on `pos` lines) |
| `> box_extras.method(args)` / `< ... -> result` | A call into a QIDI object, or one it holds (`box_extras.devices[0]`) |
| `key box_extras.('name', default) -> value` | A `get_value_by_key` lookup |
| `> endpoint gcode/script {...}` | A request from Moonraker, the touchscreen, or Fluidd, other than a status read |
| `homing ...` | Homing rails, endstops, and trigger positions |
| `pos {...}` | Each stepper's position (`pos`), rotation distance (`rd`), and the motion queue it follows (`on`: `toolhead`, an extruder, or `own`) |
| `status <object>.<field> <value>` | A change in a sensor, print state, heater target, fan, saved variable, or QIDI object's status |
| `response '...'` | A console message |

A Box slot that follows `extruder` is synced to it. A changing `rd` on a synced slot is QIDI adjusting its speed.
