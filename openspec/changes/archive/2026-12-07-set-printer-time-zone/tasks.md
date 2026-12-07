# Tasks

## 1. Approval

- [x] 1.1 Mock up the VO screen's Time zone row and its region and place page, and VO UI's Settings → General row, in `ui/dev/vo-screen/`; verify with screenshots the user approves.

## 2. The printer's zone

- [x] 2.1 Move `status/tz.rs` to `vo-common`, add reading the printer's zone name and listing the known zones; verify with unit tests over a fake zoneinfo tree.
- [x] 2.2 Status service `GET time-zone` and `POST time-zone`, setting the zone through `AsRoot` and writing `.vo_time_zone.json`; verify with tests of the command line, refusals, and the record keeping `original`.
- [x] 2.3 The update window reads the printer's zone in the status service and `update_window.py`, and `auto-update` and `auto-update.sh --timezone` set the printer's zone as the design says; verify with the existing window tests moved to the printer's zone.

## 3. Install and uninstall

- [x] 3.1 The install step that replaces `ensure_timezone`; verify with host tests for UTC with a browser zone, UTC with a lookup, UTC offline, a non-UTC printer, and an existing record.
- [x] 3.2 Uninstall restores `original` and removes the record; verify with a host test.
- [x] 3.3 The support bundle names the printer's zone and includes the record; verify with the diagnostics test.

## 4. The UIs

- [x] 4.1 VO screen local time from the shared zone code, re-read when `/etc/localtime` changes; verify with a test that a changed link changes `clock`.
- [x] 4.2 VO screen Settings → About Time zone row and page, as approved; verify with fixtures against the mockup.
- [x] 4.3 VO UI Settings → General Time zone row and the Updates screen's line, with en, es, and ru text; verify with `ui` tests and the i18n check.
- [x] 4.4 Rebuild the committed `vo-services`; verify with the `rust` check.

## 5. Records and hardware

- [x] 5.1 Docs (`docs/vo-screen.md`, `docs/valve-oil-ui.md`, the update window section) and the changelog; verify with `scripts/check_changed.py`.
- [x] 5.2 On one test printer that no other session is using: install on UTC sets the zone from the lookup, setting it from VO UI and the VO screen changes the screen's clock within a minute, and uninstall puts UTC back.
