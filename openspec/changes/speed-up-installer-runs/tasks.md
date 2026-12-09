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

- [ ] 7.1 Update timing on a Smart 5 and a Plus 5: install the current release, then this branch, timing the second install from `Installing` to the end of the run log and with `systemd-run --wait -p CPUAccounting=yes` around `./install.sh --yes --plain`. Record wall time and CPU here, before and after.
- [ ] 7.2 After the install, confirm no compile happened on the first run: `find ~/valve-oil/installer/runtime/__pycache__ -newer ~/valve-oil/install.sh | wc -l` is 0, and `ls ~/valve-oil/installer/package.parsed.json` exists.
- [ ] 7.3 On the enrolled Plus 5, idle, run the hourly reconcile three times before and after the update under the `rchar` wrapper from the review's test plan (`/proc/<pid>/io` every 0.2 s around `sudo systemd-run --wait --pipe -p CPUAccounting=yes --working-directory=/home/qidi/valve-oil /home/qidi/valve-oil/auto-update.sh --run`), only while the Updates screen shows nothing waiting. Expect `rchar` down by about 400 MB and CPU down by 1 s or more.
- [ ] 7.4 On an update between two builds of this branch with different versions, note `stat -c %i ~/vo-klipper/klippy/extras/box_stepper.so` before and after. The same inode means the module was linked, not written again. Klipper must start on Valve Oil's tree afterwards.
- [ ] 7.5 Check-only hourly check CPU before and after (`./auto-update.sh --run --check-only` under the review's `getrusage` one-liner, five runs each); expect about 4 s less.
