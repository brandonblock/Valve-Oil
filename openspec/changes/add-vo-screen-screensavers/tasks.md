# Tasks

## 1. The setting

- [x] 1.1 `vo_screen.screensaver` in the VO screen's prefs and VO UI's `vo-screen-settings.ts`, with Settings → Touchscreen's choice and its en, es, and ru text; verify with the `ui` and `vo-screen` tests and the i18n check.
- [x] 1.2 The VO screen's Settings → Screen row and screensaver page with drawings of each, and the icon beside the name; verify with fixtures `settings-screen` and `settings-screensaver` against mockups `settings-screen-saver` and `screensaver-picker`.

## 2. The screensavers

- [x] 2.1 The drift, and Clock drifting; verify with the drift test and fixture `saver-clock`.
- [x] 2.2 Logo, Gallery, Spools, Stats, and Rain; verify with fixtures `saver-*` against mockups `saver-*`.
- [x] 2.3 Gallery's pictures from timelapse frames, else thumbnails; verify with the timelapse matching and JPEG decoding test.
- [x] 2.4 Off turns the backlight off and waking restores it; verify with the backlight test.
- [x] 2.5 The data read on sleeping and on the screensaver page, and frames timed by each screensaver's interval; verify with the redraw test's frame limits and the exactness of every frame redrawn in part.
- [x] 2.6 Rebuild the committed `vo-services`; verify with the `rust` check.

## 3. Records and hardware

- [x] 3.1 Docs (`docs/vo-screen.md`, `docs/settings.md`) and the changelog; verify with `scripts/check_changed.py`.
- [ ] 3.2 On one test printer that no other session is using, with each screensaver showing for 10 minutes: the VO screen's CPU stays within 1% of a core, Off turns the backlight off and a touch brings it back, and the Gallery shows a timelapse frame for a print that has one.
