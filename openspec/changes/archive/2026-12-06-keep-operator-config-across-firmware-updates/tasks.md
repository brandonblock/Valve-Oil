# Tasks

## 1. Config merge

- [x] 1.1 Add `installer/runtime/config_carry.py` with a parser that reads a Klipper/Moonraker config file the way Klipper's configfile does (sections merged when repeated, lower-case option names, continuation lines, inline `#`/`;` comments), keeping each option's lines and positions. Verify with a test that every stock `printer.cfg`, `moonraker.conf` and `klipper-macros-qd/*.cfg` of every printer in `installer/stock/` parses to the same sections and values as `configparser.RawConfigParser(strict=False, inline_comment_prefixes=('#', ';'))`.
- [x] 1.2 Compute the operator's changes between a stock file and the replaced file: added sections, added or changed options, and removed sections or options the new file still has. Exclude Valve Oil's values (`patches.set_options` desired values in every variant, plus `patch_ledger` desired values from the backed-up `vo_state.yaml`), `install.ensure_lines` and earlier-name include lines, `patches.delete_sections` removals, options Klipper's SAVE_CONFIG commented out of the body, and `crowsnest.conf`'s `device`. Verify with a test that a Max 4 config as Valve Oil's install leaves it shows no operator changes.
- [x] 1.3 Apply the changes to the new firmware's file text: replace the option's lines where the new file sets it, add it after the section's last option where it doesn't, append added sections after the body under one marker comment, leave `printer.cfg`'s SAVE_CONFIG block alone, and report options in sections the new file lacks. Verify with a test that carries a changed Max 4 01.01.07.01 config onto 01.01.07.02's stock config. Klipper's parser must read the operator's values, and the rest of `printer.cfg` must be 01.01.07.02's.

## 2. The carry in the firmware update

- [x] 2.1 Carry from the config backup the update records (`config_backup`), taking the regular files `preinst` deletes (all of `klipper-macros-qd`, other files whose name isn't on its keep list) and leaving out links. Verify that the Max 4 test carries the operator's own files, sections and options from a backup taken after Valve Oil's install, and that a release with no stock config for the replaced firmware carries nothing and says so.
- [x] 2.2 Classify each backed-up file per design.md's table and run the carry in `_restore_calibration`, before `saved_calibration.restore`. Verify that the Max 4 test brings back the operator's macro file, Shake&Tune's and Valve Oil's results, `[skew_correction]` with its `skew_correction default` profile in the SAVE_CONFIG block, `[input_shaper]` damping ratios, `max_velocity`, `moonraker.conf`'s `[spoolman]` and an edited QIDI macro variable, and leaves out Klipper's dated backup and `crowsnest.conf`'s device.
- [x] 2.3 Put the carry's summary first in `calibration_result`, with the backup's path when something isn't carried. Verify that the firmware flow tests' result names the carried file and section, through a power loss at every step too.
- [x] 2.4 Check that the following install for the new firmware keeps a carried operator `max_velocity` and applies Valve Oil's value where the operator hadn't changed one. Verify in the Max 4 test.

## 3. Guarantees and docs

- [x] 3.1 Add a test that every firmware a release can update from has a stock config snapshot under `installer/stock/`, which the bundle ships.
- [x] 3.2 Document what a firmware update keeps and what it reports in `docs/install.md`, and add a `CHANGELOG.md` line under the unreleased version.
- [x] 3.3 Run `.venv-thr/bin/python scripts/check_changed.py`. It must pass.
