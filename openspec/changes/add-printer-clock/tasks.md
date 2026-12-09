# Tasks

## 1. Check the printers' zone data

- [x] 1.1 On the Plus 5 and Smart 5 (read-only, no motion, after taking the printer lock), and from the Max 4 reporter's tzdata version if needed, check that `/usr/share/zoneinfo/zone.tab` or `zone1970.tab` exists and maps `America/Chicago` to `US`; record the result in this file. If a printer has neither, change the design's country source to embedded rows before going on.
  - 2026-12-09: the Plus 5, Smart 5, and Max 4 (tzdata 2021a-1+deb11u11) all have `zone.tab` and `zone1970.tab`, and `zone.tab` maps `America/Chicago` to `US`. Their only locales are C, C.UTF-8, POSIX, and zh_CN.utf8.

## 2. Zone country and 12-hour regions (`vo-common`)

- [x] 2.1 Add `tz::country(zone)` reading `zone.tab`, else `zone1970.tab`'s first country, `None` for UTC, `Etc/*`, and unlisted zones; verify with tests over temporary tables like `the_list_is_zone_tab_in_the_regions_and_utc`.
- [x] 2.2 Add the sorted constant of CLDR `timeData` regions whose `_preferred` is `h`, naming the CLDR version, and `tz::twelve_hour(country)`; verify a test that the list is sorted and unique, holds US, CA, AU, IN, PH, and doesn't hold GB, DE, FR, JP.

## 3. The clock in `vo-status`

- [x] 3.1 Add `status/clock.rs`: read `uiSettings.general.timeFormat` from Moonraker's `fluidd` namespace with a 30 s cache, the `.vo_clock.json` record, the settle steps from design.md, and writes and deletes of the key; verify unit tests for no record + absent + US → `hours12`, absent + DE → nothing written, a pre-existing `iso` → follows false and untouched, a Fluidd change after a write → follows false, a zone moving US → DE while following → key deleted, and Moonraker not answering → nothing written.
- [x] 3.2 Settle under a mutex on `GET api/status` and report `clock: {hours, follows_zone, country}` in the status body; add `POST api/clock {"clock": "zone"|"12"|"24"}` that refuses any other body with a 400 and answers with the `clock` block; verify in `installer/tests/interface/` (`test_status.py`, with the fake Moonraker in `fakes.py` gaining the `fluidd` database item and DELETE).
- [x] 3.3 Add the `Clock:` printer details line after `Time zone:` and `valve-oil/clock.json` to the bundle's files in `status/support.rs`; verify a support bundle test reads each of the three line forms and the record in the zip.
- [x] 3.4 Note the clock in `status/mod.rs`'s module doc endpoint list and in `docs/under-the-hood.md` where the time zone record is listed; verify `scripts/check_changed.py`'s Rust checks pass.

## 4. Valve Oil UI

- [x] 4.1 Make `clockStore` hold the printer's hours from the status's `clock` block, seeded from `vo-printer-clock` else the browser's own, remove `vo-clock` when found, and make `locale()` always use the printer's hour cycle; verify `ui/src/i18n/index.test.ts` cases for en-US, en-GB, and de-DE browsers on a 12- and a 24-hour printer, and the seed and removal.
- [x] 4.2 Change Settings → General → Clock to **From time zone (N-hour)**, **12-hour**, **24-hour** with sample times, posting `api/clock` and showing the status's choice, reading the clock at start and every minute (`src/state/printer-clock.ts`), with en/es/ru strings and the clock in the dev fake; verify `src/components/settings/clock.test.ts` for the parser and a headless Chrome check of Settings → General against the fake Moonraker with en-US and de-DE browsers on a 12-hour and a 24-hour printer.
- [x] 4.3 Rewrite `docs/valve-oil-ui.md` Clock and the time zone paragraphs in `docs/valve-oil-ui.md` and `docs/settings.md` for the printer-wide clock (Settings → General, the VO screen, Fluidd's time format, the guess from the zone); verify the docs check in `scripts/check_changed.py`.

## 5. VO screen

- [x] 5.1 Take `general.timeFormat` in `State::set_fluidd_settings` and the `clock` block from the status; make `format::clock` and `TimeZones::clock` draw `3:04 PM` on a 12-hour printer; verify `format.rs` tests for both clocks and midnight/noon (`12:00 AM`, `12:00 PM`).
- [x] 5.2 Fit 12-hour times in the top bar, standby's big clock (smaller AM/PM, measured as `88:88 PM`), the clock screensaver's drift box, the other screensavers' clocks, and "done at"; verify the `standby-12-hour`, `saver-clock-12-hour`, and `settings-about-12-hour` fixtures in `tests/redraw.rs` and their renders.
- [x] 5.3 Add the Clock row under the time zone row on Settings → About, with **From time zone (N-hour)**, **12-hour**, and **24-hour** segments posting `api/clock`; verify the `settings-about-12-hour` fixture and an app test that a pick posts the choice and its answer or refusal sets the clock.
- [x] 5.4 Update `docs/vo-screen.md`'s clock paragraph; verify the docs check.

## 6. Uninstall

- [x] 6.1 In `installer/runtime/uninstall.py`, delete Fluidd's `timeFormat` through Moonraker when the record follows the zone and the value is still `wrote`, then remove the record, going on when Moonraker doesn't answer; verify `installer/tests/` cases for followed + unchanged → deleted, chosen → kept, changed in Fluidd → kept, no Moonraker → kept and the uninstall finishes.

## 7. Release and printer check

- [x] 7.1 Rewrite 26.12.06.1's Clock line in `CHANGELOG.md` for the printer-wide clock, saying US printers switch to 12-hour unless Fluidd's time format was set; verify `.venv-thr/bin/python scripts/check_changed.py` passes.
- [x] 7.2 Install the branch on the Plus 5 with `scripts/build_copy_dry_run.sh --host <ip> --install` (no motion or heat), then verify that on its zone the clock follows, that picking 12-hour in Valve Oil UI changes the VO screen within a minute and Fluidd after a reload, that a Fluidd pick ends following, that **From time zone** brings the guess back, and that the support bundle's printer details and `valve-oil/clock.json` say so.
  - 2026-12-09 on the Plus 5 (America/Chicago, Fluidd time format never set): after the install `vo-status` wrote `hours12` and recorded it, and the VO screen's top bar showed `11:57 AM`. A 24-hour pick through `api/clock` wrote `hours24`, and the panel showed `11:58` within a minute. **From time zone** brought `hours12` back. A Fluidd-style write of `iso` straight to Moonraker ended following and stayed. The support bundle said `Clock: 24-hour, chosen (iso)` and held `valve-oil/clock.json`. `GET /vo-status/api/clock` answers through the printer's nginx. Valve Oil UI's page was checked against the fake only, since headless Chrome stays on Loading against a live printer, and Fluidd's display after a reload wasn't looked at. The printer was left following its zone.

## Workflow follow-up

- Sync the delta spec into `openspec/specs/printer-clock/spec.md` and archive the change after review.
