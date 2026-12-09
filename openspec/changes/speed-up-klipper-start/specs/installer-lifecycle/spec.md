## MODIFIED Requirements

### Requirement: Valve Oil's Klipper beside QIDI's
Normal install and update SHALL install the package's Klipper tree (`klipper/`, upstream Klipper v0.14 with QIDI's changes) as its own directory beside QIDI's untouched `~/klipper`, for printer firmware whose QIDI compiled modules are listed in the manifest, and SHALL start it in place of QIDI's Klipper only when it is chosen and every launch check passes. Install and update SHALL choose it where they install it and no choice was made, independently of optional OS optimization policy.

#### Scenario: The tree is installed for supported firmware
- **WHEN** install or update runs on firmware listed under `system_optimizations.klipper_tree.qidi_modules` and QIDI's live compiled modules match that list
- **THEN** it stages the tree with the printer's overlay, every package extra module, copies of QIDI's compiled modules, and the prebuilt C helper library as the newest file in its directory, writes the tree's marker last, and moves it into place, keeping the replaced tree until the host transaction ends
- **AND** it compiles the tree's Python modules with Klipper's Python before moving it into place, so Klipper's first start on the tree doesn't, and a module that doesn't compile is left for Klipper to report
- **AND** it installs the launcher and the `klipper.service` drop-in that starts Klipper through it
- **AND** QIDI's `~/klipper` is left unchanged

#### Scenario: Valve Oil's Klipper is chosen by default
- **WHEN** install or update finds the tree installed and current for the printer's firmware, and `~/printer_data/.vo_klipper.json` doesn't exist
- **THEN** it writes the choice `{"use": "valve_oil", "source": "default"}` and says so in its output, and Valve Oil's Klipper runs from the next Klipper start
- **AND** an existing choice file, QIDI's choice or one that can't be read included, is left unchanged
- **AND** where the tree isn't installed, no choice is written and QIDI's Klipper runs with no warning

#### Scenario: Compiled copies of the tree's own modules are passed over
- **WHEN** QIDI's `~/klipper/klippy` also holds an unlisted compiled module whose import name the tree has its own Python module for, such as `extras/heater_feng.cpython-39-aarch64-linux-gnu.so` beside the tree's `extras/heater_feng.py`
- **THEN** install, update, and every Klipper start treat QIDI's modules as matching, whatever that file holds, and it isn't copied into the tree or named as not listed in the report
- **AND** an unlisted compiled module the tree has no module of its own for still counts as a difference

#### Scenario: Other firmware or unrecognized units leave QIDI's Klipper in use
- **WHEN** the firmware has no module list, QIDI's live modules differ from it, the tree directory exists without the package marker, or `klipper.service` doesn't start Klipper as `~/klippy-env/bin/python $KLIPPER_ARGS`
- **THEN** the outcome is recorded without failing the install, no drop-in overrides the unit, and QIDI's Klipper runs

#### Scenario: QIDI's modules that differ are reported for an issue
- **WHEN** install or update finds QIDI's live compiled modules differ from the list for a firmware that has one
- **THEN** it writes a report to Klipper's log folder naming the pinned modules missing or changed, the compiled modules not listed, and every compiled module found, each with its size and SHA-256
- **AND** the output names that report and gives a link to the printer-support issue form with the printer, firmware, printer details, and the differences filled in, asking the operator to attach the report
- **AND** a later install or update whose modules match, or on firmware without a list, removes the report

#### Scenario: Each Klipper start picks a tree
- **WHEN** Klipper starts through the launcher
- **THEN** it runs the package tree only when the choice is Valve Oil's Klipper, no QIDI firmware update is pending, and the firmware, QIDI's compiled modules, and the tree's files still match the tree's marker, and fewer than three starts in a row on it went without a ready acknowledgement
- **AND** otherwise, or on any error in the launcher, it runs QIDI's original command unchanged and records why in a status file the operator sees

#### Scenario: Modules added to QIDI's Klipper load in Valve Oil's
- **WHEN** Valve Oil's Klipper loads a config section whose module its tree doesn't have, and QIDI's `~/klipper/klippy/extras` has a Python module or package of that name, linked or copied there by the operator or a third-party installer
- **THEN** it loads that module as one of its own extras, so the section loads as it does on QIDI's Klipper, across updates that replace the tree
- **AND** the tree's own modules are always used over QIDI's, and QIDI's compiled modules are never loaded from there

#### Scenario: The operator switches both ways
- **WHEN** the operator chooses QIDI's or Valve Oil's Klipper in Valve Oil UI or with `VO_KLIPPER USE=`
- **THEN** the status service writes the choice and restarts Klipper through Moonraker
- **AND** it refuses while a print is running or paused, or while an installer run is in progress, and refuses Valve Oil's Klipper while it isn't available or a QIDI firmware update is pending
- **AND** a print that starts between the switch and its restart leaves Klipper running, with the choice saved, and the status says to restart Klipper once no print is running

#### Scenario: Uninstall returns to QIDI's Klipper
- **WHEN** uninstall runs
- **THEN** it removes the drop-in first, then the launcher, then the tree and the choice, status, and acknowledgement files, so QIDI's Klipper starts

#### Scenario: The tree's C helper library is reproducible
- **WHEN** `scripts/build_klipper_chelper.py` builds `klipper/klippy/chelper` with the printers' toolchain
- **THEN** the library and the digest of its sources match the package's pinned build
- **AND** the tree's prepared C declarations are the ones cffi makes from the declarations in `klippy/chelper/__init__.py`

#### Scenario: Klipper starts without parsing its C declarations
- **WHEN** Valve Oil's Klipper opens its C helper library
- **THEN** it uses the prepared declarations when they record a digest of its current declarations, and parses the declarations as before when they don't or can't be loaded

## ADDED Requirements

### Requirement: Klipper's compiled templates kept between starts
Normal install and update SHALL make Klipper keep each G-code template it compiles, in memory across `RESTART`, `FIRMWARE_RESTART`, and `SAVE_CONFIG` and in `~/printer_data/.vo_klipper_jinja_cache` across Klipper starts, for QIDI's Klipper and Valve Oil's alike, independently of optional OS optimization policy, without replacing anything in QIDI's Klipper virtualenv, and SHALL keep the change reversible. A template SHALL run the code Jinja2 compiles from its text.

#### Scenario: Install adds the cache beside QIDI's virtualenv
- **WHEN** QIDI's Python 3.9 Klipper virtualenv exists
- **THEN** the installer adds the cache module to it, and only then a path file that imports it when that Python starts, before Klipper reads its configuration, and Klipper restarts once
- **AND** an existing module or path file that is not the package's is left unchanged and reported

#### Scenario: A start reuses the templates the last one compiled
- **WHEN** Klipper becomes ready after a start that compiled any template
- **THEN** it writes the templates its configuration uses to the cache file, and the next start compiles only templates whose text, Jinja2 version, or Python version differ

#### Scenario: Macro edits and bad cache files
- **WHEN** an operator edits a macro, or the cache file is damaged, truncated, or written by another Jinja2 or Python
- **THEN** Klipper compiles the changed or unreadable templates as it would without the cache, and a template that fails to compile reports the same error and is not kept

#### Scenario: Uninstall removes the cache
- **WHEN** uninstall finds the package's path file and module
- **THEN** it removes the path file, then the module and the cache file, and restarts Klipper, leaving QIDI's virtualenv as it was
