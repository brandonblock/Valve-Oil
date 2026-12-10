## 1. Klipper module

- [x] 1.1 `vo_load_alert`: watch QIDI's external load and the toolhead sensor, play calls, reminders, and the answer through `output_pin`'s scheduling on Klipper 0.14 and QIDI's Klipper.
- [x] 1.2 Wait and answer light through `NEOPIXEL_MODE`, restored with `VO_LIGHT_EFFECT`.
- [x] 1.3 `VO_LOAD_ALERT_TEST`.
- [x] 1.4 Tests: timing safety (order, 100 ms, lead, horizon), reminders, cut-short calls, stop without filament, re-insertion, settings off, no light, QIDI's older `output_pin`, host stalls, the test command.

## 2. Valve Oil UI and docs

- [x] 2.1 A choice kind of setting with a Play button, the Alerts group, and translations.
- [x] 2.2 `docs/qidi-box.md` Load alert, `docs/settings.md` rows.

## 3. Hardware

- [ ] 3.1 On a printer, play each tune with `VO_LOAD_ALERT_TEST` and check loudness and the 100 ms notes.
- [ ] 3.2 Run an external spool load: the call when the wait starts, the answer and the green light when filament goes in, the light back afterwards.
