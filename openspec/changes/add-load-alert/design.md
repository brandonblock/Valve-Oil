## Context

QIDI's external spool load (flow 6) runs `EXT_HEAT`, then `EXT_BITE` (Plus 5 builds) and `EXT_LOAD`, which fail and retry every few seconds until the toolhead sensor (`filament_switch_sensor filament_switch_sensor`) sees filament. Valve Oil UI and the VO screen already treat that step with the sensor clear as waiting for filament. Every supported printer has `[output_pin beeper]` with `pwm: false`. QIDI's `M300` ignores its frequency, so the beeper is taken to be a fixed-pitch buzzer. The Max 4, Plus 5, and Smart 5 have QIDI's `neopixel RGB`, which `VO_LIGHT_EFFECT` drives through `NEOPIXEL_MODE` and `NEOPIXEL_ENABLE`.

## Goals / Non-Goals

**Goals:** tell the operator when to push filament in and when to let go, with a choice of sounds, without touching QIDI's flow or any motor.

**Non-Goals:** sound in the browser; music on a stepper motor (it needs a trace of what QIDI's bite step does with the extruder and a hardware trial); changing QIDI's beeper configuration.

## Decisions

- **Watch, don't hook.** A reactor timer reads the sensor every second and, only while it reads empty, `multi_color_controller.task.current_step`. A wait counts once it has lasted 1 s, so filament pushed in as heating ends gets no call. The timer runs every 0.2 s during a wait and every 0.1 s while notes are pending.
- **Beeper changes through output_pin's own scheduling.** The MCU takes one queued change per digital output, and Klipper's host sends the next only after the previous has fired. A change that arrives after its time shuts Klipper down with `Timer too close`. Klipper 0.14's `GCodeRequestQueue.send_async_request` and QIDI's older `_set_pin` both keep changes in order with `SET_PIN`'s and at least 100 ms apart. So every note and gap in a tune is at least 100 ms, each change is scheduled at least 0.25 s ahead, and none is sent more than 0.5 s ahead, which lets a call stop within about half a second of the sensor seeing filament. A host stall moves the rest of the tune later as a whole.
- **Call and answer.** Each tune is a call, played while waiting, and an answer, played when the filament goes in. Filament that goes in and comes back out gets its next call 20 s after the answer, not at once.
- **Light through G-code.** The light commands run from a reactor callback with `gcode.run_script`. The wait light disables QIDI's status light and runs breathe mode, the answer runs solid green, and restoring runs `VO_LIGHT_EFFECT` with no parameters, which reapplies the operator's saved effect, including QIDI's status light. The macro's variables are never changed.
- **Settings.** `vo_load_alert_tune` is a quoted string, so Valve Oil UI gains a choice kind of setting, saved quoted like the bed mesh profile. A UI test checks its tunes against the module's table.

## Risks / Trade-offs

- The beeper's loudness and how 100 ms notes sound are untested on hardware.
- A tune can't stop mid-note. Changes already sent (up to 0.5 s) still play.
- Firmware without `multi_color_controller` (Max 4 before 01.01.07.01) gets no alert. `VO_LOAD_ALERT_TEST` still plays.
