# Proposal

## Why

Valve Oil's installed state, `config/vo_state.yaml`, is about 100 KB of YAML, and the printers read it with the installer's vendored pure-Python PyYAML because their system Python has none. One parse takes 3.0 to 3.2 s on the Cortex-A35 and a dump about 2 s, where JSON takes about 5 ms. The hourly update check parses it four times (five on an enrolled idle printer), about 16 s of its 20.7 s of CPU, much of it while it holds the installer lock, during which an enrolled printer refuses print starts. Each update parses it six times and dumps it twice, about 23 s.

Releases already on printers read `config/vo_state.yaml` themselves. An earlier release's update check reads it again after it ran the new installer, and an earlier bundle's install, uninstall, and restore can be run by hand. The move to JSON has to leave them a state they read correctly.

## What Changes

- The installed state's record is `config/vo_state.json`, indented JSON in UTF-8. `installer/package.yaml` `state.record_file` names it.
- Every write puts the same text in `config/vo_state.yaml` first, then in `config/vo_state.json`. JSON is YAML, so earlier releases read it. The writer refuses what their parser wouldn't read back the same, fractional numbers and keys longer than it reads, and escapes the characters it refuses or changes.
- `config/vo_state.yaml` decides. Without it there is no installed state, as earlier releases' uninstall removes only it. Where the two differ it counts, as an earlier release wrote it after a downgrade, or a run stopped between the two writes. A pointer to the record in it (what the follow-up change `state-file-yaml-stub` writes) is followed. The same rule reads backups, snapshots, and the config carried across a QIDI firmware update.
- Each run parses the state once while neither file changes, and a write that changes nothing writes neither file (nor the system ledger's copy).
- Uninstall removes both files, and a record left without its copy by an earlier release is removed by the next install or uninstall.
- The printer details in support links and the "Printer details" block in `docs/troubleshooting.md` read the state of every release, JSON or YAML.
- An update check or firmware update that starts an install tells it that it reads a pointer, so the follow-up change can tell its earlier-release parents apart.
- `scripts/check_release_manifest_loads.py` also reads a state this checkout writes with each published release's own code, by the name its own package description gives and by the new one.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `installer-lifecycle`: a new requirement for the installed state's files, and "An earlier release's updater can read a newer release's package description" also covers the installed state.

## Impact

- `installer/runtime/state_file.py` (format, read rule, per-run parse, unchanged-write skip) and every reader of the state: `runner.py`, `uninstall.py`, `auto_update.py`, `update_check.py`, `install_flow.py`, `board_firmware.py`, `legacy_manual_install.py`, `system_optimizations.py`, `rollback.py`, `restore_helper.py`, `config_carry.py`, `path_safety.py`, `preflight.py`, `earlier_names.py`, `firmware_update.py`.
- `installer/package.yaml` `state.record_file`.
- `docs/troubleshooting.md` (Printer details block), `docs/under-the-hood.md`, `CHANGELOG.md` under 26.12.06.1.
- `scripts/check_release_manifest_loads.py`, `scripts/check_changed.py`, `scripts/smoke_test_installer_bundle.py`, `ui/dev/fake/files.mjs`, and tests under `installer/tests/`.
- No new dependency. The state file grows about 10% (JSON's brackets on their own lines).
