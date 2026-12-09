# Proposal

## Why

A performance review of the VO screen, checked against the source, found work it does that nobody sees.

- A tap on Settings drew all seven screensavers at full size and scaled them down before the tap's frame showed, a quarter to half a second against the 20 ms tap budget, and did it again when Moonraker's history came, and once more for each Gallery picture read.
- The Spools screensaver drew every spool from nothing each frame, about 1% of a core with one Box.
- The Gallery kept every recent print's picture, 5 to 7 MB in a program budgeted 10 MB, for as long as the service ran, and decoded each 1080p timelapse frame through 17 MB.
- Home kept the thumbnail and metadata of every file printed since the service started, 180 kB each.
- A file Moonraker had no metadata for was asked for again with every status update, once a second.
- The moving screensavers woke the loop 10, 6, and 2 times a second but drew once a second, and the spec said they draw a few times a second.
- Settings left open during a print asked the status service for Valve Oil's status every 10 seconds for the whole print.
- Smaller costs on every frame or message: status updates copied field by field, Moonraker's once-a-second load report waking the loop to be thrown away, the text caches cleared whole at 6,000 entries, and buffers allocated and freed each frame.

## What Changes

- Settings draws its screensaver pictures after the tap's frame, one a pass of the loop and never in a pass that takes a touch, only the one the Screensaver row shows unless the page of them is open, and only those whose frame changed. They show the screensavers as they looked when Settings opened, are scaled down in integers with the same pixels as before, and are dropped when Settings is left.
- The Spools screensaver keeps each spool's still face as a picture and draws only the turning hub holes each frame, with the same pixels.
- The Gallery holds only the print showing and the next, and the print Settings' picture shows while it shows, and drops them when the screen wakes. libjpeg-turbo decodes a timelapse frame already scaled down.
- Home keeps thumbnails and metadata for the job's file and the last print's only.
- A file whose metadata Moonraker refused is asked for again after a minute, or sooner when Moonraker says it changed, the job's file changes, or Moonraker reconnects.
- The moving screensavers keep drawing once a second, as the printers show them today, without the wakeups that drew nothing, and the spec says once a second.
- Settings stops asking for Valve Oil's status once the screen has gone its sleep time without a touch, whether it slept or a print kept it lit, and asks again at the next touch.
- Status updates are moved into the printer's state, Moonraker's thread passes on only the notifications the screen acts on, the text caches keep two generations, the damage tallies, the coverage buffer, and the turned panel's copy lines are kept between frames, identity answers draw a frame only when they changed, the warm-up draws each screen once, and three objects are subscribed by field.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-screen`: a moving screensaver draws once a second, and Settings stops asking for Valve Oil's status after the sleep time without a touch.

## Impact

- `rust/crates/vo-screen/` and the committed `installer/system/vo_services/vo-services`.
- `rust/crates/vo-moonraker/src/status.rs` gains a merge that moves its fields; the existing one is unchanged.
- No change for operators beyond the VO screen, which is new in this release.
