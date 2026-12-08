# Proposal

## Why

The VO screen's only idle screen is a clock that stays in the middle of the panel, so the same pixels stay lit for as long as the printer sits idle, which is what burns an image into a panel. Operators also asked for a way to turn the screen off when idle, and for something more fun than a clock.

## What Changes

- A screensaver setting, kept with the VO screen's brightness and sleep time and set from either UI: **Off** turns the backlight off, **Clock** is the standby screen, and five move about.
  - **Logo:** the printer's icon and name bounce around the screen.
  - **Gallery:** recent finished prints one at a time. Each shows its timelapse's last frame when a timelapse saved one, else the slicer's thumbnail.
  - **Spools:** the Box's spools in their colors with each Box's air.
  - **Stats:** hours printed, filament used, and prints, with this week's hours.
  - **Rain:** lines of the last print's G-code running down the screen.
- Nothing stays lit in one place. Logo and Rain move all the time. Clock, Gallery, Spools, and Stats drift as a whole a few pixels each minute across all the room they have, and Gallery, Spools, and Stats also swap sides or rows as they go.
- A screensaver with nothing to show yet, such as Gallery before any finished print, shows the clock.
- The VO screen's Settings → Screen gets a Screensaver row that opens a page of them drawn small, and the printer's icon moves beside its name in place of its own row. VO UI's Settings → Touchscreen gets the same choice.

## Capabilities

### New Capabilities

### Modified Capabilities
- `valve-oil-screen`: the brightness and sleep requirement takes the screensaver, and standby becomes the screensaver, with the rule that nothing stays lit in one place.

## Impact

- `rust/crates/vo-screen` (screensavers, their data, the backlight, Settings), the fixtures, and the committed `vo-services`.
- `ui/` (Settings → Touchscreen, its translations, the shared setting), and the mockups in `ui/dev/vo-screen/`.
- `docs/vo-screen.md`, `docs/settings.md`, and the changelog.
