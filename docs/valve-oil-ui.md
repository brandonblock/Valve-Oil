# Valve Oil UI

[← Back to the README](../README.md)

Valve Oil UI is this project's own web interface for the printer, and the page that opens at `http://<your printer's ip>/`. `http://<your printer's ip>/valve-oil/` opens it too, so bookmarks and home screen icons made there keep working. It does everything Fluidd does on these printers, plus Valve Oil's own screens. [Fluidd](fluidd.md) is at `http://<your printer's ip>/fluidd/`, and both can be open at once. They share their settings on the printer, such as macro categories, temperature presets, cameras, and console history.

## What's in it

The screens are along the left, or along the bottom on a phone with the rest under **More**.

- **Home** has the print in progress with **Pause**, **Tune**, and **Cancel**, the camera or the current layer, the toolhead's moves, temperatures with charts, fans and lights, recent files, macros, and a console. **Cancel** asks first when tapped and cancels straight away when held. On a phone, tapping a card's title folds it, and each card stays folded or open in that browser.
  - **The Box card**, with a QIDI Box connected, shows each slot's spool and the filament path, and has Load, Unload, Eject, Cut, the [**Use QIDI Box** switch](qidi-box.md#printing-from-the-external-spool-with-a-box-attached), the Box heater, tool mapping, filament editing, [writing spool tags](qidi-box.md#writing-spool-tags), and the Box settings. **Dry** runs QIDI's timed drying and needs no print running and no filament in that Box's slots or loaded from it, with the spools left on the rollers. **Heat** holds a temperature until it's turned off. A slot shows only the buttons that fit where its filament is. Filament loaded to the toolhead has **Unload**, **Eject**, and **Cut**, and filament waiting at its slot has **Load** and **Eject**. With [Spoolman](spoolman.md) set up, it also shows each slot's spool.
  - **The External spool card** takes the Box card's place on a printer with no QIDI Box, with **Load**, **Unload**, and **Cut** for the external spool. While the external spool isn't loaded, here or on the Box card, it reads **Not loaded** and its filament is greyed out.
  - <a id="the-rgb-light"></a>**The Fans and lights card** has the printer's switches and lights, a slider for each fan, and each light's color and brightness. On the Max 4, Plus 5, and Smart 5, **Light control** also picks the RGB light's effect (Solid, Breathe, Flow, Rainbow, Comet, Spread, or Flash), or **Printer status**, QIDI's own light that follows the print's progress. Any other effect lasts until Klipper restarts or you pick **Printer status** again. Slicer G-code can set the same effects with [`VO_LIGHT_EFFECT`](settings.md#commands).
