# Tasks

## 1. Restore

- [x] 1.1 Read the live installed state's system ledger, or the kept copy in `printer_data`, before the restore writes, and write it into the restored state after the restored tree is verified, inside the restore's rollback journal; skip it with the recovery sentinel present; verify `test_a_restore_across_an_update_records_the_host_files_that_are_there` fails without it (the launcher's recorded hash is the earlier release's) and passes with it, and `test_a_restore_finishing_a_recovery_puts_the_backup_back_exactly` clears the sentinel after the restore.
- [x] 1.2 On a printer with Valve Oil installed, after a restore whose installed state's version, macro tree, patches, or Klipper source differ from the replaced state's, run the installed bundle's install over it, leaving the restore's own Klipper activation to that install; verify `test_a_restore_across_an_update_starts_klipper_on_one_release_with_the_backups_settings` fails without it (Klipper halted on the earlier release's module section) and passes with it, and `test_a_restore_of_the_installed_releases_backup_installs_nothing`.
- [x] 1.3 Wait for the Klipper the restore started to read as idle or halted before that install; verify the restore cases fail with `Could not determine printer state.` without the wait, with the stand-in Moonraker answering `Klippy Host not connected` for the first reads after the restore starts Klipper, as the Smart 5's did.
- [x] 1.4 Add the stand-in Klipper's check that each `[vo_*]` section in the configuration has its module in the Klipper it runs, and an earlier release with a module and macro section the later one dropped; verify the failed-run cases in `test_failed_run_one_release.py` still pass.

## 2. Docs and release

- [x] 2.1 Say in `docs/troubleshooting.md` "Restore a backup" what a restore of a backup from another release does; verify `python3 scripts/check_docs.py`.
- [x] 2.2 Add a `CHANGELOG.md` line under 26.12.06.1; verify `.venv-thr/bin/python scripts/check_changed.py`.

## 3. Printer

- [x] 3.1 On the Smart 5, from dev 47b469db, update to this change's build through Update now, restore the backup the update made, and check that Klipper is ready, every host file the ledger records matches the file, and a no-change install reports nothing preserved; verify the backup's ledger disagreed with two host files (the boot animation and the services program) and the restored state's agreed with all 62, and that a second round, whose backup held the earlier macro tree, installed the installed build after the restore.

## Workflow follow-up

- Sync the delta spec and archive the change after review.
