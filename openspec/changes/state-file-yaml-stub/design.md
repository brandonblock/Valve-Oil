# Design

## Context

See proposal.md for why, and `state-file-as-json` (its design.md and `installer/runtime/state_file.py`) for what this builds on:
- `config/vo_state.json` is the record, and `config/vo_state.yaml` a full copy written first with the same JSON text.
- `choose_state_text` lets the copy decide. No copy means no state. A copy equal to the record, or a pointer `{"schema_version": 2, "record_file": "config/vo_state.json"}`, means the record. Any other copy counts as written last.
- `VO_STATE_POINTER_READER=1` is set by 26.12.06.1's update check and firmware update for the install they start.

Releases before 26.12.06.1 parse the copy with `yaml.safe_load` and refuse a `schema_version` other than 1 (`state_file.parse_installed_state`). Their install turns that into `PreviousPackageValidationError` and their uninstall into `InstalledPackageValidationError`, before backup or writes.

## Goals / Non-Goals

**Goals:**
- An earlier release's install or uninstall run by hand refuses instead of acting on a state it doesn't know, or on none.
- An earlier release's update check that installs this release still reads the state it expects when the install ends.

**Non-Goals:**
- Retiring the YAML fallback. Readers parse a full YAML copy forever, since an earlier release can still be downgraded to and backups made by one are still restored.
- Removing the stub. It stays while Valve Oil is installed, and uninstall removes it with the record.

## Decisions

### The stub

`render_pointer()` is the exact JSON `state-file-as-json` reads as a pointer, `{"schema_version": 2, "record_file": "config/vo_state.json"}` plus a newline, at mode 0600. Nothing else goes in it, so no earlier release reads anything from it but the refusal. Its `schema_version` is the refusal, not a new state format, and the record keeps schema_version 1.

### Who gets a full copy

`write_installed_state` writes the stub unless the run's parent is an earlier release. The parent test sits beside `earlier_names.EARLIER_PARENT` and is set once from the environment as it is: `VO_INSTALLER_LOCK_HELD` or `TLTG_OPTIMIZED_INSTALLER_LOCK_HELD` is `1` and `VO_STATE_POINTER_READER` is not set. Then the run writes a full copy, as `state-file-as-json` does, because that parent reads the state again with its own code after the install (`installed_release`, `record_installed_build`, `_installed_state_bytes`). Any later write by this release, an install, a reconcile, or a firmware carry, writes the stub. The reconcile's unchanged-write skip compares against what it would write, so the first reconcile after such an update replaces the full copy even when the state didn't change.

The alternative was never to write a full copy and let earlier updaters fail their post-install read. It was rejected because such an update would end as failed with the version recorded as unknown (see "An earlier release's updater can read a newer release's package description").

### Write order

- Stub to stub: write the record only. A stop before it leaves the earlier record, the state from before the write.
- Full copy to stub: write the record, then the stub. A stop between them leaves the earlier full copy, which differs from the new record and counts, the state from before the write. Writing the stub first could leave a stub naming a stale record, after an earlier release wrote the copy following a downgrade.
- Full copy for an earlier parent: copy first, then record, as now.

### Uninstall

Uninstall first writes the full state over the stub (`atomic_write_text`), then deletes the record, then the copy. A stop after the first step leaves equal files, after the second a full copy alone. Either way the next uninstall finds a state and finishes. Deleting with the stub in place could leave a stub without a record, which is refused, and the uninstall couldn't finish.

### Printer details

The block in `docs/troubleshooting.md` from `state-file-as-json` already follows a pointer (JSON without a `package` key) to the record, so it needs no change. `board_firmware.printer_details` does the same.

### Checks

`scripts/check_release_manifest_loads.py` gains a second state. Tags before 26.12.06.1 must raise their `StateValidationError` reading the stub copy by their own package description, and read the full copy an earlier-parent run leaves as the same state by both names. Tags from 26.12.06.1 on must read the record through the stub by both names. The install and uninstall refusals are checked by running each pre-26.12.06.1 tag's `run_install` and `run_uninstall` up to their state validation in a fake printer_data, if their entry points allow it without root, or by calling the same validation they call.

## Risks / Trade-offs

- [An earlier release's restore of a backup made by this release] → the backup holds the stub and the record. That restore writes both back, and its source-firmware check reads the stub as a state without source patches, so it restores without checking them. Verify per release (tasks 3.x) and decide whether to refuse there too.
- [An earlier release's update check left running from a bundle the updater didn't replace after a failed install] → its `installed_release` reads the stub as no release. Verify what its check then publishes.
- [A stage-1 release downgraded to by hand] → it follows the stub, then writes a full copy, which this release replaces with the stub at its next write.

## Migration Plan

Nothing to run. The first write by this release after it is installed by itself or by a 26.12.06.1-or-later updater replaces the full copy with the stub. Going back by hand to a release before 26.12.06.1 is refused by that release's install, so it needs this release's uninstall first, which the changelog says. 26.12.06.1 and later follow the stub.
