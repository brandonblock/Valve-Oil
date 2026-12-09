# Tasks

## 1. Manifest

- [x] 1.1 Write JSON twins of `package.yaml` and `supported_upgrade_sources.yaml` in the bundle builder after the Valve Oil UI pin, refusing YAML that JSON can't carry exactly, and read them in `load_manifest` and `load_supported_upgrade_sources` only while their hash matches the YAML text; verify with a lifecycle test that a twin is read without parsing YAML and that an edited YAML is read from the YAML.
- [x] 1.2 Load the manifest before the update check takes the lock.
- [x] 1.3 Check each twin against its YAML in the bundle smoke test.
- [x] 1.4 Time `load_manifest` with and without the twin on a Plus 5 (3.58 s to 0.16 s; the envelope 0.59 s to 0.022 s).

## 2. Compiled runtime in the bundle

- [x] 2.1 Compile `installer/runtime/` and `scripts/` with Python 3.9 in the bundle builder (`--pyc-python`, or `python3.9` on the path), keep `__pycache__` in `bootstrap.copy_bundle`, and give CI's bundle builds Python 3.9 beside 3.11.
- [x] 2.2 Check every compiled file in the unpacked bundle against its source in the smoke test.
- [x] 2.3 Time the first import of a new bundle on a Plus 5 (7.39 s to 3.78 s, 40.5 MB to 24.9 MB max RSS), and checked-hash files against timestamp files (timestamp files about 0.1 s faster at every run).

## 3. Reading each file once

- [x] 3.1 Keep SHA-256 digests by path and stat between the host journal's writes in `apply_system_optimizations`, and route the touchscreen app, Klipper tree, static build, and Moonraker speedups hashing through it.
- [x] 3.2 Compare the vo-services program by its digest.
- [x] 3.3 Reuse the touchscreen app probe's answer for the patch decision.
- [x] 3.4 Count the reads of a no-change reconcile and install before and after (app 3 to 1, program 20 to 2, Fluidd 4 to 1, Valve Oil UI and speedups 3 to 1).

## 4. Klipper tree on update

- [x] 4.1 Link QIDI's modules from the replaced tree when both copies hold the pinned bytes, take the marker's digests from the writes, and hash the tree's package files once per plan; verify with a host test that unchanged modules are linked, a damaged copy is not, and the marker is the one a full copy writes.

## 5. Smaller items

- [x] 5.1 Hash the update archive while downloading it and unpack it in one checked pass; verify with a lifecycle test that an archive with a member outside the bundle, another root, a link, or no `install.sh` leaves nothing behind.
- [x] 5.2 Write `vo_auto_update_state.json` only when its text changes.
- [x] 5.3 Walk the ownership check by name, with a path object only for an entry owned by another user.

## 6. Checks

- [x] 6.1 Run `python3 scripts/check_changed.py` with `.venv-thr`.

## 7. On printers (the user)

These install a build, so they wait for the user. Use `scripts/build_copy_dry_run.sh --host <ip> --install` with a
build from this branch, on an idle printer.

- [x] 7.1 Update timing on a Smart 5 and a Plus 5: install the current release, then this branch, timing the second install from `Installing` to the end of the run log and with `systemd-run --wait -p CPUAccounting=yes` around `./install.sh --yes --plain`. Record wall time and CPU here, before and after. (After only, since a build from before this change can't install over the newer state. 2026-12-09, dev 671f9748 under `systemd-run --wait -p CPUAccounting=yes`: on the Smart 5, over a 6c9ff8f7 build with Valve Oil's Klipper tree replaced, 60.8 s and 45.5 s of CPU, run log 03:45:57 to 03:46:53. On the Plus 5, over the 8a2bf7f dev build, 76.3 s and 38.0 s of CPU, run log 03:45:57 to 03:47:08. A build from before this change can't be installed for the before, since it refuses the newer installed state with "Could not validate previous package version.", and an uninstall would reflash the boards.)
- [x] 7.2 After the install, confirm no compile happened on the first run: `find ~/valve-oil/installer/runtime/__pycache__ -newer ~/valve-oil/install.sh | wc -l` is 0, and `ls ~/valve-oil/installer/package.parsed.json` exists. (2026-12-09, dev 671f9748 on both printers: nothing was compiled on the printer in the folders the builder compiles. `find` counts 124 files, and 11 under `scripts`, only because the builder compiles after it writes `install.sh`. Every one carries the build's time, 03:44:19 to 03:44:28, before the bundle was unpacked, and the 224 compiled files in the archive are the ones on the printer. The only file compiled on the printer was `installer/system/__pycache__/vo_screen_check.cpython-39.pyc`, outside the folders the builder compiles. Both `.parsed.json` twins are there.)
- [x] 7.3 On the enrolled Plus 5, idle, run the hourly reconcile three times before and after the update under the `rchar` wrapper from the review's test plan (`/proc/<pid>/io` every 0.2 s around `sudo systemd-run --wait --pipe -p CPUAccounting=yes --working-directory=/home/qidi/valve-oil /home/qidi/valve-oil/auto-update.sh --run`), only while the Updates screen shows nothing waiting. Expect `rchar` down by about 400 MB and CPU down by 1 s or more. (After only, since a build from before this change can't install over the newer state. Plus 5, 2026-12-09, dev 671f9748, enrolled, the experimental channel off for the runs so nothing waited: three reconciles used 18.4, 17.4 and 18.9 s of CPU in 34.8 to 36.4 s. The kernel has no `/proc/<pid>/io`, so reads were summed from `strace`: 272.3 MB each run, QIDI's touchscreen app read once (87.4 MiB), the installed services program twice and the bundle's copy once, and each of QIDI's Box modules and its tree copy once. design.md's read counts give about 410 MB more for the build before.)
- [x] 7.4 On an update between two builds of this branch with different versions, note `stat -c %i ~/vo-klipper/klippy/extras/box_stepper.so` before and after. The same inode means the module was linked, not written again. Klipper must start on Valve Oil's tree afterwards. (Smart 5, 2026-12-09: the update from a 6c9ff8f7 build to dev 671f9748 installed a new Valve Oil's Klipper tree, whose own files, `webhooks.py` among them, were written at 09:46Z with new inodes. All 22 of QIDI's compiled modules kept the inodes and times of the tree installed at 08:35Z, `box_stepper.so` inode 650559 among them, with one link each once the replaced tree was removed. Klipper started on Valve Oil's tree, which `.vo_klipper_status.json` reads as running.)
- [x] 7.5 Check-only hourly check CPU before and after (`./auto-update.sh --run --check-only` under the review's `getrusage` one-liner, five runs each); expect about 4 s less. (Plus 5, 2026-12-09, dev 671f9748, five runs each, alternating: with the twins in place a check used 4.88 to 5.34 s of CPU, median 5.17 s, in 8.6 s. With the two `.parsed.json` files moved aside, so the check reads the YAML as the build before did, it used 8.03 to 8.75 s, median 8.35 s, in 11.6 to 12.7 s. That is 3.2 s less, against about 4 s expected.)
