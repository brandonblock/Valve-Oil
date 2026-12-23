# THR firmware changelog

## open-valve-oil.5

- Z homing stops on contact, and when the load cell stops giving usable readings, however long the move has run. From 29.8 s to 59.7 s into a move, `open-valve-oil.4` ignored both. The first touch on the Max 4 and Plus 5 takes that long from about 240 mm of travel, and the bed was driven into the nozzle.

## open-valve-oil.4

- Each sample of an analog pin is the middle one of three conversions, because spikes shorter than 1 µs reach about 0.6% of conversions of the Smart 5's hotend thermistor. A reading takes 0.3 ms longer. The chip's own temperature, the only analog input the other printers use, is read as before.

## open-valve-oil.2

- The THR runs an image built from Klipper's source instead of a patched QIDI image, the same on every printer. The sources are in [`thr-open/`](thr-open/README.md).
- Z homing and probing stop when the load cell gives no usable reading for 10 ms, reads its limit, or loses its configuration.
- A load cell reading that ran into the chip's next update is dropped and taken again.
- An event that is late when it reaches the THR runs and is reported, at most once a second.
- The FIFO fix and the 150 ms limit on waits for the CS1237 are those of the patched images.
- The installer moves a THR from QIDI's image or any earlier Valve Oil image to this one. The patched images below are no longer built.

## open-valve-oil.1

- The first open image, on test printers only. Its single load cell readings could be spoiled.

## max4-thr-valve-oil-v2

- QIDI's waits for the CS1237 load cell's data-ready signal stop after 150 ms. The THR then shuts down with the new reason `CS1237 timeout`, which Klipper reports, instead of hanging until its watchdog resets it. A CS1237 that answers within the limit gives the same results as on QIDI's firmware.
- The CS1237 homing trigger calls `trsync_do_trigger` with interrupts masked, as QIDI's Smart 5 THR `02.02.01.09` does, so a timer can't run partway through it.
- The THR reports `02.02.01.08-valve-oil.2`. The data dictionary adds the `CS1237 timeout` string and is otherwise unchanged. The FIFO fix is unchanged.
- The installer updates a THR with `max4-thr-valve-oil-v1` from QIDI's stock THR image, and `./thr-firmware.sh restore` puts QIDI's image back from either build.

## smart5-thr-valve-oil-v2

- The same CS1237 wait limit as `max4-thr-valve-oil-v2`. QIDI's `02.02.01.09` already masks interrupts around the homing trigger.
- The THR reports `02.02.01.09-valve-oil.2`. The FIFO fix is unchanged, and the installer updates a THR with `smart5-thr-valve-oil-v1`.

## max4-thr-valve-oil-v1

- The THR reports its version as `02.02.01.08-valve-oil.1`, which is QIDI's version, the project name, and a revision that goes up with each new THR firmware. The data dictionary is recompressed with the new version into its own space, with matching `identify` length constants; it is otherwise identical. The FIFO fix is unchanged.
- The installer updates a THR with `max4-thr-lis2dw-fifo-v1` from QIDI's stock THR image in the THR firmware backups or `~/update`, and falls back to that stock image on a failed transfer.

## max4-thr-lis2dw-fifo-v1

- Corrected the inverted LIS2DW FIFO-empty decision in the Max 4 THR `02.02.01.08` image from QIDI firmware `01.01.07.01`, retaining scheduler wake behavior and changing only five image bytes.
- Added hash-locked generation of a separately named full firmware ZIP and standalone THR image, with checksums and provenance. Other component payloads, the firmware manifest, and vendor version identities are unchanged.
- Added restricted THR-only snapshot, non-erasing probe, confirmed transfer, and readback verification commands with known-image admission, service-ownership checks, preserved stock recovery artifacts, and bounded offline transfer checks. An ambiguous first-data-packet acknowledgement stops the transfer instead of repeating a non-idempotent write. Physical recovery entry must be verified before erasing firmware.
