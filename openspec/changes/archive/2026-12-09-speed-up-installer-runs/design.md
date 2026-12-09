# Design

## Measurements

Plus 5 (Python 3.9.2, idle, `nice -n 19`, the runtime in `/dev/shm`), five runs each, medians:

| What | Before | After |
|---|---|---|
| `load_manifest` of `package.yaml` | 3.58 s CPU (YAML) | 0.16 s (twin, with its hash check and `parse_manifest`) |
| `load_supported_upgrade_sources` | 0.59 s | 0.022 s |
| `import installer.runtime.cli`, first run of a new bundle | 7.39 s CPU, 40.5 MB max RSS | 3.78 s, 24.9 MB (the bundle's compiled files) |
| Listing the 65 MB update archive before unpacking it (`getmembers`), a pass the update no longer makes | 6.1 s CPU | none |

Times each file is read by a no-change reconcile and by a no-change install (the same counts in both):

| File | Size on a Plus 5 | Reads before | Reads after |
|---|---|---|---|
| QIDI's touchscreen app | 91.6 MB | 3 | 1 |
| vo-services program | 8.0 MB | 20 | 2 |
| Fluidd build | 16.6 MB | 4 | 1 |
| Valve Oil UI build | 4.0 MB | 3 | 1 |
| Moonraker speedups | 14.5 MB | 3 | 1 |

At the printers' sizes that is about 410 MB less read per enrolled hourly reconcile and per install, 270 MB of it
SHA-256 at the measured 227 MB/s, so about 1.2 s of hashing plus 18 reads and compares of the 8 MB program.

## Decisions

### The manifest's twin is checked against the YAML text, not trusted

The builder writes `<name>.parsed.json` after the last change to the bundled YAML (`pin_valve_oil_ui`). It holds
`yaml.safe_load`'s result and the SHA-256 of the YAML text, and the build refuses a YAML that JSON can't carry exactly
(a date, a key that isn't a string). The loader reads the YAML text as before, hashes it (82 KB, under a millisecond on
the printer), and uses the twin only when the hashes match. The YAML stays the only source, a checkout has no twins,
and vo-services still watches `package.yaml`'s modification time. The parse cache is keyed on the text, as it was.

### Compiled files tied to the source's time and size, not its hash

`compileall --invalidation-mode checked-hash` makes a file Python checks by hashing its source at every import. On the
Plus 5 that cost 0.05 to 0.45 s more than timestamp files in eight interleaved runs (median about 0.1 s), on every
installer process. Timestamp files are what Python writes on the printer itself today after the first run, and need the
source's modification time and size to survive. The archive keeps modification times, tarfile and tar restore them,
and `copytree` keeps them, so the files are valid on the printer; the smoke test checks each one against its unpacked
source. Where they aren't, Python compiles as it does today. The compile needs Python 3.9, since a file from another
version has another name and the printer ignores it. CI lists 3.9 beside 3.11 in `setup-python` and passes
`--pyc-python python3.9`; a local build without 3.9 ships sources only and says so.

### Digests are kept only between writes of one run

`file_digest.begin()` at the start of the host-changes loop and `end()` after it (or on any failure, before the
rollback). A digest is served again only for the same path with the same device, inode, size, and modification and
change times, read as unchanged across the hash. `forget()` runs at every host journal write and settle, which come
before and after each operation's change to the host, and after the Fluidd and DNS retirements, which write without a
journal. Before the journal an operation writes only to new staging and backup paths. The rollback, postflight checks
outside the loop, and every other caller read the file as before. A digest cache across runs (keyed on the same stat
fields) was left out, since it would trust the stat fields for QIDI's files between hourly checks where a content check
runs today.

### Linking QIDI's modules from the replaced tree

`klipper_tree.stage` is given the installed tree when the plan found it outdated. For each QIDI module it links the
replaced tree's copy only when that tree's marker records the pinned SHA-256 for it, both QIDI's file and the copy are
regular files of the pinned size, both hash to the pin now (QIDI's from the digest the plan's check just made), and
QIDI's file kept its modification time. Otherwise it copies as before. A copy that went bad on the disk is therefore
never carried into the new tree. The trees share the file until the replaced one is removed at the end of the
transaction; nothing writes a tree's files in place, and a rollback renames the replaced tree back. Postflight still
hashes every file of the new tree.

### One pass over the update archive

`_download_archive` hashes as it writes and `_verify_archive_checksum` takes that digest. `_extract_validated_archive`
opens the archive as a stream (`r|gz`) and hands `extractall` a generator that validates each member before it is
yielded, so no unsafe member is written. The check for `install.sh` runs after the last member; a failure removes the
run's folder, with whatever was unpacked, as before.

## Left out

- `install-latest.sh` lists the archive twice before unpacking it. Taking the names from the verbose listing needs
  parsing `tar -tv` output that differs between tar implementations, for one manual install per printer.
- Batching the six `systemctl is-enabled`/`is-active` runs into one `systemctl show` would change how a missing or
  SysV unit reads, which needs checking on the printers' systemd first.
- Lazy imports in `cli.py`. The hourly check needs the heavy modules anyway (about 0.2 s), and `addons.sh list` runs
  only when vo-services sees its inputs change.
