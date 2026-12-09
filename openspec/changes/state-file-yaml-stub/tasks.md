# Tasks

## 0. Before starting

- [ ] 0.1 Confirm the precondition in proposal.md: a release with `state-file-as-json` has been out through failed-update rollbacks, `restore.sh` runs, and downgrades by hand, with the state read correctly after each (support reports, or `state-file-as-json` tasks 5.6 to 5.8 run again on a current printer).
- [ ] 0.2 Once `state-file-as-json` is synced into `openspec/specs/installer-lifecycle/spec.md`, turn this change's ADDED requirement into a MODIFIED block of "The installed state is JSON that earlier releases still read" (its full copy becomes the stub), and run `openspec validate --all --strict`.

## 1. Writing the stub

- [ ] 1.1 Add `render_pointer()` to `installer/runtime/state_file.py`, returning exactly the pointer `choose_state_text` reads; verify a test that it is read as a pointer by this release's `choose_state_text`.
- [ ] 1.2 Add the earlier-parent test beside `earlier_names.EARLIER_PARENT`, set once from the environment (`VO_INSTALLER_LOCK_HELD` or `TLTG_OPTIMIZED_INSTALLER_LOCK_HELD` is `1` and `VO_STATE_POINTER_READER` is unset); verify tests for an update check of 26.12.03.2 (no pointer reader variable), of 26.12.06.1 or later, a firmware update's install, and an install by hand.
- [ ] 1.3 Make `write_installed_state` write the stub after the record (record only when the copy is already the stub), and a full copy first for an earlier parent; make the unchanged-write skip compare against what it would write; verify power-cut moments between the record and the stub in `test_power_cut_recovery`, and that the first reconcile after an earlier-parent update replaces the full copy.
- [ ] 1.4 Make uninstall write the full state over the stub, then delete the record, then the copy; verify power-cut moments after each step end in a finished uninstall on the next run.

## 2. Readers

- [ ] 2.1 Check every reader `state-file-as-json` moved to `choose_state_text` still reads a full YAML copy (an earlier release's write after a downgrade, an earlier backup, the carried config), and that nothing removed the YAML fallback; verify the existing read-rule tests pass with the stub in place.
- [ ] 2.2 Check `board_firmware.printer_details` and the docs' Printer details block print the installed version with the stub, and extend the test that runs the block with a stub case if it isn't already there.

## 3. Earlier releases

For each release tag from 26.11.11.2 to the last before 26.12.06.1, and for 26.12.06.1 and each later tag:

- [ ] 3.1 Extend `scripts/check_release_manifest_loads.py`: releases before 26.12.06.1 raise their `StateValidationError` reading the stub by their own package description, and read the full copy an earlier-parent run leaves as the same state by both names; 26.12.06.1 and later read the record through the stub by both names.
- [ ] 3.2 Install by hand: a release before 26.12.06.1 stops with `PreviousPackageValidationError` before its backup or any write, and leaves both files. Check with each tag's own `run_install` in a fake printer_data, or by the validation it calls if its entry point needs root.
- [ ] 3.3 Uninstall by hand: a release before 26.12.06.1 stops with `InstalledPackageValidationError` and leaves both files, and with no admission or enrollment record it doesn't take the printer for one without Valve Oil.
- [ ] 3.4 Restore by hand: what a release before 26.12.06.1's `restore.sh` does with a backup holding the stub and the record, and with one holding an earlier full YAML state; decide whether a stub backup should be refused there and record the answer in design.md.
- [ ] 3.5 Update check left on an earlier bundle: what a release before 26.12.06.1's hourly check publishes on a printer whose copy is the stub (its `installed_release` reads none); record it in design.md and make sure the Valve Oil section says something an operator can act on.
- [ ] 3.6 Updater as parent: a release before 26.12.06.1's update check and firmware update installing this release end successfully with this release's version recorded, using `test_failed_run_one_release`'s `_auto_update` harness with the earlier parent's environment.

## 4. Docs and release

- [ ] 4.1 Say in `CHANGELOG.md` that the installed state's YAML file now only names `vo_state.json`, and that going back by hand to a release before 26.12.06.1 needs an uninstall first; keep `docs/under-the-hood.md` describing both files.
- [ ] 4.2 Run `python3 scripts/check_changed.py` with `.venv-thr` and fix what it reports.

## 5. Printer tests (idle, no motion)

- [ ] 5.1 Install this release over 26.12.06.1 by hand; verify `vo_state.yaml` is the stub and `vo_state.json` the state.
- [ ] 5.2 From 26.12.03.2, update with its own update check (served bundle, as in `state-file-as-json` task 5.6); verify the run ends successfully with both files full, then the next enrolled check or install leaves the stub.
- [ ] 5.3 Run 26.12.03.2's `install.sh` and `uninstall.sh` by hand on 5.1's printer; verify each refuses and changes nothing.
- [ ] 5.4 Uninstall with this release, including one stopped by a power cut after its first step and run again; verify both files are gone at the end.
- [ ] 5.5 Run the docs' Printer details block; verify it prints the installed version.
