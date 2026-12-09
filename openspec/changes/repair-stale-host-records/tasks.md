# Tasks

## 1. Known builds

- [x] 1.1 Add `scripts/check_host_file_versions.py`, which lists the SHA-256 of each file the package creates in each release tag and first-parent `dev` commit from 26.11.22.3 on by running that build's code, and fails when the list lacks the checkout's files or a release tag; add it to `scripts/check_changed.py` for `installer/runtime/` and `installer/system/`; verify the list holds the 12 created files' hashes from the Smart 5's 14 stale records, both the recorded and the live ones.
- [x] 1.2 Read the list in `installer/runtime/host_file_versions.py`, once and only when asked.

## 2. Repair

- [x] 2.1 Recognize a drifted host file as Valve Oil's from the installing build's file over the record's preimage in each patch form, the list for a created file, and the kept ledger copy over the same preimage; verify the installing build's patch of the Smart 5's QIDI `file_manager.py` and nginx site gives the two live hashes.
- [x] 2.2 Repair a recognized record in install, update, and automatic-update checks, printing one line per file, recording `repaired` when the file is already current, and preserving a file that changed after it was recognized; say it in the dry run.
- [x] 2.3 In `test_failed_run_one_release.py`, put back the earlier release's state from the update's backup as an earlier restore did, and verify the three stale records (launcher, services program, `file_manager.py`) are preserved without the repair, and with it are repaired with one line each, unchanged on the host, not repaired again, and undone by uninstall to QIDI's `file_manager.py`; verify a dev build's launcher is repaired from the list and from the kept copy and replaced; verify a launcher the operator edited is preserved by install and uninstall.

## 3. Release

- [x] 3.1 Add a `CHANGELOG.md` line under 26.12.06.1; verify `.venv-thr/bin/python scripts/check_changed.py`.

## Workflow follow-up

- Sync the delta spec and archive the change after review.
