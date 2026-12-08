## 1. Both UIs

- [x] 1.1 `shownButtons` in VO UI and `shown_buttons` on the VO screen, with Eject on the VO screen, and the Box card and Box tab showing only those buttons; verify with the `ui` and `vo-screen` tests.
- [x] 1.2 `externalIdle` in VO UI and `external_idle` on the VO screen, with the external spool drawn empty and its filament dimmed while not loaded; verify with the `ui` and `vo-screen` tests and fixtures `box` and `box-external`.

## 2. The VO screen

- [x] 2.1 Home: the Preheat or Cool down tile, the Loaded card's buttons, and the fans strip with drying; verify with fixtures `home-ready` and `home-heating` against mockup `home`.
- [x] 2.2 Preheat, from VO UI's presets, with − and + for each heater and the auxiliary fan; verify with tests that an unchanged preset sends VO UI's G-code and fixture `preheat` against its mockup.
- [x] 2.3 Write tag on the filament page and its card; verify with tests of what it sends and fixtures `box-tag-write` and `box-tag-failed` against mockup `tag-write`.
- [x] 2.4 Files' tabs, back button, and folder list; verify with tests and fixtures `files-list`, `files-folders`, and `files-in-folder` against their mockups.
- [x] 2.5 Rebuild the committed `vo-services`; verify with the `rust` check.

## 3. Records

- [x] 3.1 The mockups in `ui/dev/vo-screen/` and the changelog's unreleased VO screen entry; verify with `scripts/check_changed.py`.
