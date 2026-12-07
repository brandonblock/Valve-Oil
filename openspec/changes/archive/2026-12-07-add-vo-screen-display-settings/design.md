## Context

VO UI keeps printer-wide settings that only it has in Moonraker's database namespace `valve_oil_ui`, such as the printer's accent and icon (`identity.color`, `identity.icon`). The VO screen talks to Moonraker over its Unix socket and can read and write that namespace with `server.database.get_item` and `post_item`, as VO UI does.

## Goals / Non-Goals

**Goals:** one place for the VO screen's brightness and standby time that VO UI and the VO screen share, and values neither can leave out of range.

**Non-Goals:** a brightness or sleep for QIDI's app; a standby during a print; more sleep choices than the mockup shows.

## Decisions

### Keys and values

Both values live under one object, `vo_screen`, in the `valve_oil_ui` namespace:

| Key | Value | Default |
|---|---|---|
| `vo_screen.brightness` | The backlight in percent, a whole number from 50 to 100 | 100 |
| `vo_screen.sleep_minutes` | Minutes without a touch before the standby screen: 0 (never), 5, 10, or 30 | 10 |

A missing key reads as its default. A brightness below 50 or above 100 reads as the nearest end, so a stored 0 never leaves the touchscreen too dark to read, and any other sleep value reads as the default. VO UI writes only values in range, and the VO screen does the same when it reads and writes them. The defaults are full brightness and the sleep time the approved mockup shows chosen.

### Where in VO UI

The two settings go in **Settings → Touchscreen** below the app switch, as on the VO screen's **Settings → Screen**. They show whichever app is on the touchscreen, since they are kept for the VO screen and change nothing while QIDI's app runs. The brightness slider sends its value when it is released, as VO UI's other sliders do, so a drag doesn't write the database on every step.

### Reset preferences

VO UI's **Reset preferences** clears the `valve_oil_ui` keys that are one browser's preferences. The `vo_screen` object is the printer's, like `identity`, so the reset leaves it.

## Risks / Trade-offs

- [Two UIs write the same key at once] → the last write wins, and each shows the stored value when Moonraker reports it.
