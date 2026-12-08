## 1. VO UI

- [x] 1.1 The settings' state in `ui/src/state/vo-screen-settings.ts`, reading and writing `vo_screen.brightness` and `vo_screen.sleep_minutes` in the `valve_oil_ui` namespace with their ranges and defaults; verify with `ui` tests that out-of-range values read in range.
- [x] 1.2 Brightness and **Sleep when idle** in **Settings → Touchscreen**, with en, es, and ru strings, and **Reset preferences** leaving `vo_screen`; verify with the typecheck, the translations check, and the fake Moonraker that a change holds across a reload.
- [x] 1.3 Document both in `docs/vo-screen.md` and `docs/settings.md`; verify with `scripts/check_docs.py`.

## 2. The VO screen

- [x] 2.1 The VO screen reads both settings at start and when Moonraker reports a change, applies the brightness to the backlight, and writes the same keys and ranges from its own Settings (add-vo-screen 4.3).
