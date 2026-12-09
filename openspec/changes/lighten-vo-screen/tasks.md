# Tasks

## 1. Settings' screensaver pictures

- [x] 1.1 Draw Settings' screensaver pictures after the tap's frame, one a pass and never in a pass that takes a touch, only the chosen one's row on Settings → Screen, every offered one on their page, as the screensavers looked when Settings opened, and only those whose recorded frame changed; drop them when Settings is left; verify with unit tests for the tap's pass, one drawing a pass, and only Stats remade when the totals change.
- [x] 1.2 Scale the pictures down in integers straight from the drawing (`Image::shrunk`); verify a unit test that it gives `Image::resized`'s pixels for both sizes and odd ones, and that every fixture renders the same as before, the screensaver page and the moving screensavers also at seven later times from half a second to three days on.

## 2. Screensavers

- [x] 2.1 Keep each Spools spool's still face as a picture placed by whole pixels (`Canvas::still`), drop the pictures when the screen wakes or Settings is left; verify the redraw tests and the renders in 1.2.
- [x] 2.2 Drop the moving screensavers' wakeups between the once-a-second frames, and read the Box count without deriving the whole Box.
- [x] 2.3 Hold the Gallery's pictures for the print showing and the next, and Settings' picture while it shows, dropped when the screen wakes; decode timelapse frames scaled by libjpeg-turbo straight into the canvas's byte order; verify a unit test of what's held, and compare the scaled decode with a whole one on the Smart 5's timelapse pictures (`photo_decode_against_a_whole_decode`).

## 3. Home and status

- [x] 3.1 Keep thumbnails and metadata for the job's file and the last print's only; verify with a unit test over 20 files.
- [x] 3.2 Ask again for a file's refused metadata only after a minute, when Moonraker says it changed, when the job's file changes, or on reconnecting; verify with a unit test.
- [x] 3.3 Move status updates into the state (`merge_fields_owned` in `vo-moonraker`, checked against `merge_fields` in its tests), pass on only the notifications the app acts on, subscribe to `gcode_move`, `virtual_sdcard`, and `display_status` by field, and draw a frame for an identity answer only when it changed.
- [x] 3.4 Stop asking for Valve Oil's status for Settings after the sleep time without a touch and ask at the next touch; verify with a unit test.

## 4. Frames

- [x] 4.1 Keep the text caches in two generations, and the damage tallies, the coverage buffer, and the turned panel's copy lines between frames; compare the icon without copying it; warm each screen once; write each log line in one piece.

## 5. Measuring

- [x] 5.1 Let `bench/print_relay.py` pass Klipper's status through and stand in a screensaver choice, and `bench/measure.sh` take `SAVER`.
- [x] 5.2 Measure the build before and after on an idle Smart 5: Home, standby with each screensaver, Settings taps, and the Gallery's memory; record them in design.md.
- [x] 5.3 Rebuild the printers' program with `python3 scripts/build_vo_services.py --install`.
- [x] 5.4 Run `python3 scripts/check_changed.py` with `.venv-thr`.

## 6. On a Max 4 (for the operator)

- [ ] 6.1 With Spools chosen and sleep at 1 minute on a Max 4 with a Box, read the VO screen's CPU from `/proc/<pid>/stat` over 120 s asleep, three times, before and after this build.
- [ ] 6.2 With Gallery chosen and timelapse pictures from recent 1080p prints, read `VmRSS` and `VmHWM` before sleep, 30 s into standby, and after waking, before and after this build.
- [ ] 6.3 During a print, leave Settings → Screen open with sleep at 5 minutes and count the VO screen's requests to the status service (`ss -Htan state time-wait '( dport = :7133 )'`, sampled each minute) for 10 minutes: about 6 a minute for the first 5 minutes, none after, and one at the next touch.
