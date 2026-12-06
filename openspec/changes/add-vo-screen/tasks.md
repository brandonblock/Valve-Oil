## 1. Panels

- [ ] 1.1 Measure the visible screen area of the Max 4, Plus 5, and Smart 5 and record it, with each framebuffer's size and orientation, in `openspec/observations/qidi-platform.md`; set the smallest touch target in millimetres from the smallest glass.

## 2. Mockups

Each screen is drawn at 800×480 in VO UI's dark theme, shown at each printer's glass size, and built only after the operator approves it. The mockups are the page `ui/dev/vo-screen/` (`npm run dev`, then `/dev/vo-screen/#<screen>`), drawn with VO UI's own stylesheet and components.

- [x] 2.1 The frame: approved 2026-12-06. A navigation rail with the printer's icon at the top; a top bar with the printer's name, a status line, the clock, and Stop, and a progress line along its bottom edge during a print; a screen's sections as tabs in the top bar, the chosen one in the accent color; confirm dialogs that ask in one line.
- [x] 2.2 Home between prints: approved 2026-12-06. Heaters with what each is doing and their last 10 minutes; the last print with the slicer's picture and how it ended; the loaded filament with what's left on the spool when Spoolman is on; the Box strip with drying and humidity.
- [x] 2.3 Files: approved 2026-12-06. A grid of slicer pictures and a list, switched in the corner, with folders, USB as a folder, sorting, and each file's result.
- [x] 2.4 Print setup: approved 2026-12-06. VO UI's print dialog choices: Use QIDI Box with a slot for each filament, the bed mesh, and the polar cooler when attached.
- [x] 2.5 Print start stages: approved 2026-12-06. The start's stages listed, done ones ticked, the current one marked with its detail.
- [x] 2.6 Printing: approved 2026-12-06. The slicer's picture filling up as the print rises, beside the percentage, layer, and time left; labelled tiles for speed, flow, filament used, and fans; heaters with their last 10 minutes, and touching one opens a chart of all of them with their targets.
- [x] 2.7 Tune: approved 2026-12-06. VO UI's Tune controls as − value + rows; Objects shows the plate from above with each object's state and the toolhead, and leaves an object out after a one-line question.
- [x] 2.8 Paused, with continuing from another slot after a runout: approved 2026-12-06.
- [x] 2.9 Finished: approved 2026-12-06. The full picture, print time against the slicer's, filament used, Print again and Done, and the heaters cooling.
- [x] 2.10 Box: approved 2026-12-06. Slots as VO UI draws them, the selected slot's filament and actions, setting a slot's material, brand, and color, and drying or heating.
- [x] 2.11 Control: approved 2026-12-06. Move with X, Y, and Z positions across the top, step sizes mirroring the bed's Top, Up, Down, and Bottom, and homing and motors off along the bottom; temperatures with presets, − and +, and a keypad from touching the target; fans with one auxiliary fan.
- [x] 2.12 Settings: approved 2026-12-06. The screen's brightness, sleep, and app switch, the printer's name and accent (the icon shown only), updates and uninstall, and the network with joining Wi-Fi on an on-screen keyboard.
- [x] 2.13 Klipper stopped: approved 2026-12-06. Klipper's own message, Firmware restart, and Restart Klipper.
- [x] 2.14 Sleep: approved 2026-12-06. A standby screen between prints only, with the printer's name and icon, the clock, and the temperatures.
- [ ] 2.15 Commit the mockup page as the build's reference.

## 3. In VO UI first

Each is its own OpenSpec change, merged before the VO screen offers it.

- [ ] 3.1 VO UI's target − and + step through off, the lowest target, each multiple of the step, and the highest target, so a step never lands off the grid at a limit.
- [ ] 3.2 VO UI shows the print start's stages by name with the current one marked, from what Klipper reports, whichever UI started the print.
- [ ] 3.3 VO UI's Settings sets the VO screen's brightness and how long it waits before standby between prints.

## 4. Build

- [x] 4.1 The VO screen as the `screen` subcommand of `vo-services`, in the `rust/` workspace (`rust/crates/vo-screen/`), with its tests, lints, and interface tests in the `rust` check of `scripts/check_changed.py` and the program rebuilt by `scripts/build_vo_services.py --install`.
- [x] 4.2 Moonraker connection, status, the printer model from what Klipper reports, and drawing only where a frame changed; verify the budget on Home and Printing on a printer before building the other screens.
- [ ] 4.3 Each approved screen, with VO UI's commands, guards, and confirmations; verify with tests that each command matches what VO UI sends.

## 5. Choice and lifecycle

- [ ] 5.1 The choice file, both apps' start checks with QIDI's drop-in restart settings, the `vo-screen.service` unit and fallback, the backlight udev rule, and every stop and start of the touchscreen through one helper, as guarded host patches with uninstall restore; the branch of PR #497 at `fa7092c7` has a working version to start from.
- [ ] 5.2 The switch as an installer operation and a status-service endpoint with `blocked_by`, and in VO UI's Settings with en, es, and ru strings.
- [ ] 5.3 The install prompt, `--use-vo-screen`, and `--keep-stock-screen`, and the docs: a VO screen page defining VO screen, VO UI, and VO remote screen, `docs/settings.md`, and `docs/under-the-hood.md`.

## 6. On the printers

- [ ] 6.1 Measure CPU, memory, tap latency, and start time against the budget on a Max 4, a Plus 5, and a Smart 5, idle and during a print.
- [ ] 6.2 Print from the VO screen on each, including pause, runout, cancel, and a Klipper stop.
- [ ] 6.3 Connect and remove a Box with the VO screen on the touchscreen.
- [ ] 6.4 Switch both ways from the VO screen and from VO UI; reboot, update Valve Oil, let an automatic update run, and apply a QIDI firmware update with each app chosen; confirm the chosen app returns each time and never both run.
- [ ] 6.5 Make the VO screen fail to start and confirm QIDI's app takes the screen and VO UI shows why; uninstall and confirm QIDI's app returns.

## 7. Release

- [ ] 7.1 Bump the package version if needed and add the `CHANGELOG.md` section; run `python3 scripts/check_changed.py` and `openspec validate --all --strict`.

## Workflow follow-up

- Archive this change after release.
