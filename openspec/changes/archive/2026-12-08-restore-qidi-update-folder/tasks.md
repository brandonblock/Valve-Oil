# Tasks

## 1. Reading QIDI's archives at runtime

- [x] 1.1 Move the range-request zip reader (`_get`, `_central_directory`, `_read_member`) from `scripts/usb_drive_image.py` into an installer runtime module that opens URLs through `qidi_package.mirror_urlopen`, and make the build script import it; verify `scripts/usb_drive_image.py` tests and `python3 scripts/check_changed.py` pass unchanged.

## 2. Restoring the update folder

- [x] 2.1 Add `installer/runtime/update_folder.py` with `installed_firmware` (dpkg version of each printer's `soc_package`, exactly one, matched to `restore_sets`), file sources (Valve Oil's copy, then the mirror), pin checks, and the root-owned write (board images first, manifest last, `sync`, hand-off marker removed); verify with unit tests for each source, a pin mismatch, an unlisted firmware, two installed system packages, a manifest already present (no change), a missing update folder, and an interrupted write that leaves no manifest.
- [x] 2.2 Add `UpdateFolderMissingError` and its message (firmware from dpkg, connect and run again, or unzip QIDI's package into `/home/qidi/update`) to `errors.py` / `messages.py`; verify the unit tests in 2.1 assert the text.
- [x] 2.3 Call the restore from `cli._dispatch` before install, uninstall, and restore-backup, with dry runs reporting only; verify lifecycle tests where install and uninstall start with no manifest and finish as on an intact folder, and a dry run writes nothing.
- [x] 2.4 Call the restore from `auto_update.run_auto_update_check` before reconciliation, and publish the missing-folder message through `update_check.publish_failed` when it can't restore; verify auto-update tests for an enrolled, an unenrolled, and a Check now run on an emptied folder, and the published failure message.
- [x] 2.5 Document it in `docs/install.md` (USB install's "update folder" paragraph and troubleshooting for the "QIDI's update folder is empty" message) and `docs/under-the-hood.md` (the copy's folder); verify `python3 scripts/check_docs.py` passes.

## 3. Valve Oil's copy

- [x] 3.1 Write the copy at the end of a successful install (`refresh_copy`: complete match only, temporary folder renamed over the old one, other-firmware copy removed) and remove it in uninstall; verify lifecycle tests for install on an intact folder, on a folder that matches no set, after a firmware change, and uninstall removing it.
- [x] 3.2 Add the fallback to Valve Oil's copy in `installer/usb/postinst`, refusing a symlinked folder or member, with `result=restored-copy` in its status; verify `usb_harness` tests for a drive without the firmware's set with and without a matching copy, a copy for other firmware, and a symlinked copy.

## 4. USB installer screens

- [x] 4.1 Run the restore in `usb_install.Session._check_printer` before reading the firmware, and compute `_unsupported`'s supported state from the hand-off's or dpkg's version and the release's firmware list; verify `test_usb_install.py` cases for an emptied folder restored from the mirror, one that can't be restored on supported firmware (missing-files title), and unsupported firmware (not-supported title).

## 5. Support bundle

- [x] 5.1 Add `logs/valve-oil-usb-handoff.log` and the newest `valve-oil-install-*.log` and `valve-oil-uninstall-*.log` to `support.rs` `files()`, and list them in `docs/troubleshooting.md`; verify the support bundle interface test (`installer/tests/interface/test_status_jobs.py`) lists them and picks the newest by modification time, and `cargo test` passes for `vo-services`.

## 6. Release

- [x] 6.1 Add a `CHANGELOG.md` entry under 26.12.06.1 saying the installer and update check put QIDI's update folder back after a USB drive emptied it, and what the operator sees when they can't; verify `python3 scripts/check_changed.py` passes with `.venv-thr`.

## Workflow follow-up

- Sync the delta specs and archive the change after review.
- Reply on issue #565 once a release with this change ships.
