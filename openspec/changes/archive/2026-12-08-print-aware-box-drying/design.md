## Context

- QIDI's drying (`box_extras`) sets the Box heater and starts a timer that, every 300 s, sends `RUN_STEPPER` and `G4 P5000` for each of the Box's four slots through `run_script_from_command`. Those dwells stall a print, and a turn during print start's Z homing shut Klipper down (`openspec/observations/qidi-box/state-and-commands.md`, Heater/dryer).
- `installer/klipper/extras/box_dry_guard.py` therefore refuses print starts while a Box dries and drying starts during a print. `print_guard.py` takes the installer lock for the same drying starts.
- `installer/klipper/extras/box_spool_roll.py` already turns empty slots of a heated Box during prints on its own motion queue, behind the `vo_box_spool_roll` saved variable (off unless 1), and leaves a Box alone while QIDI's drying runs.
- QIDI's reported time left (`box_extras` `boxes[N].end_time`) doesn't count down on some firmware, so the VO UI keeps its own record of each dry it starts in Moonraker (`ui/src/state/box-dry.ts`). A dry started on QIDI's screen shows no time.
- The VO UI heater dialog (`ui/src/components/box/HeaterDialog.tsx`) and the VO screen's (`rust/crates/vo-screen/src/screens/qbox/heater.rs`) offer Dry (QIDI's drying, between prints with every slot empty) and Heat (a target until turned off). The Fluidd fork has no drying control. It has the spool-turning switch in its Box settings.
- The VO screen is the default touchscreen app. An operator can still switch back to QIDI's app.

## Goals / Non-Goals

**Goals:**
- One owner for Box heat. Drying is Box heat that turns off after a time.
- Prints and drying run together, with no guard.
- Every client shows the same time left, read from the printer.
- Empty slots turn whenever a Box heats.

**Non-Goals:**
- A material temperature ceiling for drying, temperature checks before feeding, or choosing which slots turn.
- Showing QIDI's own drying countdown on QIDI's screen.
- RS-485 Boxes, whose drying path hasn't been traced.

## Decisions

### Valve Oil takes over QIDI's drying commands

A new module, `vo_box_heat` (`installer/klipper/extras/box_heat.py`), replaces `box_dry_guard`. At `klippy:ready`, when `box_extras` exists, it registers its own handlers for `BOX_START_DRYING`, `BOX_STOP_DRYING`, and `ENABLE_BOX_DRY` and `DISABLE_BOX_DRY` where the firmware has them. Nothing calls QIDI's handlers, so QIDI's drying timer never starts. `print_guard`'s installer lock still wraps the start commands, so the order the two modules wrap them in is tested.

The command names stay because the VO UI, the VO screen, and QIDI's app already send them, and `installer-lifecycle`'s lock rule already lists them. A new `VO_` command would only add a second name for the same thing.

The start handler sets `heater_generic heater_box<N>` through Klipper's heater object, as `SET_HEATER_TEMPERATURE` does, and records the end time. Klipper's own heater limits apply. `TIME=` keeps QIDI's meaning, whole hours.

### The timer follows the heater

The module keeps one end time per Box and checks it from a reactor timer. When the time runs out it sets the target to 0. A target of 0 from any writer ends the timer. Any other target change keeps it, because drying is Heat plus a timer, not a separate mode.

Print end, cancel, and Klipper's idle timeout turn every Box heater off. Those three leave a Box on a timer heating (operator decision, 2026-12-08). QIDI's drying kept itself through the idle timeout because its G4 dwells kept the printer busy, and a dry started during a print should run its full time. The module keeps the timed Boxes' targets across those commands and puts them back afterwards. A Box heating without a time still goes off.

Nothing is saved. Klipper starts every heater target at 0, so after a restart or power loss there's nothing to resume and nothing to clean up. If QIDI's `box_extras` restarts its drying from the saved `box_drying_state` at start, the module stops that before any turn (task 1.3).

The status publishes, per Box, the end time as epoch seconds, or nothing. It changes only when a timer starts or ends, so Moonraker doesn't send an update every second. Clients count down from it.

### Spools turn whenever a Box heats

`box_spool_roll` drops `vo_box_spool_roll` and its exception for Boxes where QIDI's drying runs. A leftover saved `vo_box_spool_roll` is ignored. Its status loses `enabled` and keeps `rolling`.

### Clients

- VO UI: the heater dialog becomes one Heat form with the target, under the limit `boxHeaterMax`/`boxHeatLimiters` already applies, and "Turn off after" (Never, 4, 8, 12, 24 h, or a 1–24 h stepper). With a time it sends `BOX_START_DRYING`. Without one it sends `SET_HEATER_TEMPERATURE`. While heating it shows the time left from the printer's status and lets the operator add, change, or clear the time. `box-dry.ts`, its `box_dry` Moonraker record, `dryBlocker`, `canDry`, `dryRolls`, and the Box settings spool switch go.
- VO screen: the same form and running view, from the same status.
- Fluidd fork: the spool switch goes from Box settings, and the Box card shows time left beside the Box heater. It ships as a fork release pinned in `installer/package.yaml`.
- QIDI's app, when an operator switches back to it: its Dry button starts timed heat. Its own drying display stays idle, and it shows the heater target.

### Installer

Install removes `box_dry_guard` and adds `vo_box_heat` through `installer/package.yaml` operations. An upgrade from any earlier version leaves no guard behind. Uninstall removes `vo_box_heat`, which hands the drying commands back to QIDI.

## Risks / Trade-offs

- A QIDI Box heater timeout could turn the heat off before a long timed heat ends. Task 1.4 checks for one. If it exists, the module keeps the heat alive within the Heat limit or ends the timer with a console message. It doesn't patch QIDI's code.
- With the guard gone, a print can start with a Box at the heat the operator chose. The Heat limit in the VO clients is the only limit, as it already is for plain Box heat. This is the agreed trade-off for not adding a material ceiling.
- Drying from QIDI's screen no longer turns spools by its own `box_drying_roll_enable`. Spools turn by Valve Oil's empty-slot rule instead, which is safer during a print and turns fewer slots.
- An operator on QIDI's app sees heat but not a countdown. This is accepted because the VO screen is the default.
