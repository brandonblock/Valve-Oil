# Design

## Context

See proposal.md for why. Every reader went through `state_file.load_installed_state`, `yaml.safe_load` of a snapshot or backup member, or a regular expression on the YAML text (`board_firmware.printer_details` and the operators' "Printer details" block). Releases on printers today (26.11.11.2 to 26.12.03.2, and dev builds of 26.12.06.1) know only `config/vo_state.yaml`, or `config/tltg_optimized_state.yaml` before 26.11.22.3, and meet a newer printer in two ways:

- An earlier release's update check or Update now runs the new bundle's installer (`auto_update.run_latest_installer`), then reads the state with its own code, through its own package description's `record_file` and, after reloading the new `installer/package.yaml`, through the new one's (`installed_release`, `record_installed_build`, `_installed_state_bytes`).
- An earlier bundle's install, uninstall, or restore run by hand. Its install refuses a state it can't validate (`PreviousPackageValidationError`) and so does its uninstall (`InstalledPackageValidationError`), but a missing state makes it act as installed without a ledger (`board_firmware.existing_installation`).

`earlier_names.py` is the precedent for renaming a printer_data file under earlier releases' feet.

## Goals / Non-Goals

**Goals:**
- No YAML parse or dump of the state on a printer that has run this release once, and one parse per run before that.
- Every earlier release reads what this release writes, by either name, as the same state.

**Non-Goals:**
- `installer/package.yaml` and `supported_upgrade_sources.yaml` stay YAML (installer-run-3 is a separate change).
- Making earlier releases refuse the new layout cleanly. That is `state-file-yaml-stub`, which needs this change in the field first.

## Decisions

### Two files with the same JSON text

`write_installed_state` renders the document once (`render_state`) and writes it to `config/vo_state.yaml`, then to `config/vo_state.json`, each with `atomic_write_text` at mode 0600. Earlier releases parse JSON as YAML, so they keep working unchanged. The text keeps to what PyYAML 6.0.2 (vendored by every release) reads back as the same document:
- `ensure_ascii=False`. With escapes, PyYAML reads an astral character such as an emoji as two lone surrogates. QIDI's Chinese macro text is in the patch ledger.
- No floats. PyYAML 1.1 reads `1e+20` as a string. A float anywhere raises `StateValidationError` before either file is written. The state holds none today.
- No key whose quoted text is over 1024 characters, which PyYAML's simple-key limit rejects. The longest key today is 43.
- C1 controls, DEL, U+FFFE, and U+FFFF (which PyYAML's reader refuses) and NEL, U+2028, and U+2029 (which it folds as line breaks, and which break a key) are written as `\uXXXX`. A lone surrogate is refused, as it can't be UTF-8.

A random-text test, and `scripts/check_release_manifest_loads.py` with each release's own code, hold this.

The alternative was a hash-checked JSON sidecar outside `config/` with YAML kept as the record. It was rejected because the YAML would still be dumped on every write (2 s), and the plan is to retire YAML as the record.

### `config/vo_state.yaml` decides

`choose_state_text(record, copy)` is the one rule, used for the live files, backup zips (`_earlier_system_ledgers`), snapshots (`rollback`, `restore_helper`), and the config QIDI's package replaced (`config_carry`):
- No copy: no state. Earlier releases' uninstall and rollback remove or restore only the copy, so a record alone is left over. Reading it would make an install or uninstall act on a ledger whose changes were already undone. `remove_stale_record` deletes it at the next install (not a dry run) or at an uninstall that finds nothing to do.
- Copy equal to the record: the record.
- Copy holding a pointer, `{"schema_version": 2, "record_file": "config/vo_state.json"}`: the record. This is the format `state-file-yaml-stub` writes, fixed here so this release reads a printer that later release left, including after a downgrade to this release. Without the record the pointer itself is returned and refused (schema_version 2).
- Otherwise: the copy. An earlier release wrote it after a downgrade, or this release stopped between the two writes (the copy is written first). The next write by this release puts it in both files. Nothing rewrites the files on a read, because readers include the update check under the shared lock.

Parsing is JSON first, then YAML for a copy an earlier release wrote.

The agreed plan said readers look for `.json` first. With the copy deciding, a reader gets the same answer in every case the plan named (equal files, missing record, differing files), and the right one in the case it didn't (a record left without its copy), so the code reads the copy first and uses the record when they match or the copy points to it.

`state_present(path)` (the copy exists) replaces each `state_path.exists()`, and the copy's path joins the record's wherever the state is tracked, in the install's and uninstall's rollback journals, the disk-space rollups, and the symlink checks in `path_safety` and the uninstall preflight. Uninstall deletes the record, then the copy, so a stop between them still shows a state to finish.

### One parse per run, no unchanged writes

`read_state_text` keeps the chosen text, as JSON, per record path, keyed by both files' `(st_dev, st_ino, st_size, st_mtime_ns, st_ctime_ns)`. Every writer, this release's and earlier ones', replaces a file by renaming over it, which changes the key. Each caller gets a fresh `json.loads` of the text, so no caller shares the system ledger dict with another. A copy in YAML is parsed once per run and kept as JSON text. Passing the state down the call chain instead was rejected as touching every caller's signature for the same effect.

`write_installed_state` returns without writing when both files already hold the text at mode 0600, which makes the hourly reconcile write nothing when nothing changed (installer-run-6). `keep_system_ledger_copy` skips its write the same way.

### Printer details

`board_firmware.printer_details` and the docs block read the copy. JSON with a `package` key is this release's, JSON without one is a pointer whose record is read, and anything else is matched by the earlier regular expressions without a parse. Both print the same `Valve Oil:` line, which a test checks by running the docs block against each release's files. Reading the record first, as the plan said, would show a stale version after a downgrade.

### Earlier updaters

After a successful install, an earlier updater reads the record by the new package description (JSON through `yaml.safe_load`) and the copy by its own. Both are the state it expects, which the extended release check verifies with every tag's own `installed_release` and `load_installed_state`.

After a failed install that changed nothing, an earlier updater compares the copy's bytes from before with the record's bytes after (`_installed_state_bytes` reloads the new package description), finds no record, and leaves the new bundle in place instead of putting its own back. The earlier-names rename behaved the same way. The new bundle's update check reads the earlier release's YAML copy, so the next check finds the update again. This release's updater compares `read_state_bytes`, the chosen file, so it puts its bundle back as before.

The install's rollback journal tracks both files, so a failed install over an earlier release's state leaves that release's copy byte for byte and no record. `test_failed_run_one_release` checks every file after each failing step, from a state written as 26.12.03.2 wrote it.

`run_latest_installer` and the firmware update's install set `VO_STATE_POINTER_READER=1` for the install they start. An install started without it by an update check or firmware update, which holds `VO_INSTALLER_LOCK_HELD`, has a parent from before this release. This release does nothing with it, and `state-file-yaml-stub` uses it to keep the whole copy for such a parent.

### Testing older releases' code

`scripts/check_release_manifest_loads.py` already extracts each release tag's `installer/runtime` and loads the new package description with it. It now also writes a state with this checkout's code, holding QIDI's Chinese text, an emoji, the escaped characters, a 1022-character key, and a 2**70 integer, and reads it with each release's own `auto_update.installed_release` (or `load_installed_state` where the release has none), by the new package description and by the release's own. It compares what each read by code point. The check now also runs when `installer/runtime/state_file.py` changes.

## Measurements

The update check and a no-change install against a fake printer, Python 3.9.2 in Debian bullseye arm64 (the printers' Python build), CPU time, median of 5, each run clearing the per-process caches. The package description's own YAML parse is left out of both, as it is unchanged (installer-run-3).

| | Before | After | YAML parses and dumps of the state |
|---|---|---|---|
| Hourly check, not enrolled (all inside the shared lock) | 233 ms | 9 ms | 4 and 0, then none |
| Enrolled idle check with its reconcile | 358 ms | 51 ms | 5 and 1, then none |
| No-change install | 425 ms | 78 ms | 5 and 2, then none |
| One state read | 53.8 ms (`yaml.safe_load`) | 0.16 ms (`json.loads`) | |
| One state write | 34.2 ms (`yaml.safe_dump`) | 2.05 ms (`render_state` with its checks) | |

The printers run pure-Python work about 61x slower than that container and C JSON about 44-61x, which puts the not-enrolled check's saving at about 14 s. The printers' own figures (3.0 to 3.2 s a parse, 1.9 to 2.1 s a dump, about 5 ms for JSON) put it at 12 to 13 s. So the not-enrolled hourly check should spend 12 to 14 s less CPU and hold the lock as much less (from roughly 17 s to 4 s, the package description's 3.7 s parse included), an enrolled idle check about 17 to 19 s less, and an update about 20 s less. The printer test plan in tasks.md measures it.

## Risks / Trade-offs

- [A float reaches the state from a future change] → the write fails and the install rolls back. The release check and the random-text test catch it before release.
- [An earlier updater leaves the new bundle after an install that failed early] → the new bundle's check retries the update, as after the earlier-names rename.
- [An operator edits `vo_state.yaml` by hand on this release] → it differs from the record, so it counts, as their edit would have before.
- [A record left over after an earlier uninstall] → ignored, and removed by the next install or uninstall.

## Migration Plan

Nothing to run. The first install of this release writes both files from the YAML state it finds. Rolling back to an earlier release needs nothing either, since that release reads and writes the copy, and this release reads the copy first when it comes back.
