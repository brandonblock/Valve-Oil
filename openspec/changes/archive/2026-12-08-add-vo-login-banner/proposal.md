# Proposal

## Why

Logging in to a printer over SSH shows QIDI's "QIDI TECH" banner, a warning that changes void QIDI's support, and a "Welcome to Debian  with Linux" line whose Debian version is blank. Nothing in it says Valve Oil is installed, which release it is, or where its web pages are.

## What Changes

- An install puts Valve Oil's header in the login message: the Valve Oil logo, then the installed release, the printer, its QIDI firmware, the Klipper running, and the addresses of Valve Oil UI and Fluidd. QIDI's load, memory, and disk figures still follow it.
- QIDI's header, which draws the banner, the warning, and the welcome line, is switched off through the Armbian setting it reads, without editing QIDI's files. An operator's own setting file is kept, and QIDI's header then shows too.
- Uninstall removes both files, which brings QIDI's header back.

## Capabilities

### Modified Capabilities
- `installer-lifecycle`: a new requirement for Valve Oil's login message.

## Impact

- `installer/runtime/login_banner.py`, `installer/system/vo_login_banner.py`, and two operations in `installer/runtime/system_optimizations.py`.
- `/etc/update-motd.d/10-valve-oil-header` and `/etc/default/armbian-motd` on the printer. QIDI's firmware packages write neither.
- `docs/install.md`, `docs/under-the-hood.md`, and the changelog.
