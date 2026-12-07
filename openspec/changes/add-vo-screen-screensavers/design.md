# Design

## Context

- The VO screen draws a frame only when what it shows changes, and redraws only the areas that changed (`ui/damage.rs`): an area grows until every step touching it is inside it. Standby drew once a minute.
- The spec allows the VO screen 1% of a core while the printer is idle, and a screensaver runs while idle.
- The VO screen's brightness and sleep time live in Moonraker's database under `valve_oil_ui` `vo_screen`, read by both UIs.
- moonraker-timelapse saves a picture of a timelapse's last frame beside the video (`timelapse_<file>_<date>.jpg`, its default `previewimage`), in Moonraker's `timelapse` root. `vo-services` already links a JPEG library for the remote screen.

## Goals / Non-Goals

**Goals:**
- No part of any screensaver but Off stays in one place for more than a few minutes.
- Moving screensavers stay inside the idle CPU budget.
- Every frame is a function of the state and the time, so fixtures and tests can draw any moment.

**Non-Goals:**
- Dimming the backlight under the screensaver, or a schedule.
- Screensavers during a print.

## Decisions

**The setting** is `vo_screen.screensaver`: `off`, `clock`, `logo`, `gallery`, `spools`, `stats`, or `rain`, default `clock`. An unknown value reads as `clock` in both UIs.

**The drift.** Every still screensaver is offset by `drift(now, ax, ay)`. That's a triangle wave over 47 minutes on x and 29 on y, sampled once a minute, so it steps a few pixels each minute and its path visits every pair of its places. Each screensaver gives the room it has. Clock's column wanders the whole screen. Gallery swaps the picture's side each print and jitters each print's place. Spools swaps its Box rows and Stats swaps its numbers' order and layout every 4 minutes. Rain's label moves to the next corner every 5 minutes.

**Moving ones and their cost.** Each says its frame interval (`saver::interval`). The app wakes at the next frame and draws only the change.
- Logo runs at 10 fps and redraws about 30,000 px a frame.
- Spools turns at 2 fps. The turning hub sits under each spool's rings, so each spool redraws, about 100,000 px a frame.
- Rain runs at 6 fps. It writes each line where it stays, as terminal rain does, and fades in steps (the newest line, two near it, the body, and the last two), so a frame changes only the lines that cross a step. Its lines are 24 px apart so each line's area doesn't take in its neighbours, and a frame redraws about 60,000 px.
- Gallery's line toward the next print redraws once a second.
The redraw test holds these to limits, and the hardware pass checks the idle budget on a printer.

**Data.**
- When the screen sleeps, or Settings → Screen or the screensaver page opens, the app reads `server.history.list` (40 newest, for up to 12 finished prints), `server.history.totals`, the first job, and the last 8 days' jobs. It reads at most once each 10 minutes.
- Pictures are decoded on a thread, one after another. A print's picture is the newest `timelapse_<file>_*.jpg` in the timelapse root written from its end to 3 hours after, fitted inside 440 by 330. Without one, it's the slicer thumbnail at 340 px.
- Rain reads 48 KB from the middle of the last print's file and keeps its moves, feature and layer comments, and fan and acceleration lines, each cut at a whole word to 24 characters.
- Filament is shown as length (Moonraker records millimetres), so Stats shows km rather than an estimated weight.

**Off** sets the backlight to 0 while it shows and back to the operator's brightness on waking.

**The screensaver page** draws each screensaver offscreen at full size and scales it down, once when Settings → Screen or the page opens and once more after new data (batched over 300 ms). Spools is offered only with a Box.

## Risks / Trade-offs

- **CPU on the printer.** The pixel counts are measured here, but time per pixel on the printers' CPUs isn't. The hardware pass measures each moving screensaver against the 1% idle budget, and frame rates are the knob if one is over.
- **A timelapse picture of another print of the same file** written within 3 hours of this one's end could be taken for this one's. The newest within the window wins, which is the latest print's.
