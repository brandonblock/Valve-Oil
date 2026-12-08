# Proposal

## Why

QIDI's Offline Update empties `/home/qidi/update` before it installs a package, and only a USB drive that carries QIDI's files for the printer's firmware puts them back. In issue #565 an operator ran their 26.11.22.3 drive again after the printer had updated itself to QIDI firmware 01.01.07.02, which that drive has no files for. With `firmware_manifest.json` gone, install, uninstall, and the update check all stop because they can't read the firmware, Valve Oil's Klipper falls back to QIDI's, and nothing on the printer can recover without a newer drive or the operator unzipping QIDI's package by hand. Valve Oil already pins every supported firmware's update-folder files in `installer/package.yaml`, so it can put them back itself.

## What Changes

- Install, uninstall, and the update check put QIDI's update folder back when its firmware manifest is missing. They read the installed firmware from QIDI's system package in dpkg, and restore the files `restore_sets` pins for it, from Valve Oil's own copy or else from the mirror release, each checked against its pin and owned by root as QIDI's unzip leaves them. Detection then goes on as before.
- An install keeps a copy of the update folder's files when they match a restore set for the installed firmware, so the folder can come back without a network.
- The USB installer does the same before it reads the firmware, and the USB hand-off package falls back to that copy when the drive has no files for the printer's firmware.
- When the folder can't be put back, the touchscreen, the installer, and the update check say that QIDI's update folder is empty and how to fix it, instead of calling the firmware unsupported or unreadable. On the USB screen this fixes the title and text, which said "This QIDI firmware isn't supported yet" even for firmware the drive supports.
- The support bundle gains the USB hand-off log and the newest install and uninstall logs.
- Uninstall removes Valve Oil's copy.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `installer-lifecycle`: a new requirement that runs put back a missing update folder, and changes to "USB installs keep QIDI's update folder" for the hand-off's fallback and the screen shown when nothing can restore it.
- `qidi-firmware-updates`: the support bundle scenario lists the hand-off, install, and uninstall logs.

## Impact

- `installer/runtime/`: a new module for the update folder's restore and copy, called from `cli.py` (install and uninstall), `auto_update.py` and `update_check.py` (the check), and `usb_install.py`; `messages.py` for the new failure text.
- `installer/usb/postinst`: the fallback to Valve Oil's copy.
- `rust/vo-services/src/status/support.rs`: the bundle's file list.
- Tests under `installer/tests/`, `docs/install.md` (USB install and troubleshooting), and `CHANGELOG.md` under 26.12.06.1.
- Network: the restore reads a few hundred KB from the mirror release with HTTP range requests through the installer's mirror allow-list. No new dependency.
