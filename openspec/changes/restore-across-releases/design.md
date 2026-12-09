# Design

## Context

A configuration backup holds `config/` and, from 26.7.26.1, the QIDI Klipper source files an install patched. It holds none of Valve Oil's Klipper, the Valve Oil modules in QIDI's Klipper, the services program, or the host files. An update replaces `~/valve-oil` with the new bundle, so after it nothing on the printer holds the earlier release's copies of those either. The installed state in `config/` records both the configuration a release wrote (macro tree, patches, Klipper source) and its host changes (the system ledger, with each changed file's hash as installed and what it replaced).

## Decisions

### Restored states keep the host record

The host is not restored, so the record of it isn't either. The restore reads the live installed state's system ledger before it writes anything, or the copy kept in `printer_data` when there is no installed state (a QIDI update that removed the configuration folder), and writes it into the restored state once the restored tree has been verified against the backup. With neither, as after an uninstall, the backup's record stays, as before. The write is inside the restore's rollback journal, so a failure puts back the configuration as it was before the restore.

A restore with the recovery sentinel present is finishing a failed install whose rollback didn't complete. Clearing the sentinel compares the configuration with the recorded backup byte for byte, and the backup is the one that install made, so its record already describes the host as that install's own rollback left it. That restore puts the backup back exactly, as before.

### A backup from another release is brought up to the installed release

The configuration and the installed Klipper code must be one release for Klipper to start, which the install and update lifecycle already requires of a failed update ("A failed install or update leaves one release"). With the earlier release's code gone, the only way back to one release is forward. On a printer with Valve Oil installed (`board_firmware.existing_installation`, read before the restore), after the restore, when the backup's installed state records a different version, macro tree, patch set, or Klipper source than the installed state the restore replaced, or that state is gone, as after a QIDI update emptied the configuration folder, the restore runs the installed bundle's install (`runner.run_install`) over the restored configuration. That is the install `install.sh` runs, without the questions, the board firmware, or a QIDI firmware update. It keeps operator settings as an update does, takes its own backup first, and restarts Klipper on the files it installs, also when Klipper is halted on the restored configuration. It first waits up to 90 seconds for the Klipper the restore started to read as idle or halted, since Moonraker answers "Klippy Host not connected" while Klipper starts, and the install's preflight stops on a state it can't read. The restore leaves its own Klipper activation to that install instead of waiting about 70 seconds for a Klipper that can't start.

A backup without an installed state (from before the first install) or one this release can't read is put back as before, with no install. So is any backup on a printer without Valve Oil, as after an uninstall, where installing also means putting Valve Oil's board firmware back, which `install.sh` does. A restore with the recovery sentinel present doesn't install either, since the install refuses until the sentinel is cleared.

### Alternatives

- Restoring the host files and Valve Oil's Klipper that the backup's record describes. The backup doesn't hold them, and the earlier release's bundle is gone after an update, so there is nothing to restore them from.
- Refusing a backup from an older release. The newest backup after every update is one, so this takes restore away in the case operators reach for it most, and the recovery a failed install's sentinel asks for restores such a backup by design. Installing the earlier release first, then restoring, isn't a way round it either, since an earlier release's installer refuses a newer installed state.
- Reconciling the record with the host after the restore by recognizing host files of known builds. It fixes the record but leaves Klipper on a configuration its modules can't load, and the hashes of every earlier build's host files aren't known to a release.

## Risks

- A restore across releases now takes as long as an install and restarts the services an install restarts. It says it is installing and which release before it starts.
- An install that fails after the restore leaves the restored configuration, with the install's own rollback, and the restore says to run `./install.sh`. That is where a restore across releases left the printer before.
