# Tasks

## 1. State file

- [x] 1.1 Write the state as JSON to `config/vo_state.yaml`, then `config/vo_state.json`, refusing floats, over-long keys, and lone surrogates, and escaping the characters PyYAML refuses or folds (`render_state`); verify with a random-text test that every rendered state reads back equal through the vendored PyYAML `safe_load` and `json.loads`.
- [x] 1.2 Read by `choose_state_text` (the copy decides, a pointer names the record), parse JSON first and YAML for an earlier release's copy, and keep one parse per run keyed by both files' stat; verify the read-rule cases (differing files, stop between the writes, pointer with and without a record, record alone) and that three reads in a run open each file once.
- [x] 1.3 Skip the write when both files already hold the text, and the system ledger copy's write when it is unchanged; verify an unchanged write leaves both inodes and mtimes.
- [x] 1.4 Point `installer/package.yaml` `state.record_file` at `config/vo_state.json`.

## 2. Readers and writers

- [x] 2.1 Use `state_present` for every existence check (runner, uninstall, install flow, legacy manual install, update check, board admission's `existing_installation`, system optimizations' recovery and reconcile, auto update's `installed_release` and reconciliation check).
- [x] 2.2 Track and check both files in the install and uninstall rollback journals, disk rollups, path safety, and the uninstall preflight; delete the record before the copy; remove a record left without its copy at install and at an uninstall with nothing to do.
- [x] 2.3 Read backups, snapshots, and the carried config through `choose_state_text` (`_earlier_system_ledgers`, `rollback`, `restore_helper`, `config_carry`), and rewrite both names in the tltg migration's content files.
- [x] 2.4 Compare the chosen state's bytes in `auto_update._installed_state_bytes`, and set `VO_STATE_POINTER_READER=1` for the installs the update check and the firmware update start.
- [x] 2.5 Read the copy in `board_firmware.printer_details` and the docs' Printer details block (JSON, pointer, or the earlier regular expressions); verify both print the same `Valve Oil:` line for this release, an earlier release, a pointer, a record alone, and nothing.

## 3. Earlier releases

- [x] 3.1 Extend `scripts/check_release_manifest_loads.py` to read a state this checkout writes with each release tag's own `installed_release` and `load_installed_state`, by the new and the release's own package description, compared by code point, and run it when `state_file.py` changes; verify it fails when the writer escapes astral characters or stops escaping.
- [x] 3.2 Write the earlier release's state as YAML only in `test_failed_run_one_release` and `test_earlier_names`; verify a failed install or automatic update leaves the YAML copy byte for byte and no record.
- [x] 3.3 Add a power-cut moment between the copy and the record to `test_power_cut_recovery`; verify the next install and uninstall end on stock.
- [x] 3.4 Update the bundle smoke test (both files written alike, both removed) and the UI dev fake's config listing.

## 4. Docs and release

- [x] 4.1 Describe both files in `docs/under-the-hood.md`, and add the operator-facing entry to `CHANGELOG.md` under 26.12.06.1; verify `python3 scripts/check_changed.py` passes with `.venv-thr`.

## 5. Printer tests (idle, no motion)

Coordinate with the other sessions and run inside their lock wrappers. Nothing here moves a printer or runs during a print.

- [ ] 5.1 Before: on a test printer installed with a 26.12.06.1 dev build from before this change, record `wc -c ~/printer_data/config/vo_state.yaml`, enrollment, one state parse with the vendored PyYAML, and five not-enrolled checks (`./auto-update.sh --run --check-only`) each with CPU (`sudo systemd-run --wait --pipe -p CPUAccounting=yes --working-directory=/home/qidi/valve-oil /home/qidi/valve-oil/auto-update.sh --run --check-only`) and the lock hold from a `/proc/locks` poller on the inode of `~/printer_data/.vo_installer.lock` (last minus first stamp).
- [ ] 5.2 Install this change with `scripts/build_copy_dry_run.sh --host <ip> --install`; verify `vo_state.json` and `vo_state.yaml` are byte-identical, mode 0600, and that `yaml.safe_load` of the copy with the bundle's vendored PyYAML equals `json.load` of the record.
- [ ] 5.3 After: repeat 5.1's five checks; pass when the median lock hold and the median CPU each drop by at least 10 s.
- [ ] 5.4 A no-change install (`./install.sh --yes --plain`) three times between 5.1 and 5.2, and three times after 5.2; pass when the median wall time drops by at least 15 s.
- [ ] 5.5 On an enrolled idle printer whose release is current, `stat -c '%i %y'` both state files and `~/printer_data/.vo_system_ledger.json`, run the enrolled check twice with `systemd-run` as above, and `stat` again; pass when the second run changes no inode or mtime.
- [ ] 5.6 Earlier updater: on a printer installed from the 26.12.03.2 release, serve this change's bundle and its `.sha256` from the Mac and run 26.12.03.2's `~/valve-oil/auto-update.sh --run` (enrolled, idle, in the update window) with `VO_AUTO_UPDATE_ARCHIVE_URL` and `VO_AUTO_UPDATE_CHECKSUM_URL` pointing at them; pass when the run ends successfully, `config/vo_auto_update_state.json` records this build's version as installed, the Valve Oil section shows it, and both state files match.
- [ ] 5.7 Rollback: from 5.6, run `./restore.sh` with the backup the update made; pass when `config/` holds 26.12.03.2's YAML state and no `vo_state.json`, and a later install of this change reads it and writes both files.
- [ ] 5.8 Earlier uninstall by hand: with this change installed, run 26.12.03.2's `uninstall.sh` from an unpacked copy of its bundle; pass when it uninstalls, then this change's install treats the printer as having no state and leaves no stray record.
- [ ] 5.9 Uninstall with this change; pass when both state files are gone.
- [ ] 5.10 Run the docs' Printer details block on this change, after 5.8's earlier uninstall, and on 26.12.03.2; pass when each prints the installed version or `Valve Oil: not installed` as expected.
