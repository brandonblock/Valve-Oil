# Tasks

## 1. Klipper

- [x] 1.1 Read a Snapmaker U1 tag once QIDI's, Creality's, and Bambu Lab's keys fail, in slot reads, the write's tag check, and tag reports, with the Bambu Lab block read taking the keys and blocks it reads
- [x] 1.2 Decode the vendor, the filament's type and subtype, and up to five colors through the brand lookup
- [x] 1.3 `snapmaker` in Spoolman tag scans, with the scan 26.12.21.1 through 26.12.22.4 installed kept as a generation
- [x] 1.4 Tests for the keys against OpenSSL's HMAC, the decode, the fallbacks, a tag that leaves mid-read, the report, and the same read on the USB reader

## 2. Filament library

- [x] 2.1 Snapmaker's U1 filaments from OrcaSlicer's profiles, with IDs from `QFV`, built by the generator
- [x] 2.2 Every type and subtype a Snapmaker tag names finds a Snapmaker filament or the brand's plain one of the type, checked by a test against the shipped library

## 3. Valve Oil UI and the VO screen

- [x] 3.1 Snapmaker's name on the slot's tag chip and in the write dialog's refusal, on both

## 4. Docs

- [x] 4.1 `docs/qidi-box.md`, `docs/usb-tag-reader.md`, `docs/firmware.md`, `docs/README.md`, and `README.md`
- [x] 4.2 The CHANGELOG.md lines
