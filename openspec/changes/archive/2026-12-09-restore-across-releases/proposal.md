# Proposal

## Why

`restore.sh` puts back a backup's configuration folder and the QIDI Klipper source it holds. It leaves Valve Oil's Klipper, the Valve Oil modules in QIDI's Klipper, and the host files as the installed release left them. Every install and update makes a backup of the configuration it is about to change, so the newest backup after an update holds the earlier release's configuration. On 2026-12-09 a Smart 5 updated from 26.12.03.2 to a 26.12.06.1 build restored the backup that update made, and two things went wrong.

- Klipper stopped on `Section 'vo_box_dry_guard' is not a valid config section`. The configuration was 26.12.03.2's, and Valve Oil's Klipper was the newer build's, which no longer has that module. It stayed down until Valve Oil was installed again.
- The restored installed state recorded 26.12.03.2's host files. Every later install reported the newer launcher for Valve Oil's Klipper, and 13 other host files that had changed, as "modified after install and was preserved", so it never replaced them. Uninstall then left them behind as well, with QIDI's Fluidd nginx site still serving Valve Oil's Fluidd and QIDI's Moonraker `file_manager.py` still patched.

## What Changes

- A restore keeps the installed state's record of the host's Valve Oil changes, or the copy kept beside it in `printer_data` when there is no installed state, in place of the record the backup holds. The host files are not restored, so the record that describes them stays. A restore that finishes an earlier run's recovery, with the recovery sentinel present, still puts the backup back exactly, so the sentinel can be cleared against it.
- On a printer with Valve Oil installed, when the backup holds the configuration of a different Valve Oil release or build than the one installed, the restore installs the installed release over it afterwards, as an update would. The configuration, Valve Oil's Klipper and modules, and the host files are then one release, Klipper starts, and the operator's own settings from the backup stay. A backup of the installed release's configuration is put back as it is, with no install after it.
- `docs/troubleshooting.md` says what a restore of a backup from another release does.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `installer-lifecycle`: a restore leaves the printer on one release with a host record that matches the host.

## Impact

- `installer/runtime/restore_helper.py`, `installer/runtime/messages.py`.
- `installer/tests/lifecycle/test_failed_run_one_release.py`.
- `docs/troubleshooting.md`, `CHANGELOG.md`.
