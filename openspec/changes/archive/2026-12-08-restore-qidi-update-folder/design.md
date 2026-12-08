# Design

## Context

Every firmware read goes through `firmware.detect_firmware(paths.firmware_manifest_path)`, which raises `FirmwareDetectionError` when `/home/qidi/update/firmware_manifest.json` is gone. That stops install (`board_preflight`), uninstall (`validate_source_state` sees `unknown-firmware`), the update check (`_installation_requires_reconciliation`, `publish_failed`), the restore helper, and the USB session's `_check_printer`. `installer/system/vo_klipper_launch.py` reads the same file and starts QIDI's Klipper without it.

Pieces this builds on:

- `installer/package.yaml` `restore_sets` pins, per printer and firmware, the update folder's files (manifest and board images, no system package) with their mirror release, archive, size, and SHA-256 (`models.RestoreSet`).
- `installer/usb/postinst` already restores a set by `dpkg-query -W -f '${Version}' <system package>` and copies files as root with mode 0644, checking `SHA256SUMS` before and after.
- `scripts/usb_drive_image.py` already reads single members out of a mirror archive with HTTP range requests (`_central_directory`, `_read_member`), at build time.
- `qidi_package.py` has the mirror allow-list (`mirror_urlopen`, `allowed_url`) and the root-owned write pattern (`_restore_soc`: scratch file, `chown root:root`, `chmod 0644`, `mv` to a part name, `mv` to the final name, `sync`).
- Privileged writes go through `installer/runtime/sudo.py`, which uses the root helper when the run started as root, so automatic updates need no password.

## Goals / Non-Goals

**Goals:**
- One function that every firmware-reading entry point calls first, so a run either finds a manifest or has put one back.
- The folder is never left holding a manifest without its board images.

**Non-Goals:**
- Putting back QIDI's system package file. The firmware update already removes it from the folder on purpose (`remove_installable_soc`), and only the USB path restores it for the target firmware.
- Repairing a manifest that is present but names other firmware or is corrupt. Only a missing manifest is restored, so an operator's own QIDI firmware files are never overwritten.
- Reaching printers on releases without this change. Their update check fails before it downloads anything. Those printers recover with an SSH install of a release with this change or with a USB drive that carries their firmware's files.

## Decisions

### Read the firmware from dpkg, as the hand-off does

`update_folder.installed_firmware(manifest, run)` asks `dpkg-query -W -f '${Version}'` for each listed printer's `soc_package`. Exactly one must answer with a dotted version. The firmware key is `printer.firmware_key(version)`, and the restore candidates are that printer's `restore_sets` whose `qidi_version` matches. Alternative: read the version from Valve Oil's installed state. Rejected because a QIDI firmware update outside Valve Oil leaves the state stale, and dpkg is what the hand-off already trusts.

### Sources in order: Valve Oil's copy, then the mirror

1. Valve Oil's copy in `printer_data/.vo_qidi_update_folder/`, holding the set's files, a `SHA256SUMS` file in the hand-off's format, and a `set` file naming the restore set. It is used when its set is one of the candidates and every file matches the pins in `package.yaml`. For a firmware QIDI published twice (01.01.06.04), the copy is the only source that knows which package the printer had.
2. The mirror archive for the candidate set, latest name first as the hand-off picks it, read member by member with range requests through `mirror_urlopen`. The range reader moves from `scripts/usb_drive_image.py` into `installer/runtime/qidi_archive.py` (or the new module) and the build script imports it, so the two can't drift.

Each file is held in memory (a few hundred KB in all) and checked against its pin before anything is written. Alternative: download the whole target archive as the firmware update does. Rejected because it is 260 MB, needs the free-space checks, and only exists for the target firmware.

The copy lives in `printer_data` beside Valve Oil's other `.vo_` state, which QIDI's package doesn't clean (it cleans `config/` and `model/`), and which the root-run ownership rule already covers. `~/.cache/valve-oil` was rejected because Valve Oil prunes it to free space before a firmware update.

