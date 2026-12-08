# Tasks

## 1. Approval

- [x] 1.1 Mock up the login message with the Valve Oil logo drawn in half-block characters; verify with a screenshot the user approves.

## 2. Install and uninstall

- [x] 2.1 The header program and the two guarded files, the header executable; verify with host tests of what the header prints with readable and unreadable files, and of install and uninstall, including an operator's own setting file.
- [x] 2.2 Docs (`docs/install.md`, `docs/under-the-hood.md`) and the changelog; verify with `scripts/check_changed.py`.

## 3. Hardware

- [x] 3.1 On one test printer no other session is using: install shows the header at the next SSH login, with the printer's own release, firmware, Klipper, and address, and QIDI's header gone. Uninstall's removal of both files is covered by the host tests, since an uninstall on the test printers also flashes QIDI's board firmware back.
