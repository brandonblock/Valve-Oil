## Why

Issue #850 asks for a print that starts by itself at a set time. An operator sets up the print now and the printer starts it later, such as overnight, without anyone at it. Valve Oil UI and the VO screen can only start a print now, and Moonraker's job queue, which stock doesn't load, has no start time.

## What Changes

- `VO_PRINT_SCHEDULE FILE= AT= [SLOTS=] [MESH_PROFILE=] [POLAR_COOLER=]` holds one print to start at a date and time up to 7 days ahead, with the choices the print dialog makes for one print. A new schedule replaces the last. `CANCEL=1` drops it and `DISMISS=1` dismisses its notice.
- At its time the printer sends what the print dialog sends at Start, so vo_print_guard holds the start to the rules every print start follows.
- Scheduling is refused while a print runs, is paused, or is extracting. Any print that starts first drops the schedule, since that print's part is then on the bed.
- The schedule is saved, so it survives a Klipper restart and a power cut. A print starts no later than 10 minutes after its time and is never started late. A schedule dropped without the operator leaves a notice saying why.
- Valve Oil UI's print dialog and the VO screen's print options offer Start Now or Later with a date and time. Home shows the scheduled print with Cancel schedule, and the notice with OK.

The change leaves out a queue of several scheduled prints. Each print after the first would start on the last one's part.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `print-start`: new requirements, A print scheduled for a set time, and A scheduled print through restarts and on Home.

## Impact

- `installer/klipper/extras/print_schedule.py` and its tests, `print_choice.py`'s check shared with it, and `installer/package.yaml`.
- Valve Oil UI: the print dialog, Home's print card, and the fake Moonraker.
- VO screen: the print options and Home.
- `docs/print-start.md` and `CHANGELOG.md`.
