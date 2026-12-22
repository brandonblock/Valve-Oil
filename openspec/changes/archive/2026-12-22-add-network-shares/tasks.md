# Tasks

## 1. The clients

- [x] 1.1 Pin `libsmb2` and `libnfs`, write a small FTP client, and build them into `vo-services` with their sockets made by one function, with the third-party notices. Verify with `scripts/build_vo_services.py`, and record the program's size before and after in the PR.
- [x] 1.2 Add `vo-services share-worker` with list, copy, and check over SMB, NFS v3 and v4, and FTP. Verify with `scripts/check_shares.py`, which runs Samba, an NFS server, and an FTP server in Docker and compares listings, accented names, and a copied file's checksum.
- [x] 1.3 Add `scripts/check_shares.py` to `scripts/check_changed.py` for the worker's paths, and verify that a change to the worker plans it.

## 2. Limits and cleanup

- [x] 2.1 Add the worker's own limits: `alarm()`, death with its parent, 3 sockets, dropped sockets on close, and 128 MB. Verify each in `installer/tests/interface/test_shares.py` with the service stopped by SIGSTOP and killed by SIGKILL during a copy.
- [x] 2.2 Add `vo-services shares` with its single slot, waiting requests, limits, and exit when unused. Verify with unit tests for each refusal and each way a worker ends.
- [x] 2.3 Add a server stand-in to `installer/tests/interface/` that accepts and never answers, answers and then freezes, sends a byte a second, resets, or closes early. For each protocol and each of these, during sign-in, listing, and copying, verify that the use ends within its limit and that `/proc` shows no process, socket, or open file of it while the stand-in is still frozen.
- [x] 2.4 Verify that 500 listings and 100 cancelled copies in a row against a frozen stand-in never hold more than one worker, and leave the service's threads, open files, and sockets as they were before. Scale the waits so the test takes about a minute.

## 3. Copying

- [x] 3.1 Add the copy through an unnamed file, with the free space check, the unchanged file check, and progress. Verify that a copy killed at any point leaves nothing in `gcodes` or the cache folder, and that a whole one appears once with the server's date.
- [x] 3.2 Verify that names with slashes, `..`, control characters, and links in `Share` can't put a file outside `gcodes/Share`.
- [x] 3.3 End the worker when a print starts, is paused, or a calibration runs, and when Moonraker stops answering. Verify each with `FakeMoonraker`, along with a stopped Klipper, which isn't busy.

## 4. Settings and installing

- [x] 4.1 Add the settings API, which asks for the password again for a new server or kind. Verify that no answer, log line, support bundle, or command line holds the password.
- [x] 4.2 Add the units and the nginx route to install, update, and uninstall (`installer/runtime/shares_service.py`). Verify with the lifecycle tests, including an update and an uninstall during a copy from a frozen server.

## 5. Valve Oil UI

- [x] 5.1 Add Settings → Network share in every language, and verify its form and errors with tests.
- [x] 5.2 Add the Share tab to Files, with copy progress, cancel, and the print dialog after it. Verify with tests for a server that's off, a print that starts during a copy, and a closed page, and add the service to the fake printer.

## 6. The VO screen

- [x] 6.1 Add the Share tab to Files, with the same states and wording. Verify with screen tests for the same cases as 5.2.

## 7. Docs

- [x] 7.1 Add `docs/network-shares.md` with setup for each kind, a read-only account, separate networks, and NFS permissions. Link it from `docs/README.md`, and add the service to `docs/under-the-hood.md` and `rust/README.md`.
- [x] 7.2 Add the `CHANGELOG.md` line.

## 8. The whole change

- [x] 8.1 Merge the latest `origin/dev` and pass `python3 scripts/check_changed.py`.

## Workflow follow-up

- Sync the specs, name network shares in the `valve-oil-system` purpose, and archive the change in the same branch before the PR.
