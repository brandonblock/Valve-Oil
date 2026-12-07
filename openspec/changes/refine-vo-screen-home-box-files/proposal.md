## Why

Feedback on the VO screen (PR #536) found four places where it shows too little or too much. Home has a strip with Box 1's slots, which doesn't fit more than one Box and repeats the Box tab, while the fans are only on Control. There is no quick preheat from Home, and no way to set the auxiliary fan with it. The Box shows Load and Unload together, one of them always disabled, and has no Eject. The filament page can't write a spool's tag, which VO UI can. Files gives each folder a chip in its top row, which runs out of room.

## What Changes

- Home's Box strip becomes a fans strip (part, auxiliary, and exhaust fans, opening Control's Fans), with a Box's drying at its end while one dries. A Preheat tile sits beside the heaters and becomes Cool down while any heater has a target. The Loaded card has Unload and Eject, the Box tab's button when nothing is loaded, and the external spool's Load or Unload with no Box.
- A Preheat page on the VO screen: VO UI's presets beside − and + for each heater and the auxiliary fan. A preset fills the targets, which can be changed before Heat, and an unchanged preset sends what VO UI sends.
- The Box shows only the buttons that fit where a slot's filament is: Unload and Eject at the toolhead, Load and Eject at its slot, Cut only for the filament at the toolhead, and none for an empty slot. VO UI's Box card follows the same rule. The VO screen gets Eject.
- The VO screen's filament page gets Write tag, which saves the slot and writes its filament and color to the spool's tag with VO UI's command, and shows the write's progress and result as VO UI's dialog does.
- Files has Files, Folders, and USB tabs in the top bar, USB only while a drive is in, with Sort and the grid/list switch beside them. Inside a folder the bar has a back button and the folder's path.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-screen`: Box slot actions and tag writing on the touchscreen; Preheat; Files' tabs.
- `valve-oil-home-controls`: VO UI's Box card shows only the slot actions that fit where the filament is.

## Impact

- `rust/crates/vo-screen/`: Home, a new Preheat page, the Box tab and filament page, Files, their fixtures, and the committed `vo-services` build.
- `ui/src/state/box-model.ts` and `ui/src/components/box/SlotPanel.tsx`.
- `ui/dev/vo-screen/`: the mockups.
- `CHANGELOG.md`: the unreleased VO screen entry, and the Box card's buttons.
