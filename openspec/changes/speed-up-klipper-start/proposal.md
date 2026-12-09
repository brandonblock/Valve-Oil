## Why

Klipper takes 21 s on the Smart 5 and 24 s on the Plus 5 from `Start printer at` to its first board connection, at boot, at every service restart, and at each install or update that restarts it. A performance review measured where it goes on both printers. About 16 to 17 s is Jinja2 compiling the same 220 or so G-code templates again, which `RESTART`, `FIRMWARE_RESTART`, and `SAVE_CONFIG` pay too. Parsing the C helper's declarations with pycparser costs 1.2 to 1.3 s and about 4 MB for the life of the process. Valve Oil's Klipper imports `requests` and `urllib.request` for code that never runs. The first start after an install compiles the whole tree's bytecode, about 7 s. On QIDI's Klipper, `vo_klipper_fixes` tokenizes 23 functions to check their source, about 0.3 s. While printing with phase correction on, each corrected step divides where it could multiply.

## What Changes

- A module in Klipper's virtualenv, imported by a path file before Klipper reads its configuration, keeps each compiled template in memory and in `~/printer_data/.vo_klipper_jinja_cache`. `vo_klipper_fixes` saves the file once Klipper is ready, when the start compiled anything. QIDI's Klipper and Valve Oil's both use it. Uninstall removes the module, the path file, and the cache.
- Install compiles Valve Oil's Klipper tree with Klipper's Python while staging it.
- Valve Oil's Klipper loads its C declarations already parsed, from a module `scripts/build_klipper_chelper.py` makes with cffi in the printers' toolchain container. A digest of the declarations guards it, and without a match Klipper parses them as before.
- Valve Oil's Klipper no longer imports `requests`, `urllib.request`, QIDI's unused `box_detect`, or `pyudev` at start, and doesn't run `git` in a tree that has no repository.
- `vo_klipper_fixes` cuts each function by its indentation before it falls back to `inspect.getsource`. A cut whose hash is the expected original is that function's whole source, so it decides as before.
- The launcher makes its launch id with `os.urandom` and imports `hashlib` only when a file's time changed. `vo_klipper` writes its ready acknowledgement, with its `fsync`, on its own thread.
- Phase correction keeps the reciprocals of its speed table's steps and ramps, and starts each table search at the last segment found.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `installer-lifecycle`: the template cache in Klipper's virtualenv and its removal, the tree's bytecode at install, and the tree's prepared C declarations.

## Impact

- `installer/system/vo_klipper_jinja_cache.py`, `installer/runtime/klipper_jinja_cache.py`, and two guarded files in `installer/runtime/system_optimizations.py`.
- `installer/klipper/extras/klipper_fixes.py` (template save, source checks), `klipper_switch.py`, `installer/system/vo_klipper_launch.py`.
- `installer/runtime/klipper_tree.py` (bytecode, new library and sources digest), `scripts/build_klipper_chelper.py`, `installer/system/klipper_tree/c_helper.so`.
- Valve Oil's Klipper: `klippy/klippy.py`, `klippy/util.py`, `klippy/chelper/__init__.py`, `klippy/chelper/_chelper_cdef.py`, `klippy/chelper/phase_shift.c`, `klippy/extras/save_variables.py`, `klippy/extras/ai_func_manager.py`.
- `docs/under-the-hood.md`, `CHANGELOG.md`, and tests.