- **Files** has the G-code files and the printer's configuration, with the editor and the G-code preview. Starting a print with a QIDI Box connected first matches each filament in the file to a loaded slot, or prints every filament from the external spool for that print.
- **Control** has the toolhead, heaters, fans, lights, macros, and the speed and acceleration limits.
- **Console** sends G-code and shows Klipper's replies. It works while Klipper is stopped, to read why.
- **Tune** has three tabs, with whether the printer is homed and **Home all** above them. **Bed** shows and calibrates the bed mesh, runs the [bed soak test](tools.md#bed-soak-test), and levels the bed. **Probe** runs probe accuracy and charts each sample, and has the [load-cell check](tools.md#nozzle-load-cell-check) and the endstops. **Motion** runs [Shake&Tune](tools.md#shaketune) and shows the toolhead's accelerometer live, on printers with a `[resonance_tester]` section. Each tab shows the camera beside its calibrations. The mesh's corners are named as you face the printer, and X0 Y0 is the front left on every supported printer.
- **History**, **Queue**, and **Timelapse** are past prints, Moonraker's job queue, and timelapse videos.
- **System** shows the printer's load, each board's firmware, services (including `qidi-client`, QIDI's touchscreen app), logs, and [Diagnostics](#diagnostics).
- **Settings** has the printer's name, color, and icon, the language, theme, [Printer settings](#printer-settings), cameras, temperature presets, which can also set the auxiliary fan's speed, [Add-ons](addons.md), [Network](#network), and **Klipper**, which chooses [QIDI's Klipper or Valve Oil's](klipper.md).
- **Updates** is covered [below](#updates).

When Klipper stops, every screen stays as it was, and a strip across the top gives Klipper's error with **Firmware restart** and **Restart Klipper**.

## Telling printers apart

With several printers open in one browser, **Settings → General** sets each one apart. They're kept on the printer, so every browser shows them.

- **Printer name** shows in the top bar and in the browser tab's title. While a print runs or is paused, the tab's title starts with its progress. Without a name, the top bar shows the printer's model on wide screens.
- **Color** replaces Valve Oil's amber on that printer's pages and tab icon. Text in the color is made darker or lighter where it needs to be readable. **Default** puts the amber back. The swatches beside the picker are suggested colors, starting with TubaMakes' orange and red, and the picker takes any other color.
- **Icon** takes an SVG file of up to 64 KB and shows it in place of Valve Oil's logo, in the top left of the page and on the browser tab.

## On a phone's home screen

Valve Oil UI can go on a phone's home screen like an app. Open it in the phone's browser and add it to the home screen.

- **iPhone and iPad.** In Safari, tap **Share**, then **Add to Home Screen**. It opens full screen, without Safari's address bar, and is named after the printer when it has a name.
- **Android.** In Chrome, open the **⋮** menu, then **Add to Home screen**. It opens in a Chrome tab.

Each printer is added on its own. The icon opens the address it was added from, so give the printer a fixed address on your router first, or the icon stops working when the printer's address changes. The icon is Valve Oil's, even when the printer has its own.

Browsers don't offer to install it as an app, because the printer serves it over plain HTTP.

## Time zone

**Settings → General → Time zone** sets the printer's [time zone](settings.md#time-zone), which the printer's clock, the VO screen, and the update window use. It shows the printer's time, and offers your browser's zone when the printer is on another. Valve Oil UI itself shows times in your browser's zone.

## Printer settings

**Settings → Printer** has every Valve Oil [saved setting](settings.md#saved-settings), grouped as **Print start and end**, **Motion safety**, **QIDI Box**, **Calibration**, and **Diagnostics**. Each is saved on the printer as soon as you change it, as `SAVE_VARIABLE` does, so it applies to every browser and the touchscreen. It takes effect at once unless it says it waits for Klipper to restart.

- Settings the printer has no use for aren't shown. **Motion safety** is only on the Max 4, and the QIDI Box settings need a Box.
- A setting changed from its default says so, with **Reset to** and the default.
- The **?** beside each setting opens its section of these docs.

## Network

**Settings → Network** shows whether the printer is on Wi-Fi or Ethernet, with its address on each, and lists the Wi-Fi networks it can reach, strongest first, with the one it's on marked **Connected**. It looks again each time the section opens, and **Scan** looks again. The list comes from the printer's own Wi-Fi, as the touchscreen's Wi-Fi page does. The Smart 5 shows no Ethernet, since its board's Ethernet port is inside the case.

- **Join** beside a network moves the printer to it, after asking for its password when it has one, and turns on the touchscreen's Wi-Fi switch. The printer stays on the network it's on until the new one connects and gets an address. A wrong password, a network that's out of range, or one that doesn't connect within about a minute leaves it on the network it was on, and the section says why.
- When the page reaches the printer over Wi-Fi, it loses the printer during a join. If the join works, the printer has a new address on the new network, which the section shows when the page can still reach the printer, as over Ethernet. Otherwise, look for the printer on the new network, such as in your router's list of devices or on the touchscreen's Wi-Fi page. If the join fails, the printer is back within two minutes and the section says why.
- Valve Oil UI doesn't join hidden, enterprise, or WEP networks.
- It doesn't scan or join while a print is running or paused.

## Password

**Settings → Password** changes the printer's `qidi` password, after you enter the current one. The new one needs at least 8 characters, can't be QIDI's default, and can't have a colon. See [The `qidi` password](install.md#the-qidi-password).

## Printer screen

The screen button at the top of every screen opens the printer's touchscreen, live, in a window over the screen you're on. Drag the window by its title to move it and from its corner to resize it, and it stays open as you go between screens. On a phone it opens along the bottom. The lock button turns on control, after asking, so clicks and taps on the picture press the touchscreen, during a print too. The window remembers where it was. If the touchscreen freezes, restart `qidi-client` or the VO screen under **System → Services**.

## SSH console

The console button at the top of every screen, or Ctrl+\`, opens a shell on the printer, as over SSH, in a window over the screen you're on. It signs in with the `qidi` password, and doesn't ask while that's still QIDI's default. The window can be moved, docked to the bottom or right, or minimized, and the shell keeps running as you go between screens. Its toolbar copies, pastes, clears, sets the text size, goes full screen, and disconnects. On a phone it opens full screen, with a row of Esc, Tab, Ctrl, Alt, and arrow keys above the keyboard.

- Select text and press Ctrl+Shift+C, or Cmd+C on a Mac, to copy it. Ctrl+Shift+V or Cmd+V pastes, and right-clicking has both. Ctrl+C stops the running command. Pasting more than one line shows the lines first, so you can run them, paste them without running, or cancel.
- As you type at the prompt, the console suggests commands from Valve Oil's list of printer commands and from your shell history. Tab or → takes the suggestion. Bash's own Tab completion works whenever no suggestion is showing.
- Commands that restart Klipper are marked **Stops a print**. During a print, running one from the suggestions or the quick commands asks first. A command you type yourself runs straight away, as over SSH.
- The quick commands along the bottom of the window run common commands, such as following `klippy.log` or showing disk use. **Add** saves your own, which every browser then shows.
- The shell keeps running for 10 minutes after you close or reload the page, and the same browser picks it up again with what it showed. **Disconnect** ends it straight away. After 30 minutes without typing, the console asks for the password again, unless it's QIDI's default, and whatever you started keeps running meanwhile. Installing a Valve Oil update ends open shells.
- Three wrong passwords in a row make the console wait 30 seconds before the next try. Up to four shells can run at once.
- Commands run as `qidi`, as over SSH, and `sudo` asks for the password. During a print, don't run commands that read or copy very large files, which can take the memory Klipper needs.

## Resuming after a power cut

When the power goes off during a print that got past its first layer, Home offers to resume it once the printer is back up, as the touchscreen's **Power loss detected. Resume printing?** prompt does. The print card says **Print interrupted**, with the file and the layer it stopped at.

- **Resume print** asks first, then heats up and carries on from a little before where the power went off. Before you confirm, check that the part is still on the bed and nothing is in the toolhead's way. It's refused while Valve Oil's installer or a QIDI firmware update runs, or while a Box dries.
- **Discard** marks the print cancelled, so neither Valve Oil UI nor the touchscreen offers it again.

The touchscreen can still show its own prompt after you've answered in Valve Oil UI. After resuming, **Cancel** there does no harm, and **Confirm** is refused because the print is already running. After discarding, tap **Cancel** to clear it.

## Language

Valve Oil UI is in English, Spanish, and Russian. It starts in your browser's language when it has it, and in English otherwise. **Settings → General → Language** picks another, kept in that browser. Fluidd's language is set in Fluidd.

Only Valve Oil UI's own text changes language. What the printer writes stays in English, such as Klipper's messages, the console, printer warnings, QIDI Box errors, and update messages. Macro, command, file, and product names stay as they are.

### Clock

Times follow your browser's clock, which usually comes from its language. A browser set to English often reports US English and shows a 12-hour clock, such as `3:04 PM`, even where 24 hours is the norm. **Settings → General → Clock** picks **12-hour** or **24-hour** instead, kept in that browser. The printer's touchscreen follows the printer's own settings. Fluidd has its own time format setting.

Corrections and new languages are welcome as pull requests. See [`ui/README.md`](../ui/README.md#translations).

## Updates

The **Updates** screen has everything the **Valve Oil** section of Fluidd's Settings has, plus each install's steps as it runs, the installer's logs, and **Check now**. It shows the installed release, the QIDI firmware, each board's firmware, and what's waiting, with **Update now**, the **Automatic updates** and **Receive experimental updates** switches, and the **Update window**. See [Updating](install.md#updating) for how updates work.

- **Check now** checks for updates straight away and installs nothing, whether or not automatic updates are on. See [Automatic updates](install.md#automatic-updates).

- While an update runs, a banner on every screen says not to turn the printer off. The page reconnects by itself when the printer's services come back.
- **Report a problem** downloads a support bundle and opens a GitHub bug report. See [Reporting a problem](troubleshooting.md#reporting-a-problem).
- **Uninstall** runs the same [uninstall](install.md#uninstall) as the installer, without the questions, and puts QIDI's firmware back on the boards. Fluidd's **Valve Oil** settings don't have it.
- A QIDI firmware update that stopped part way says where, with **Continue the update**.
- A board Valve Oil doesn't support yet has **Open a support issue** and **Download the report**. See [Boards Valve Oil doesn't support yet](install.md#boards-valve-oil-doesnt-support-yet).

## Diagnostics

**System → Diagnostics → Fault check** reads the printer's logs for faults Valve Oil knows of, and says for each one what happened and what to do. Pick how far back to look (**Since Klipper started**, **Last 24 hours**, or **Whole log**), then press **Check the logs**. It runs at low priority, so it doesn't slow a print.

**Download report** saves what it found, to attach to an issue. **Download support bundle** downloads the printer's logs with that report. What each finding means is in [Diagnostics](troubleshooting.md#diagnostics).

## What the installer does

The installer puts Valve Oil UI in `~/vo-valve-oil-ui` and serves it beside [this project's Fluidd](fluidd.md), through the same Moonraker connection, so there's nothing to set up. Updates replace it, and open tabs switch to the new version by themselves. If the installer doesn't recognize QIDI's web server configuration, `/valve-oil/` isn't served. See [Fluidd and the web server](under-the-hood.md#fluidd-and-the-web-server).

## Undoing it

Uninstalling, over SSH or with **Uninstall** on the [Updates](#updates) screen, removes Valve Oil UI and puts QIDI's Fluidd back.
