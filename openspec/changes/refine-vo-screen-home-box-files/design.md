## Context

The VO screen draws each screen from an approved mockup in `ui/dev/vo-screen/` and offers only what VO UI offers, with VO UI's commands. This change redraws Home, the Box tab, the filament page, and Files from the mockups made for the PR #536 feedback, and adds Preheat.

## Decisions

- **Buttons by position, in both UIs.** `shownButtons` (VO UI) and `shown_buttons` (VO screen) decide which of Load, Unload, Eject, and Cut a slot shows. A slot is at the toolhead when Unload is allowed for it (QIDI's hub sensor has its filament, or Valve Oil found it stranded) or, when neither Load nor Unload is allowed, when QIDI records it as the loaded slot. Busy, a slot keeps the button for where its filament is, disabled, so the operator sees what it would do. The external spool keeps its own rules: with no Box, Load or Unload as the toolhead sensor reads, both when it reads nothing; with a Box, Unload only.
- **Cut only at the toolhead.** Cut cuts whatever filament is in the toolhead, so it shows only for the slot loaded there.
- **Preheat sends a preset unchanged as VO UI does.** When the targets are still the picked preset's, Heat sends the preset's G-code, which is VO UI's. Changed, it sends a target for every heater and the auxiliary fan, so off means off. Presets past five don't fit and stay on Control.
- **Write tag saves first.** The tag holds what the slot is set to, so Write tag saves the slot's filament and color and then sends `VO_BOX_RFID_WRITE`. Its card follows `vo_box_rfid.job`, now subscribed, for progress and the reason a write failed, and its command's reply for when it ended. Closing the card leaves the write running, and its end is then a toast, as in VO UI. The screen writes one color, the page's.
- **Files' tabs read one folder at a time.** Files is the gcodes root's files and Folders its folders, so both use the root's listing. A list of every file in every folder would need Moonraker's full file list, which costs seconds of Moonraker's CPU on a large library (issue #489).

## Risks / Trade-offs

- A spool's tag gets the slot's one color where VO UI can write up to four. → VO UI's dialog stays the place for a multicolor spool.
