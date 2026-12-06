## Why

The VO screen's Settings has its brightness and how long it waits before its standby screen (add-vo-screen, mockup 2.12). Every feature the VO screen offers must be in VO UI first, so VO UI needs both settings before the VO screen can offer them, and both UIs must read and write the same values.

## What Changes

- VO UI's **Settings → Touchscreen**, beside the switch between the VO screen and QIDI's app, gets the VO screen's brightness as a slider from 50% to 100% and **Sleep when idle** as Never, 5, 10, or 30 minutes.
- Both are kept in Moonraker's database in VO UI's `valve_oil_ui` namespace, where the VO screen reads and changes them too, so a change on either shows on the other.
- VO UI's **Reset preferences** leaves them, as it leaves the printer's name and colors, since they are the printer's, not one browser's.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-screen`: the VO screen's brightness and standby time are set from VO UI as well as the VO screen.

## Impact

- `ui/`: the settings' state and the Touchscreen section, with en, es, and ru strings.
- `docs/vo-screen.md` and `docs/settings.md`.
- The VO screen (add-vo-screen 4.3) reads and writes the same keys.
