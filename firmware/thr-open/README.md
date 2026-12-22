# Open THR firmware prototype

**Don't flash this. It has only run on one Plus 5 and one Smart 5, and Valve Oil's installer doesn't bundle, offer, or accept it.** The THR firmware Valve Oil installs is QIDI's image with the fixes in [`firmware/README.md`](../README.md).

This builds a toolhead board (THR) firmware from Klipper's source instead of patching QIDI's image. One image is meant for every supported printer, with either Valve Oil's Klipper or QIDI's. The design, what is proved, and the hardware test plan are in [`openspec/changes/open-thr-firmware/`](../../openspec/changes/open-thr-firmware/design.md).

- `klipper.patch` changes Klipper for this board. The base is the commit QIDI's own Klipper is built on.
- `qidi_thr.c` answers the load cell commands QIDI's Klipper modules send. It is written from the protocol, not from QIDI's code.
- `thr.config` is Klipper's build configuration.
- `stock-02.02.01.08.json` and `stock-02.02.01.09.json` are the transfer tool's manifests for the image, one for each QIDI image a printer goes back to. The second is the Smart 5's.

## Build and check

The build needs Docker. The output directory must not exist.

```bash
python3 scripts/build_open_thr_firmware.py --output-dir dist/thr-open
```

It fails when the image isn't the one whose checksum it records. After changing a source here, update the image's size and checksum in both manifests, and its version when a printer has run the old one.

The check needs the virtual environment and QIDI's Max 4 release from [`firmware/README.md`](../README.md#verify-the-package).

```bash
.venv-thr/bin/python scripts/check_open_thr_firmware.py \
  --image dist/thr-open/klipper.bin \
  --stock-archive QD_MAX4_01.01.07.01_20261016_Release.zip
```

It runs this image and QIDI's in emulation and compares them. CI doesn't build or check the prototype.

## The way back

The transfer tool writes this image only while recovery is armed, which makes the next power-on put QIDI's image back whatever the THR holds. [Armed recovery](../FLASHING.md#armed-recovery) says how that works and what it can't do. Test only in the order of the [hardware test plan](../../openspec/changes/open-thr-firmware/tasks.md).

`scripts/check_thr_flashing.py` and `scripts/check_thr_recovery.py` check transfers and recovery with this image. Give them the manifest above that matches the stock image, `--stock-image`, `--patched-image dist/thr-open/klipper.bin`, and a captured `--bootloader-backup`.
