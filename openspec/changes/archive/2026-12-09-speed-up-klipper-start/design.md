## Context

The performance review of 2026-12-08 measured Klipper's start on the idle Smart 5 (Valve Oil's Klipper) and Plus 5 (QIDI's). The config-load phase, `Start printer at` to the first `Starting serial connect`, was 21 s and 24 s. Compiling the printers' own 216 and 219 templates with `from_string` took 16.3 s and 17.1 s of CPU, and loading the same code from marshal took 64 ms.

## Decisions

### Where the template cache hooks in

`gcode_macro` compiles with `env.from_string`, which calls `Environment.compile`. The cache wraps `jinja2.Environment.compile` for the whole process, so it covers QIDI's `gcode_macro`, Valve Oil's, and the display templates without changing either tree. It has to be in place before Klipper loads its first template. `vo_klipper_fixes` loads too late, since `vo-macros/*.cfg` is included after `klipper-macros-qd/*.cfg` and sections load in file order. A `.pth` file in Klipper's virtualenv runs before `klippy.py` imports anything. The module activates only in a process whose script is `klippy/klippy.py`, so other users of that Python pay one small import.

It follows the Moonraker fixes module's pattern, a module file and a path file in the virtualenv as guarded files, with the path file applied only once the module is current. Klipper writes the cache file itself, so uninstall removes it with the module.

### What the cache is keyed by

The code a template compiles to depends on its text and on the environment's delimiters, whitespace options, `optimized`, filters, tests, extensions, `finalize`, `autoescape`, and code generator. The cache keys on the text and the options Klipper sets, and only takes plain `jinja2.Environment` objects with the default filters and tests and none of the rest, which is how both Klippers make theirs. The file is keyed by the Jinja2 version and Python's bytecode magic number, and its payload carries a SHA-256 checked before `marshal.loads`, since unmarshalling damaged code could crash the interpreter. Only successful compiles are kept, so syntax errors are raised from Jinja2 as before.

Each save writes only the templates used since the last save, so edited macros don't accumulate, and only after a start that compiled something, so a warm start writes nothing. Saving happens from `klippy:ready`, the first point where every section has loaded.

### Prepared C declarations

cffi's out-of-line ABI mode writes a Python module that holds the parsed declarations and needs only `_cffi_backend`. The module is the same for cffi 1.14.5 (Debian bullseye, which the build container installs) and 1.14.6 (the printers' virtualenv), and the same from pycparser 2.20 and 2.21. It records a SHA-256 of `defs_all`, and `chelper` uses it only when that matches, so a declaration edited without rebuilding falls back to parsing instead of calling with stale signatures. It is part of the chelper sources digest, and the launcher's rule that `c_helper.so` is the newest file in its folder still holds because staging sets the library's time last.

### Source checks on QIDI's Klipper

`inspect.getsource` runs the tokenizer over each function. Cutting a function's lines by indentation gives inspect's text for 2,775 of 2,777 functions in each of QIDI's three trees, and for all 23 that `vo_klipper_fixes` checks. When the cut's hash equals the expected original, the cut is that original's complete source followed by a line that ends the block, so `inspect.getsource` would return the same text. Any other cut goes to `inspect.getsource`, so the decision is the same either way.

### Phase correction

Multiplying by a stored reciprocal is not always bit-equal to dividing. In a 120 s CoreXY run with phase correction on, the step streams were identical at 60, 150, and 200 mm/s, and at 400 mm/s 2 of 418,464 `queue_step` messages differed by one clock tick. The search hint gives the same segment as the search from the start for ascending speeds, which `phase_correction.py` requires.

## Risks

- A template cache that returned wrong code would change every macro. The tests compare each template of every printer's stock and Valve Oil configuration, compiled through the cache and loaded back from its file, with Jinja2's own compile, as code objects and as rendered output, on Jinja2 2.11.3 and 3.1.
- A cache file is code Klipper runs. It lives in `~/printer_data`, outside Moonraker's file roots, written by the Klipper user with mode 0600, the same trust as `printer.cfg`.
