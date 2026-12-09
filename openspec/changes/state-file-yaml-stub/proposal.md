# Proposal

## Why

`state-file-as-json` made `config/vo_state.json` the installed state's record and kept a full copy of it in `config/vo_state.yaml`, so releases before 26.12.06.1 read it. The copy has a cost beyond the second write. An earlier bundle's install or uninstall run by hand reads the copy as its own and acts on a state newer than it knows. An earlier uninstall then removes only the copy, and a printer whose admission or enrollment records outlive it looks installed without a ledger to that bundle's next run. A small stub in `config/vo_state.yaml` that names the record, with a schema version earlier releases reject, makes their install and uninstall refuse cleanly instead.

## Precondition

Ship this only after a release with `state-file-as-json` has been out long enough that its rollback path has been seen in the field. That means failed updates rolled back, `restore.sh` run from backups made on both sides of it, and downgrades by hand, with support reports or printer tests showing the state read correctly after each. Until then a full copy is the safer state for every earlier release.

## What Changes

- `config/vo_state.yaml` holds `{"schema_version": 2, "record_file": "config/vo_state.json"}` in place of a full copy. Releases before 26.12.06.1 refuse it as an unknown schema version, and 26.12.06.1 on follow it to the record (the format `state-file-as-json` fixed).
- An install started by the update check or firmware update of a release before 26.12.06.1, which sets `VO_INSTALLER_LOCK_HELD` (or its earlier name) without `VO_STATE_POINTER_READER`, keeps the full copy for that run, since that release reads the state again after the install. The next write by this release replaces it with the stub.
- Writes that replace a full copy with the stub write the record first, then the stub, so a stop between them leaves the earlier state counting. Uninstall puts a full copy back before it removes the record, so an uninstall stopped part way still has a state to finish.
- Every reader keeps reading a full YAML copy, from an earlier release's write after a downgrade or from an earlier backup, for as long as Valve Oil exists. The stub is never removed while Valve Oil is installed.
- `scripts/check_release_manifest_loads.py` checks that releases before 26.12.06.1 refuse the stub at install and uninstall and read the full copy an earlier-release parent gets, and that releases from 26.12.06.1 on read the record through the stub.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `installer-lifecycle`: the installed state's YAML copy becomes a stub naming the record, except for the run an earlier release's updater started.

## Impact

- `installer/runtime/state_file.py` (stub writes and the write order), `uninstall.py` (full copy before removal), and the parent detection beside `earlier_names.EARLIER_PARENT`.
- `scripts/check_release_manifest_loads.py`, tests under `installer/tests/lifecycle/`, `docs/troubleshooting.md` if the Printer details block needs to change, `CHANGELOG.md`.
- Depends on `state-file-as-json`.
