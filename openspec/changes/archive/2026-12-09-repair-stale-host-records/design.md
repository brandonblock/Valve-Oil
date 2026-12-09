# Design

## Context

The installed state's system ledger keeps, for each host file Valve Oil changes, the preimage (what was there first, which uninstall puts back) and the outcome (the file's SHA-256 as Valve Oil last wrote it). An install treats a file whose hash is neither as the operator's (`_guarded_file_has_drift`), preserves it, and reports it. Uninstall does the same (`_restore_decision`). A restore by a release before 26.12.06.1 replaced the ledger with an earlier one, so the outcomes describe an earlier build's files while the preimages still describe what was there before Valve Oil.

## Decisions

### Only exact bytes of a Valve Oil build count

A file is taken back only when its SHA-256 equals what a Valve Oil build wrote at that path over the same original. Markers aren't enough, since an operator's edit keeps them. A guess is never made, so an edited file stays the operator's.

### Where the known builds come from

- **The installing build.** Its own file for the record's preimage, in each form the patch's options give it. For a file the package creates that is its content, and for a patch of a QIDI file it is the patch applied to the original the preimage's backup holds. This covers a printer already on the installing build, and the patches of QIDI's files, whose content depends on the original on that printer. On the Smart 5 this covered `file_manager.py` and the nginx site.
- **Every release and dev build up to #610** (`installer/runtime/host_file_versions.txt`). For each file the package creates, the SHA-256 of its content in each release tag and each first-parent commit of `dev` from 26.11.22.3 up to and including 671f9748, the merge of #610, each computed once by running that build's own code, as its install would. Every push to `dev` publishes a prerelease, so a dev build's file is a published one. The list is fixed. From 671f9748 on, a restore keeps the installed state's record of the host files (`restore-across-releases`), so a stale record comes only from a restore by an earlier build, and the files it describes wrongly are then a build's from at or before 671f9748. A file that is the installing build's own is recognized from that build. So no later build is added, no check compares the list with the build or the release tags, and a release needs no step for it. A test holds the Smart 5's recorded and on-disk hashes of its 12 created files in the list. This covers the Smart 5's case, where the files were a dev build's newer than the recorded release and older than the installing build. Patches of QIDI's files aren't listed, since their content depends on QIDI's original on the printer. Releases before 26.11.22.3 wrote their files under tltg names, which an install removes instead.
- **The kept ledger copy** (`.vo_system_ledger.json`), when its preimage for the change describes the same original. A restore by a release before 26.12.06.1 didn't touch it, so until the next install it still records the files that are there, including a branch build's, which the list doesn't have. An outcome recovered from the host (`source: recovered`) isn't used, since it records whatever was there.

The configuration backups' installed states aren't used. Each holds the state from before the install that made it, so none holds the newest build's record, which is the one the host files match. Reading them means parsing a YAML state per backup, seconds each on a printer, on every run that finds a file the operator changed.

### Repairing

A repaired change goes through the same path as one whose record matched. The run backs up the file as it is for its own rollback, writes its build's file when it differs, and records the new hash. When the file is already its build's, the run records it with status `repaired`. Either way the preimage stays as it was. A file that changes between being recognized and being backed up or recorded is preserved instead. The run prints `Valve Oil's record of <path> was out of date and was repaired.` for each file.

Uninstall isn't changed. It runs from the installed bundle, and the installed release's install has already repaired the records. The repair stays in every later release, since a printer may skip releases before its next install.

### Cost

The check runs only for a change whose recorded hash doesn't match the file, and file hashes come from the run's digest cache (`file_digest.py`). The list is read once, the first time it's needed. A file the operator changed is checked on every run that finds it, which for a file Valve Oil creates costs well under a millisecond and for QIDI's `file_manager.py` costs one patch of the original.

## Risks

- A build whose files weren't on `dev` or a release, such as a branch build tested on a printer, is recognized only by the installing build or the kept ledger copy. Its files are otherwise preserved, as before.
