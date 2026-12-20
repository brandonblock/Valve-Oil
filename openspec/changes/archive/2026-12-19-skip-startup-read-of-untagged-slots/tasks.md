## 1. Leave untagged slots out of the start-up read

- [x] 1.1 Recover QIDI's start-up read path with recording fakes on the printer and record it.
- [x] 1.2 Save slots whose read found no tag with filament at the inlet, and clear them on a tag or an inlet change.
- [x] 1.3 Leave those slots out of QIDI's start-up read and name them on the console.
- [x] 1.4 Cover the skip, a spool change, tagged slots, and QIDI's detection turned off in the RFID tests.
- [x] 1.5 Restart Klipper on hardware and confirm the left-out slots and the read's length.
- [x] 1.6 Update the QIDI Box guide, the observations, and the changelog.
- [x] 1.7 Count a read QIDI takes a tag from as tagged, though its last two polls named different tags, with a test.
- [x] 1.8 Leave a slot out only after two tagless reads in a row and only on the Valve Oil Box firmware, and watch the inlets from Klipper ready.
