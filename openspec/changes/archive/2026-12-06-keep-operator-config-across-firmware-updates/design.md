# Design

## Context

The flow lives in `installer/runtime/firmware_update.py`. Before the first `dpkg -i`, `_soc` captures the `SAVE_CONFIG` block (`saved_calibration.capture`) into the update record and makes the `vo-before-install` config backup zip. After every `dpkg -i`, `_restore_calibration` puts the block back into QIDI's new `printer.cfg` and repairs `saved_variables.cfg`. The boards step and the install for the new firmware run after that.

QIDI's `preinst` runs `rm -rf config/klipper-macros-qd`. It then runs `find config -type f` and deletes every file whose basename isn't `timelapse.cfg`, `saved_variables.cfg`, `MCU_ID.cfg`, `fluidd.cfg`, `saved_variables.cfg.bak` or `motion_accuracy_calibration.json`. Then it removes empty directories and unpacks its stock config tree. `find -type f` doesn't follow or delete symlinks, so links such as `KAMP` and `fluidd.cfg` survive (`openspec/observations/qidi-platform.md`).

Since #531 the config backup holds links as links, and QIDI's package isn't installed without it. `_soc` takes it once, before the first `dpkg -i`, and records its path. Only the install after the update prunes backups, and it runs after the carry.

The install that follows the update classifies each `patches.set_options` target with `classify_install_patch`. The expected value gets Valve Oil's value. Any value that's neither expected nor desired, nor a known earlier Valve Oil value, is `USER_MODIFIED` and left alone. So a carried operator value survives the install with no change there.

## Goals / Non-Goals

**Goals:**
- Carry from the config backup the update already takes, without a second copy of the config folder.
- Merge per file and per option against QIDI's stock config for the replaced firmware, keeping the new file's text and order wherever the operator changed nothing.
- Never mistake Valve Oil's own edits for the operator's.

**Non-Goals:**
- Carrying removals of QIDI's stock sections or options. This is reported only, because QIDI's compiled code may look up objects the new firmware's config defines.
- Merging files that aren't Klipper or Moonraker config.
- Updates the operator installs outside Valve Oil.
- Links. `preinst` deletes only regular files, so links stay where they were.

## Decisions

### Source: the config backup taken before QIDI's package

The carry reads the backup whose path the update record holds (`config_backup`). It takes the backup's regular files that `preinst` deletes: every file under `klipper-macros-qd/`, which it removes with `rm -rf`, and every other file whose name isn't on its keep list. Links in the backup are left out, since `preinst` doesn't delete them. A resumed update carries from the same backup, taken before QIDI's package first ran, so it never carries QIDI's files. An update with no backup recorded carries nothing.

Alternative considered: a separate capture zip beside the update record. Rejected once #531 made the backup hold links and made the update stop without it. A second copy would double the config folder's disk use for nothing.

### The reference is QIDI's stock config for `from_firmware`

That is `installer/stock/qidi-<printer>-defaults/firmwares/<from_firmware>/config/`, which the bundle already ships (`openspec/contracts/stock-config.json`). Comparing with the new firmware's files instead would treat every default QIDI changed as an operator edit. A release updates only from firmware it supports, and each supported firmware has a snapshot. A check asserts this, so a missing snapshot only happens through an outside-installed QIDI firmware, which the "not carried" path reports.

### Classify each backed-up file

| File in the backup | Old stock | New config | Outcome |
|---|---|---|---|
| Valve Oil's (`vo_*`, `vo-*`, earlier `tltg_*`, `tltg-*` names) other than files in its results folders `vo_bed_soak/` and `vo_shaketune/`, `box.cfg` (QIDI's Box code writes it; the boards step reseeds it), Klipper's `printer-YYYYMMDD_HHMMSS.cfg` backups, Moonraker's `.moonraker.conf.bkp`, earlier releases' `*.qidi-orig` copies | any | any | skipped |
| not in stock, including Valve Oil's results folders | absent | absent | written back as it was |
| not in stock | absent | present | Klipper/Moonraker config: merged against an empty stock file; otherwise QIDI's kept and reported |
| same bytes as stock | present | any | nothing to do |
| differs from stock, `.cfg`/`.conf` (Klipper and Moonraker config) | present | present | merged |
| differs from stock | present | absent | reported (QIDI dropped the file) |
| differs from stock, other type | present | any | reported |

`printer.cfg` is merged on its body only, the text before `SAVE_CONFIG`'s header. The block is `saved_calibration.restore`'s, which runs next and now finds the carried sections in `_config_sections`.

### Merge on Klipper's own reading of the file

A small parser reads sections the way Klipper's `configfile` does:
- `RawConfigParser(strict=False, inline_comment_prefixes=('#', ';'))`
- option names lower-cased
- continuation lines belong to the option above
- a repeated section merges, with the later value winning

It also keeps each section's raw lines and where they sit in the file. Values are compared after stripping inline comments and surrounding whitespace on each line, so reformatting and comments alone are never operator changes.

The operator's changes are the stock-vs-replaced differences, minus Valve Oil's:
- an added section, except `include` lines Valve Oil adds (`install.ensure_lines`, earlier names' includes)
- an option added to a stock section, or changed from stock, unless its value is one Valve Oil sets for that target. That covers `patches.set_options` desired values in every variant, plus each `patch_ledger` desired value in the replaced install's `vo_state.yaml`, read from the backup.
- a section or option missing from the replaced file is reported when the new firmware's file still has it, unless a `patches.delete_sections` target removed it, or Klipper's SAVE_CONFIG commented the option out of the body because the replaced file's SAVE_CONFIG block sets it. Those are silent.
- an option QIDI's own software rewrites is never the operator's. Its webcam service writes the camera's `device` into `crowsnest.conf` at boot.

Applying the changes to the new file, in its text:
- a changed or added option in a section the new file has replaces that option's lines in the section's last occurrence, or goes after its last option.
- an added section is appended whole, with its own comments, after the body under one `# Kept from before QIDI firmware <version> was installed` comment, in the order it had.
- an option in a section the new file lacks isn't applied and is reported.

The file is written with `atomic_write_text` only when something changed.

Alternative considered: a three-way text merge (diff3). Rejected because it conflicts on reordered or reformatted QIDI files and can't tell Valve Oil's edits from the operator's.

### Reporting

The carry returns carried and not-carried items, worded like `Restore.summary()` (`printer.cfg [skew_correction]`, `moonraker.conf [spoolman] server`, `your file macros.cfg`). `_restore_calibration` puts that summary first in `calibration_result`, which the installer output, the Valve Oil section and the status service already show. A not-carried list ends with the backup path. If many files come back, it gives their count and the first few names.

## Risks / Trade-offs

- [An operator value that the new firmware can't use, such as a renamed pin, stops Klipper after the update] → It's reported as carried, the backup holds the previous files, and the install for the new firmware reports Klipper's error as it does for any config error. Carrying deliberate edits is what the operator asked for.
- [A QIDI macro the operator edited replaces QIDI's newer version of that macro] → The same reporting applies. The macro's name is listed as carried.
- [A new kind of file Valve Oil or QIDI generates in `config/` gets restored as the operator's] → Restoring a stale generated file is the failure mode, and the skip list is one place to extend. Tests run the carry on QIDI's stock Max 4 configs, and the parser on every stock config file of every printer.

## Migration Plan

None. The carry runs for firmware updates started by a release that has it. An update already recorded by an earlier release continues under that release's rules (`_foreign`).
