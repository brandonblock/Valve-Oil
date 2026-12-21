## 1. Box tag scan

- [x] 1.1 Add `VO_BOX_RFID_SCAN`, turning an empty slot's spool backward up to 700 mm until a tag comes past.
- [x] 1.2 Read the stopped tag with QIDI's own slot read.
- [x] 1.3 Ignore a tag at the reader before the turn until it has been gone for 200 mm.
- [x] 1.4 Stop the turn, and start no read, when QIDI starts a read on the reader.
- [x] 1.5 Cover a found tag, no tag, the other slot's tag, a tag at the edge of the reader, QIDI's read of the other slot, a blank tag, and a loaded slot in the RFID tests.
- [x] 1.6 Update the QIDI Box guide and the changelog.
