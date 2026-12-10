# Proposal

## Why

A restore by a release before 26.12.06.1 put the backup's installed state back, with its record of the host files, while the host files stayed as a later build left them (`restore-across-releases` stops this from happening again). On printers it already happened to, the record holds an earlier build's hash for each host file that changed between the two builds. Every install since reports each one as "modified after install and was preserved" and skips it, so updates to those files never apply, and uninstall leaves them behind, or leaves QIDI's files patched. On the Smart 5 on 2026-12-09 that was 14 files, among them the launcher for Valve Oil's Klipper, unit files and drop-ins, Moonraker's fixes module, QIDI's Fluidd nginx site, and QIDI's Moonraker `file_manager.py`.

## What Changes

- When an install, update, or automatic-update check finds a host file its record doesn't describe, and the file is byte for byte what some Valve Oil build wrote there over the original the record keeps, the file is Valve Oil's. The run records it as it is and replaces it with its own build's file as for any unchanged file, keeps the record of QIDI's original for uninstall, and prints one line naming the file.
- A file that matches no Valve Oil build is the operator's and is preserved and reported, as before.
- The known builds are the installing build itself, a fixed list of the files each release and dev build from 26.11.22.3 up to the merge of #610 created, and the record copy kept in `printer_data`. The list never grows, since from #610 on a restore keeps the record of the host files, so only a restore by an earlier build leaves one stale.
- A dry run says which records it would repair.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `installer-lifecycle`: an install repairs a host record that holds another Valve Oil build's hash.

## Impact

- `installer/runtime/system_optimizations.py`, `installer/runtime/host_file_versions.py`, `installer/runtime/host_file_versions.txt`.
- `installer/tests/lifecycle/test_failed_run_one_release.py`.
- `CHANGELOG.md`.
