## Context

Klipper's `idle_timeout` reports Printing at the first move or command and Ready half a second after the last one finishes. QIDI's `[idle_timeout]` runs its idle G-code, which turns the heaters and part fan off and ends in `M84`, after 43200 s of Ready. QIDI's `PRINT_END` runs `M84` with the bed parked at about half height. Klipper's own restart turns the motors off.

## Goals / Non-Goals

**Goals:** motors and the mainboard fan off soon after the printer stops doing anything, without losing a position something still needs.

**Non-Goals:** turning heaters or fans off sooner; lowering the bed first.

## Decisions

- **A second timer, not a shorter idle timeout.** Shortening `[idle_timeout]` would also turn the heaters off, which operators keep on for hours on purpose (bed soak, a preheated chamber, Box heat with no time). The module keys its own timer to `idle_timeout:ready` and cancels it at `idle_timeout:printing`.
- **Fixed choices.** `vo_motors_off_minutes` is one of Never (0), 5, 10, 30, or 60, so Valve Oil UI and the VO screen show the same buttons. Valve Oil UI's choice setting gains `numeric`, saved unquoted like a number. The module, Valve Oil UI, and the VO screen read any other value as 5, so all three agree on what's in effect. The module reads the setting when idle_timeout reports Ready, so a change applies from the next move or command.
- **A Printer tab on the VO screen.** Its Screen tab has no room left. The tab holds one card, drawn as Screen's Sleep when idle row, and later printer settings can join it.
- **No bed move.** Every print already releases Z with the part on the bed. An unprompted move between prints could start with hands in the printer.
- **`M84` through G-code.** On the Plus 5 and Smart 5 Valve Oil's `M84` also clears QIDI's homed flag, which a direct `stepper_enable` call would leave set.
- **Wait for what idle_timeout can't see.** A Box slot motor's spool roll runs on its own motion queue and QIDI's Box code moves slot motors outside the toolhead, so `idle_timeout` stays Ready through them. `M84` mid-turn would cut the motor partway. The timer retries every 2 s while a command holds the G-code mutex, `manual_probe` is active, `multi_color_controller` has a flow, `box_extras` is in a tool change, `vo_box_spool_roll` is rolling, or a `box_stepper`'s `next_cmd_time` is ahead of its MCU's clock.
- **Skip when there's nothing to do.** No `M84` and no console line when every motor is already off, or when QIDI's idle G-code has run (state Idle).

## Risks / Trade-offs

- An operator who homes and comes back after 5 minutes has to home again.
- Box slot motors turn off with the rest, as at the end of a print.
