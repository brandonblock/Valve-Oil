# USB tag reader

[← Back to the README](../README.md)

<img src="../ui/public/valve-tag-mark.svg" alt="Valve Tag" width="48" align="right">

A USB NFC reader plugged into the printer reads the external spool's tag, as a QIDI Box reads its slots' [spool tags](qidi-box.md#spool-tags). Hold the spool's tag to the reader and the external spool gets that filament and color, and with [Spoolman](spoolman.md#spools-with-tags) its spool too.

This comes from [Valve Tag](https://github.com/brandonblock/valve-tag) by brandonblock, which built on [lanetag-klipper](https://github.com/DIEHARDave/lanetag-klipper). Valve Oil now includes it, so there's nothing else to install.

## Readers

- **ACS ACR1552U** was tried by Valve Tag on a Max 4.
- **ACS ACR122U** and other USB readers that work as smart card readers (CCID) should work, but haven't been tried. If yours doesn't, [open an issue](https://github.com/thelegendtubaguy/valve-oil/issues/new?template=bug-report.yml) naming the reader.

The reader reads the same tags the Box does, QIDI's and those from Anycubic, Elegoo, Bambu Lab, Creality, TigerTag, OpenTag3D, OpenSpool, and Snapmaker.

## Using it

Plug the reader into one of the printer's USB ports. Within a few seconds, Valve Oil UI's external spool card and the VO screen's external spool show **Tag reader ready** with the Valve Tag mark, and the console names the reader. Unplugging it takes the line away. Plugging and unplugging needs no restart.

If the reader was plugged in while Valve Oil was installed, unplug it and plug it in again once.

Hold the spool's tag flat against the reader until the line changes.

- **Tag read** names the filament the external spool now has.
- **Tag not recognized** leaves the external spool's filament as it was. Klipper saves a report as `vo_rfid_<reason>_usb_reader_<time>.json` in its log folder. [Send it](qidi-box.md#spools-that-dont-read) to get the tag supported.
- **Tag ignored during a print** means the tag was read while a print was running or paused. Tags change the external spool only between prints. Hold it to the reader again after the print.
- **Tag moved away too soon** means the tag left the reader before it was read. Hold it there until it's read.

## If you installed Valve Tag yourself

Run Valve Tag's own uninstaller (`~/valve-tag/uninstall.sh`) before using the reader with Valve Oil. Two programs can't use the reader at once, so with both, the reader may not show up.

The same goes for `pcscd`, the smart card service some guides install. Stop it with `sudo systemctl disable --now pcscd.socket pcscd.service` if the reader doesn't show up.