### Write board images first and the manifest last

All files go to a scratch folder in the user's cache. Each is then made `root:root` 0644 and moved into the update folder under a part name and renamed, board images first and `firmware_manifest.json` last, with `sync` after the last rename. A power cut leaves either no manifest (the next run restores again) or a complete folder. The hand-off's `.valve-oil-no-restore-set` marker is removed after the manifest is in. If the update folder itself is missing it is created `root:root` 0755.

### Where it runs

- `cli._dispatch`, after the lock and the recovery sentinel check and before `_install` or `run_uninstall`, and before `run_restore_helper`. A dry run reports what it would restore and writes nothing.
- `auto_update.run_auto_update_check`, after `update_check.installed` and before `_installation_requires_reconciliation`. It runs on every check, Check now and a check during a print included, because it writes only QIDI's own pinned files and changes nothing of Valve Oil's or the printer's motion. An unenrolled printer is repaired too, since the folder is QIDI's state, not an install.
- `usb_install.Session._check_printer`, before `detect_supported_firmware`, with the session's sudo.

A run that can't restore raises `UpdateFolderMissingError` (a `FirmwareDetectionError`, so existing handling still applies) whose message names the firmware dpkg reports and the two fixes: connect the printer to the internet and run again, or unzip QIDI's firmware package for that version into `/home/qidi/update`. The update check publishes the same text through `publish_failed`.

### Keeping the copy

At the end of a successful install (after postflight, outside the rollback scope since it only adds Valve Oil state), `update_folder.refresh_copy` reads the update folder's files for the installed firmware's candidate sets. When one set matches completely it writes the copy to a temporary folder beside it and renames it over the old one. When none matches it keeps a copy for the same firmware and removes one for other firmware. Uninstall removes the folder with the rest of Valve Oil's state in `printer_data`.

### The hand-off's fallback

`installer/usb/postinst` gains a branch after "the drive carries no files": if `$PRINTER_DATA/.vo_qidi_update_folder` is a real directory (not a symlink) whose `set` file names `$VERSION` or `$VERSION_<date>`, it runs the same `check_sums` / copy / `check_sums` path from there and logs `restored QIDI's update folder from Valve Oil's copy (set <name>)`. The status file records `result=restored-copy`. The `SHA256SUMS` format is the drive set's, so the existing checks apply unchanged.

### USB screen text

`_unsupported` computes "supported" from the version the hand-off or dpkg reports and the release's firmware list for the printer the hand-off named, instead of from the missing manifest. The "QIDI's update files are missing" title and text then show for firmware the release lists, and "isn't supported yet" only for firmware it doesn't.

### Support bundle

`support.rs` `files()` adds `logs/valve-oil-usb-handoff.log` and the newest `valve-oil-install-*.log` and `valve-oil-uninstall-*.log` by modification time, through the same newest-file fold the rotated Klipper logs use.

## Risks / Trade-offs

- [The mirror picks the wrong 01.01.06.04 package] → Only without a copy, and the hand-off already makes the same choice. The run logs the set it used.
- [GitHub's asset host stops answering range requests] → The read fails, nothing is written, and the message gives the manual fix. The USB drive build would fail the same way first.
- [A root-owned write during a print] → Only files in QIDI's update folder change, and nothing reads them during a print. The touchscreen's firmware notice compares boards with the manifest, and Valve Oil's patch to it already accepts this package's board firmware.
- [The copy's directory is replaced with a symlink by someone with the user's access] → The postinst refuses a symlinked directory or members, and the Python side checks every file against `package.yaml` pins, so a planted file is never written to the update folder.

## Migration Plan

Nothing to migrate. Printers get the copy at their first install of this release. The release notes and the #565 reply point printers already stuck at an SSH install of this release, which repairs the folder before it reads the firmware.
