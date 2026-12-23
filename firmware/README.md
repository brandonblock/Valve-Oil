# THR firmware

Valve Oil's toolhead board (THR) firmware is `open-valve-oil.5`, built from Klipper's source in [`thr-open/`](thr-open/README.md). Every supported printer gets the same image, on every admitted bootloader. Its SHA-256 is `39a0d71b217bcd84c11181b2a45dabaf6f91a946f6298d326d8913d043ed9e9e`. What it does differently from QIDI's is in [Toolhead board firmware](../docs/firmware.md#toolhead-board-firmware), and why it is built this way is in its [design](../openspec/changes/archive/2026-12-22-open-thr-firmware/design.md).

## The manifests

There is one manifest for each of QIDI's THR images, which is what a printer goes back to: [`thr-02.02.01.08.json`](thr-02.02.01.08.json) for the Max 4, Plus 5, and Q2, and [`thr-02.02.01.09.json`](thr-02.02.01.09.json) for the Smart 5. Each holds:

- QIDI's image, by size, version, and SHA-256;
- the image to flash, the same in both, and the QIDI firmware it is flashed on (`targets`);
- the earlier images a printer can still hold (`superseded`): `open-valve-oil.4`, `open-valve-oil.2`, `open-valve-oil.1`, and the images Valve Oil made by patching QIDI's;
- `original_bytes`, QIDI's own bytes where any of those patches changed them.

The patched images aren't built anymore. A printer that holds one moves to the open image. The flash needs QIDI's image to fall back to, and when no copy is in the THR firmware backups or `~/update`, it is rebuilt from the image on the board by putting `original_bytes` back. The result is used only when its SHA-256 is that of QIDI's image.

| Earlier image | Reports | SHA-256 |
|---|---|---|
| `open-valve-oil.4` (dev builds only) | `open-valve-oil.4` | `68a9666b…` |
| `open-valve-oil.2` (never released) | `open-valve-oil.2` | `f0680f70…` |
| `open-valve-oil.1` (test printers only) | `open-valve-oil.1` | `4e37808f…` |
| `max4-thr-valve-oil-v2` | `02.02.01.08-valve-oil.2` | `7c53a555…` |
| `max4-thr-valve-oil-v1` | `02.02.01.08-valve-oil.1` | `b6e39b1d…` |
| `max4-thr-lis2dw-fifo-v1` | `02.02.01.08`, as QIDI's | `9d2360ba…` |
| `smart5-thr-valve-oil-v2` | `02.02.01.09-valve-oil.2` | `ba06360e…` |
| `smart5-thr-valve-oil-v1` | `02.02.01.09-valve-oil.1` | `aec05626…` |

All of them read the accelerometer correctly, so a printer that moves from one of them keeps its input shaper calibration. A printer that moves between QIDI's image and any of Valve Oil's needs a new one.

## Check it

`scripts/check_firmware.py` downloads QIDI's Max 4 release and runs the image's own checks, the transfer checks, and the Box and mainboard checks. CI runs it. Install the checking dependencies first:

```bash
python3 -m venv .venv-thr
.venv-thr/bin/python -m pip install -r firmware/check-requirements.txt
.venv-thr/bin/python scripts/check_firmware.py
```

How the installer flashes the image, and how an interrupted flash is finished, is in [THR-only operations](FLASHING.md). The installer flashes it on the QIDI firmware that `targets` names, and on an older one only after its QIDI firmware update.

## Restore the stock THR firmware

`./thr-firmware.sh restore` puts QIDI's stock THR application back, from any of Valve Oil's THR images. Run it on the printer over SSH as `qidi`:

```bash
cd ~/valve-oil
./thr-firmware.sh restore
```

It asks you to type `FLASH` and needs an idle printer with every heater target at zero, or Klipper stopped with an error or shutdown, as when the THR doesn't connect. It reads the THR, writes QIDI's application through the same recovery-mode transfer an install uses, and reads the board back, and it has finished when it says `THR firmware verified`. Klipper and the touchscreen stop while it runs and start again afterwards. It works the same on a printer Valve Oil was uninstalled from, for an uninstall that couldn't put QIDI's firmware back, and there it also removes the startup rescue files the write needed once the THR is verified.

[Uninstall](../docs/install.md#uninstall) runs the same restore first. Configuration restore (`restore.sh`) and Valve Oil's QIDI firmware update don't restore THR firmware. While Valve Oil is installed, the next install, or the next update check with automatic updates on, flashes Valve Oil's again.

Keep printer power on until it finishes. If the write is interrupted, turn the printer off and on, or run `./thr-firmware.sh restore` again, and the restore is finished first (see [Interrupted transfers](FLASHING.md#interrupted-transfers)).

### A THR with no backup of QIDI's firmware

`restore` takes QIDI's application from the backups under `~/printer_data/.vo_thr_firmware_backups/`, which every flash saves, or from `~/update`, or rebuilds it from one of the earlier patched images. Only a THR on the open image whose backups were deleted has none of these, and `restore` then stops before changing anything. Copy QIDI's THR image from the [`QD_MAX4_01.01.07.01_20261016_Release.zip`](https://github.com/thelegendtubaguy/Qidi-Max4-Defaults/releases/download/qidi-max4-firmware-01.01.07.01-0cc97445e77295116adaa665ff463e77608d4929520bd7cd46e732fbb0a6ecf2/QD_MAX4_01.01.07.01_20261016_Release.zip) release archive into `~/update`, then run `restore` again:

```bash
mkdir -p ~/update
unzip -o QD_MAX4_01.01.07.01_20261016_Release.zip QD_MAX4_THR_02.02.01.08_20260303.bin -d ~/update
```

`restore` checks the image's SHA-256 against the THR manifest, so a wrong or damaged file is never written.

The Smart 5's image is `S5_THR_02.02.01.09_20260520.bin`, in `S5_01.01.02.01_20261016_Release.zip` from the [Smart 5 release archive](https://github.com/thelegendtubaguy/Qidi-Smart5-Defaults/releases/tag/qidi-smart5-firmware-01.01.02.01-5677f126716aaa0c084c02a787145bc911cd346badd87cca350cecaeebbc041e).

### After the restore

Confirm Klipper is ready before printing. The restore does not change `printer.cfg`. Installer versions before 26.11.03.1 saved a `printer.cfg` in the `thr-…` folder, the copy from before they cleared input shaper calibration; do not copy it over the current file, because that discards every configuration change made since. Run input shaper calibration again, since the saved one was measured with Valve Oil's THR firmware. If `restore` fails, or the THR doesn't come back, keep the printer powered on and follow [THR-only operations](FLASHING.md).
