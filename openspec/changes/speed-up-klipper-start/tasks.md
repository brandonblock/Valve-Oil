## 1. Template cache

- [x] 1.1 Add `vo_klipper_jinja_cache.py` (wrap `Environment.compile`, keyed load and save, checksum) and its runtime module with the module and path-file guarded files, and remove the cache file with the module.
- [x] 1.2 Save the cache from `vo_klipper_fixes` at `klippy:ready` on both Klippers, and log how many templates were compiled.
- [x] 1.3 Tests: every template of every printer's stock and Valve Oil configuration compiles to the same code and renders the same through the cache and from its file, on Jinja2 2.11.3 and 3.1. Syntax errors, damaged or foreign files, other environments, and pruning on save. Install and uninstall in the system optimization flow.

## 2. Start-up imports and checks

- [x] 2.1 Valve Oil's Klipper: drop `requests` from `save_variables.py`, import it inside `ai_func_manager`'s unreachable code, drop `box_detect`, `pyudev`, `shutil`, and `configparser` from `klippy.py`, and skip `git` without a repository.
- [x] 2.2 `klipper_switch.py`: import `urllib` where the switch request runs, and write the ready acknowledgement on its own thread.
- [x] 2.3 Launcher: `os.urandom` launch id, `hashlib` only when a file's time changed.
- [x] 2.4 `klipper_fixes.py`: cut by indentation before `inspect.getsource`, with a test over every function in Valve Oil's tree that a cut matching a function's whole source is that function's source.

## 3. Valve Oil's Klipper tree

- [x] 3.1 Compile the tree with Klipper's Python while staging it, ignoring failures; test that the tree stays current and starts.
- [x] 3.2 `chelper`: load `_chelper_cdef.py` when its digest matches `defs_all`, else parse as before. `scripts/build_klipper_chelper.py` makes it in the build container and checks it.
- [x] 3.3 `phase_shift.c`: reciprocals and the search hint. Compare step streams with phase correction on at 60, 150, 200, and 400 mm/s.
- [x] 3.4 Rebuild `c_helper.so` and update its hash, size, and sources digest.

## 4. Printers

- [x] 4.1 Smart 5 (Valve Oil's Klipper) and Plus 5 (QIDI's Klipper), idle, before (origin/dev build) and after: three Klipper service restarts each, `Start printer at` to `Starting serial connect`, time to ready, and RSS and PSS once ready, then one `RESTART` and one `FIRMWARE_RESTART`. Put both back on an origin/dev build afterwards.
- [ ] 4.2 Plus 5 with phase correction calibrated and on: the same 10-minute print before and after, reading the `stepper_x` and `stepper_y` threads' CPU from `/proc` over a fixed 5 minutes of infill. Expect at least 3% less, with the same `vo_klipper_health` and step-loss lines. Needs motion, so the operator starts it.
- [ ] 4.3 Max 4 on Valve Oil's Klipper: one start, one `RESTART`, and one `FIRMWARE_RESTART` with Box modules loaded, checking `klippy.log` for `G-code templates` lines and no new errors.

## 5. Release

- [x] 5.1 `CHANGELOG.md` and `docs/under-the-hood.md`.
- [x] 5.2 `python3 scripts/check_changed.py`.
