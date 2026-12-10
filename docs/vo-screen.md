# The VO screen

[← Back to the README](../README.md)

Valve Oil can run its own app on the printer's touchscreen in place of QIDI's. Three names mean three different things here:

- **VO screen**: Valve Oil's touchscreen app, on the printer's own screen.
- **VO UI**: [Valve Oil UI](valve-oil-ui.md), the web interface at `http://<your printer's ip>/valve-oil/`.
- **VO remote screen**: the live picture of the touchscreen in Valve Oil UI's [Printer screen](valve-oil-ui.md#printer-screen) window and Fluidd's [Printer screen](fluidd.md#printer-screen) card. It shows whichever app is on the touchscreen.

QIDI's touchscreen app stays on the printer, so you can go back to it at any time.

## Which app is on the touchscreen

A new install puts the VO screen on the touchscreen. To keep QIDI's app instead, answer **Keep QIDI's app** when the installer asks **Use the VO screen?**, or install with `--keep-stock-screen`. A printer that had Valve Oil before the VO screen gets it too, at its next update of any kind, without being asked. To keep QIDI's app there, update with `~/valve-oil/install.sh --keep-stock-screen`, or switch back afterwards. The USB installer's **Change settings** asks again, and `--use-vo-screen` or `--keep-stock-screen` answers without asking. After that, updates, automatic updates, and QIDI firmware updates keep the app you chose.

Only the app you chose runs. Starting the other one does nothing, including **Start** or **Restart** on `qidi-client` in Fluidd's or Valve Oil UI's services list while the VO screen is chosen.

While an install, a [QIDI firmware update](install.md#qidi-firmware-updates), or a board flash has the touchscreen, it shows Valve Oil's install screen, and the app you chose comes back when it ends.

## Switching

Switch in Valve Oil UI's **Settings → Touchscreen**, or in the VO screen's **Settings → Screen**. Fluidd and QIDI's app don't have the switch, so to come back from QIDI's app, use Valve Oil UI. The touchscreen goes dark for a few seconds while one app stops and the other starts, and the app you chose stays through restarts and updates.

Switching isn't possible while a print is running, paused, or starting, while Valve Oil is installing, updating, or checking for updates, or while a QIDI firmware update hasn't finished. **Settings → Touchscreen** says which one is stopping it.

## Brightness and sleep

Set the VO screen's brightness, from 50% to 100%, **Sleep when idle**, **Sleep during prints**, and **Turn off case light on sleep** in Valve Oil UI's **Settings → Touchscreen**. On the VO screen, the first three are on **Settings → Screen** and the case light one is on **Control → Lights**. A change on either shows on the other. They don't change QIDI's app.

After the time chosen in **Sleep when idle** without a touch (10 minutes unless you change it), the VO screen shows its screensaver. It only sleeps between prints unless **Sleep during prints** is on, and a paused print wakes it either way. A touch wakes it and does nothing else, so the touch that wakes it can't press a button. **Never** keeps it awake.

When **Turn off case light on sleep** is on (the default), sleeping turns the case light off and waking turns it back on. During a print with timelapse enabled, the case light stays on so the frames aren't dark.

Choose the screensaver under **Screensaver** in the same places:

| Screensaver | What it shows |
|---|---|
| **Off** | Nothing. The backlight turns off until a touch. |
| **Clock** | The clock, the printer's name and icon, and the temperatures. This is the default. |
| **Logo** | The printer's icon and name bouncing around the screen, changing color at each bounce. |
| **Gallery** | Your last 12 finished prints, one every 20 seconds, with what they were printed in, how long they took, and how much filament they used. A print with a [timelapse](https://github.com/mainsail-crew/moonraker-timelapse) shows the timelapse's last frame, as long as the timelapse's **Thumbnail** setting is on. Otherwise it shows the slicer's thumbnail. |
| **Spools** | The QIDI Box's spools in their colors, with each Box's humidity and temperature. Only with a Box. |
| **Stats** | Hours printed, filament used, and prints since the first print in the history, with this week's hours. |
| **Rain** | Lines from the last print's G-code running down the screen. |

Every one but **Off** keeps moving, so nothing stays lit in one place long enough to burn into the screen. **Clock**, **Gallery**, **Spools**, and **Stats** drift a few pixels each minute and swap sides as they go. One with nothing to show yet, such as **Gallery** before any print has finished, shows the clock.

## Moving an axis that isn't homed

Control's **Move** tab moves only homed axes, unless you turn on **No homing**, as on Valve Oil UI's toolhead card. It shows while an axis isn't homed. It asks first, unless **Require confirm when activating FORCE_MOVE** is off in Fluidd's or Valve Oil UI's settings, and asks only once until the VO screen restarts. While it's on, the buttons for unhomed axes are red and move them with no limits, so the toolhead can hit the frame and the bed can hit the nozzle. The motors turn off after each of those moves, so every axis needs homing again before printing. It turns off when every axis is homed, a print starts, you leave **Move**, or the screen sleeps.

## Time zone

The VO screen's clock is in the printer's [time zone](settings.md#time-zone). **Settings → About** shows it with the printer's time, and tapping it lists the zones by region, each with its time now. Tapping one sets the printer's zone, and the clock follows. Under it, **Clock** picks the printer's [clock](settings.md#clock), 12-hour or 24-hour, or the one the time zone gives, for the VO screen, Valve Oil UI, and Fluidd.

## If the VO screen keeps stopping

When the VO screen stops again and again, or doesn't support the printer's touchscreen, QIDI's app takes the touchscreen until the printer restarts. **Settings → Touchscreen** in Valve Oil UI says so, with the VO screen's last message. **Try the VO screen again** starts it once more, and restarting the printer does too. The VO screen stays your choice.

If it keeps happening, [report it](troubleshooting.md#reporting-a-problem) with the support bundle and the message Valve Oil UI shows. A [community-supported printer](community-printers.md) whose touchscreen the VO screen doesn't know gets QIDI's app this way.

## Installing from a USB drive

Plug in a drive with the [USB installer](install.md#install-from-a-usb-drive) on it, and **Settings → Updates** shows the drive's Valve Oil release beside the installed one. **Install from USB drive** opens the installer on the touchscreen. When the install ends, or you quit, the VO screen comes back.

The VO screen starts a drive with the installed release or a newer one. An older release says so instead. A drive that says it mixes Valve Oil releases has an older `QD_Update` zip beside a newer download. Empty its `QD_Update` folder and extract the download again. The button doesn't show while a print is running or another update is under way, and the screen says why.

QIDI's own firmware packages still install only from QIDI's **Firmware → Offline Update**. Switch to QIDI's app in **Settings → Screen** first.

## Uninstalling

[Uninstall](install.md#uninstall) removes the VO screen and gives the touchscreen back to QIDI's app once it has undone everything else.
