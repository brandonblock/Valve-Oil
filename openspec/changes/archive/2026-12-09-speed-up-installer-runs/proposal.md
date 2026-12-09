# Proposal

## Why

Every installer process, the hourly update check, `addons.sh list`, Check now, and every install and update, parses the
82 KB `installer/package.yaml` with the bundle's pure-Python YAML. That is 3.6 s of CPU on a Plus 5, and the update
check did it while holding the installer lock. The 11 KB upgrade envelope adds 0.6 s to installs and uninstalls.

A new bundle ships sources only, so its first run, which is the install of every update, compiles the whole runtime.
That takes 7.4 s of CPU on a Plus 5 where a compiled runtime imports in 3.8 s, with 16 MB more memory at its peak.

An enrolled printer's hourly reconcile, and every install, checks the same files again and again before it changes
anything. It reads QIDI's 92 MB touchscreen app three times, the 8 MB vo-services program twenty times (once per unit that needs
it), the 17 MB Fluidd build four times, and Valve Oil UI and the Moonraker speedups three times each. That is about
400 MB of reads and 270 MB of SHA-256 an hour that change no answer. An update to a new release also writes QIDI's
51 MB of compiled Klipper modules into the new Klipper tree again, byte for byte the ones in the tree it replaces, and
hashes them once more for the marker.

A few smaller things add to each run. The update downloads, hashes, and unpacks its archive in three passes, the
automatic-update state file is rewritten every hour with the same text, the ownership check builds a path object for
every file the installer ever made, and the touchscreen app's patch decision runs twice.

## What Changes

- The bundle builder writes a JSON twin of `installer/package.yaml` and `installer/supported_upgrade_sources.yaml`,
  each with the SHA-256 of the YAML text it came from. The installer reads a twin only while that hash matches the YAML
  beside it, and the YAML otherwise, so a checkout, a sideload, or an edited YAML reads as before. The update check
  reads the manifest before it takes the lock.
- The bundle builder compiles `installer/runtime/` and `scripts/` with Python 3.9, as the printers run it, and the
  bundle keeps them through every copy. CI builds bundles with a Python 3.9 beside 3.11.
- Inside a run's host changes, a file's SHA-256 is kept with the device, inode, size, and modification and change times
  it was read with, and served again only while the file has all five and the run hasn't written anything since. The
  vo-services program is compared by its digest, so each unit that needs it no longer reads it.
- An update links each QIDI module from the Klipper tree it replaces when QIDI's file and that tree's copy both hold the
  pinned bytes, and copies it otherwise. The marker takes each file's digest from when it was written, and the package
  files of the tree are hashed once per run.
- The update hashes its archive as it downloads it and unpacks it in one pass, checking each member before it is
  written. The automatic-update state is written only when it changes. The ownership check walks by name. The
  touchscreen app's patch decision reuses the probe that ran just before it.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `installer-lifecycle`: a bundle carries its manifest and runtime ready to use, and an update may link QIDI's
  compiled modules from the tree it replaces.

## Impact

- `installer/runtime/`: new `yaml_twin.py` and `file_digest.py`; `manifest.py`, `compatibility.py`, `cli.py`,
  `bootstrap.py`, `auto_update.py`, `ownership.py`, `system_optimizations.py`, `klipper_tree.py`, `static_build.py`,
  `moonraker_speedups.py`, `qidiclient_firmware_popup.py`, `vo_services.py`.
- `scripts/build_installer_bundle.py`, `scripts/smoke_test_installer_bundle.py`, `.github/workflows/check-changed.yml`,
  `.github/workflows/publish-release-installer.yml`.
- Tests in `installer/tests/lifecycle/` and `installer/tests/host/`.
- The bundle grows by about 1.1 MB compressed (2.6 MB unpacked) of compiled files.
