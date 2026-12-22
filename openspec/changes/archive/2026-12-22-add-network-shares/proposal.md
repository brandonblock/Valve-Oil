# Network shares

## Why

An operator with several printers sends each print file to each printer by hand, because no printer can read files from a server on the network ([#849](https://github.com/thelegendtubaguy/Valve-Oil/issues/849)). Tests on a Plus 5 showed what a share must not do. When the server froze in the middle of a copy, a share mounted by the kernel over SMB ignored a forced kill until the server came back, and one over NFS v4 held its connection after it was unmounted.

## What Changes

- An operator sets up one network share in Valve Oil UI's Settings, over SMB, NFS, or FTP.
- Files in Valve Oil UI and on the VO screen gets a Share tab. Picking a file copies it to the printer and then opens the usual print dialog. Copies stay on the printer.
- A new service, `vo-shares`, runs only while the share is in use. It works on one thing at a time, in a separate process with one time limit for each step, and ends that process when it's done, fails, or stalls. Its connections close with it.
- The share isn't used while a print runs or is paused, or during a calibration.

## What's left out

- Mounting the share, for the reasons above. It would also need kernel modules that load only on kernels Valve Oil has checked, and a print could then read its file over the network.
- Printing straight from the share. A lost connection would fail the print.
- Copying during a print, which the maintainer ruled out.
- Copying files back to the share, changing or deleting files on it, and keeping a folder in step with it.
- Trying again after a failure. The operator picks the file again, so a server that's down is never called over and over.
- Thumbnails and print times before a file is copied, which would mean downloading each file.
- More than one share, SMB 1, Kerberos, SFTP, and FTP over TLS. Nobody has asked for them.
- Setting up a share on the VO screen, which would mean typing an address and a password on a small touchscreen.
- A Share tab in Fluidd. Copied files show there like any others.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-system`: setting up a share, copying from it, when it's left alone, and the limits on its connections.
- `valve-oil-screen`: the Share tab in Files.

## Impact

- New: `rust/vo-services/src/shares/`, `installer/runtime/shares_service.py`, `ui/src/components/settings/NetworkShare.tsx`, `scripts/check_shares.py`, `docs/network-shares.md`.
- `vo-services` gains `libsmb2` and `libnfs` (C, LGPL 2.1), built in from pinned sources, and a small FTP client of Valve Oil's own.
- Fluidd's nginx site gets a `/vo-shares/` route that Moonraker authorizes as it does the other services'.
- The printer needs no new packages, kernel modules, or root rights beyond one capability for NFS (`design.md`).
