# Open THR firmware

This builds the toolhead board (THR) firmware from Klipper's source. One image serves every supported printer, with either Valve Oil's Klipper or QIDI's. The design and what is proved are in [`openspec/changes/archive/2026-12-22-open-thr-firmware/`](../../openspec/changes/archive/2026-12-22-open-thr-firmware/design.md).

- `klipper.patch` changes Klipper for this board. The base is the commit QIDI's own Klipper is built on.
- `qidi_thr.c` answers the load cell commands QIDI's Klipper modules send. It is written from the protocol, not from QIDI's code.
- `thr.config` is Klipper's build configuration.
- `open-valve-oil.5.bin` is the image. The release bundle carries it with the sources above, and the [THR manifests](../README.md#the-manifests) pin it.

## Build and check

The build needs Docker. The output directory must not exist.

```bash
python3 scripts/build_open_thr_firmware.py --output-dir dist/thr-open
```

It fails when the image isn't the one whose checksum it records. After changing a source here, give the image the next version in both manifests with its size and checksum, list the old one as `superseded`, and commit the new image in place of the old one.

The check needs the virtual environment from [`firmware/README.md`](../README.md#check-it) and [QIDI's Max 4 release](https://github.com/thelegendtubaguy/Qidi-Max4-Defaults/releases/tag/qidi-max4-firmware-01.01.07.01-0cc97445e77295116adaa665ff463e77608d4929520bd7cd46e732fbb0a6ecf2).

```bash
.venv-thr/bin/python scripts/check_open_thr_firmware.py \
  --image dist/thr-open/klipper.bin \
  --stock-archive QD_MAX4_01.01.07.01_20261016_Release.zip
```

It runs this image and QIDI's in emulation and compares them. CI runs it on the committed image and doesn't build one.

## Transfers and recovery

`scripts/check_thr_flashing.py` and `scripts/check_thr_recovery.py` check transfers and recovery with this image. Give them the manifest for the stock image, `--stock-image`, `--patched-image firmware/thr-open/open-valve-oil.5.bin`, and a captured `--bootloader-backup`. CI has no captured bootloaders, so run both here after a change to the transfer tool.
