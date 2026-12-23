# If something goes wrong

[← Back to the README](../README.md)

## The printer stops at the boot logo

If the touchscreen stays on the boot logo and the printer never joins the network, over Wi-Fi or Ethernet, see [Recovering a printer that won't boot](recovering-an-unbootable-printer.md). It gets the printer booting again over USB without wiping it, and saves its logs on the way.

## The installer stopped

Read the installer's output first. It says why it stopped, and when a check fails before it writes anything, nothing was changed. Each run also saves a log in `~/printer_data/logs`, such as `valve-oil-install-20261117-091402.log`, which the installer names when it stops. Attach it when you [report a problem](#reporting-a-problem).

**`[Errno 13] Permission denied: '/home/qidi/printer_data/.vo_installer.lock'`** or **`Could not validate previous package version.`** after an earlier run with `sudo`: install the current version, with or without `sudo`. It gives those files back to `qidi` before it starts.

**Klipper is stopped with an error,** such as `... is not a valid config section`:

- **A new install** refuses to start and changes nothing, with `Klipper isn't ready (error: ...), so nothing was installed.` Valve Oil isn't installed yet, so the error comes from the printer as it is. Fix it using the error Fluidd or the touchscreen shows, then run the installer again.
- **An update over an installed Valve Oil** may be what fixes the error, so it installs its Klipper files and restarts Klipper first. If Klipper still doesn't start, it puts its files back, changes nothing else, and stops with `Klipper still did not start with Valve Oil's files, so they were put back and nothing else was changed.` Fix the error shown in Fluidd and run the installer again.

Automatic updates and **Update now** don't install anything while Klipper isn't ready. They say `Klipper isn't ready; fix the error Fluidd shows, or run the Valve Oil installer`. The one exception is an automatic update or **Update now** that didn't finish, for example because the printer lost power during it. If Klipper is then stopped with an error, the next automatic update installs that release once more, as the installer would. If that doesn't fix it, it doesn't try again.

**`This release of Valve Oil doesn't support a board on this printer yet, so nothing was installed.`** Open the prefilled support issue link the installer printed above that line, and submit it. See [Boards Valve Oil doesn't support yet](install.md#boards-valve-oil-doesnt-support-yet). If it says a Box `is listed in box.cfg but is not connected`, connect that Box, or remove it in the touchscreen's Box setup, and run the installer again.

**`Valve Oil runs only its own Klipper, so nothing was installed.`** The sentence before it says why. An update leaves the installed release as it is.

- `Valve Oil's Klipper isn't checked with QIDI's Klipper modules of firmware …` on a Max 4 with `01.01.06.03` to `01.01.06.05`: the [QIDI firmware update](install.md#qidi-firmware-updates) didn't start. Fix what kept it from starting, listed in [The firmware update didn't start](#the-firmware-update-didnt-start), and run the installer again.
- `QIDI's Klipper modules on this printer aren't the ones Valve Oil's Klipper was checked with.`: open the prefilled support issue link the installer printed, and attach `vo_klipper_modules.json` from `~/printer_data/logs`. See [Which printers](klipper.md#which-printers).
- `/home/qidi/vo-klipper exists and isn't Valve Oil's Klipper. Move it away first.`: move that folder somewhere else, then run the installer again.
- `QIDI's klipper.service isn't the unit Valve Oil's Klipper launcher was made for.`: [report it](#reporting-a-problem) with the [printer details](#printer-details).

**`sudo authentication through the mks account failed.`** on the Q2: the installer asked for the password of QIDI's `mks` account, through which it reaches root there, and the one entered was wrong. Run it again and enter the `mks` password. See [The `qidi` password](install.md#the-qidi-password).

**`The printer has <N> MB of memory free, and an install needs 120 MB.`** or **`The printer ran out of memory, so the update stopped before it finished.`** Restart the printer, then run the installer or **Update now** again. The installer counts available memory and half the free swap, and doesn't start below 120 MB. When memory is short, it first stops the [OctoEverywhere or Obico add-on](addons.md#updating) until it's done. If the message comes back right after a restart, stop programs you installed yourself alongside Klipper, such as OctoApp, and try again. See [The printer running low on memory](#the-printer-running-low-on-memory).

**The install or uninstall was cut off** by a power cut or the printer restarting. Run the same command again. It finishes from wherever the stopped run got to. If an uninstall says `An earlier install stopped before it finished`, run the installer again first, then uninstall. If the next run says an earlier run left system changes it couldn't roll back, attach `~/printer_data/.vo_system_journal.json.set-aside-<time>` when you [report a problem](#reporting-a-problem).

**`A QIDI firmware update is in progress or did not finish; run ./install.sh to follow or finish it before anything else`:** run `~/valve-oil/install.sh`. See [A QIDI firmware update stopped part way](#a-qidi-firmware-update-stopped-part-way).

### QIDI's update folder is empty

**`QIDI's update folder, /home/qidi/update, is empty`** from the installer, an uninstall, or Valve Oil UI's Updates screen. Valve Oil reads the printer's QIDI firmware from `/home/qidi/update/firmware_manifest.json`, and QIDI's Offline Update empties that folder before it runs any package, such as an older Valve Oil USB drive with no copy of QIDI's files for the printer's firmware. The installer, uninstall, and the hourly update check put QIDI's files back by themselves, from the copy Valve Oil keeps on the printer or from this project's mirror, so this shows only when neither had them. Connect the printer to the internet and run `~/valve-oil/install.sh` again. Otherwise, download the QIDI firmware the message names for your printer from [QIDI's firmware page](https://wiki.qidi3d.com/en/firmware) and unzip it into `/home/qidi/update`. Don't install QIDI's package itself from the touchscreen for this, since it deletes the files in `~/printer_data/config`.

## The USB installer

**The Valve Oil package isn't listed under Firmware → Offline Update in QIDI's app.** The drive must be formatted FAT32, with the `QD_Update` folder at its top level as the zip has it. Each printer lists only its own package, named `QD_MAX4_…` on the Max 4, `QD_PLUS5_…` on the Plus 5, `S5_…` on the Smart 5, and `QD_Q2_…` on the Q2.

**QIDI's app came back after the package installed, and Valve Oil's installer never appeared.** The installer can take several minutes to appear while the touchscreen app restarts and Klipper gets ready. If it never does, the drive has a log of why in `valve-oil/logs`, and the printer has one in `~/printer_data/logs`.

**The touchscreen says QIDI's update files are missing.** QIDI's Offline Update empties `/home/qidi/update` before it runs any package, and neither the drive, the copy Valve Oil keeps, nor this project's mirror had QIDI's files for this printer's firmware. Nothing else was changed. See [QIDI's update folder is empty](#qidis-update-folder-is-empty).

**Install stopped.** The screen names the step that didn't finish, why, and what state the printer was left in. The log is on the drive as `valve-oil-install.log`. **Try again** runs the install again, and **Quit** gives the touchscreen back to the VO screen, or to QIDI's app on a printer without Valve Oil.

**The printer wasn't restarted.** The installer found that the printer would stop at its boot logo if it restarted. Don't turn the printer off. Run `~/valve-oil/install.sh` over SSH, which repairs it, then tap **Try again**, or see [Recovering a printer that won't boot](recovering-an-unbootable-printer.md).

## QIDI firmware updates

How the update runs is in [QIDI firmware updates](install.md#qidi-firmware-updates).

### The firmware update didn't start

The installer, the printer warning, and the **Valve Oil** section in Fluidd and Valve Oil UI give the reason after `The firmware update did not start:`. Nothing on the printer changed, and the update is tried again at the next install, or the next update check with automatic updates on.

| Reason | What to do |
|---|---|
| `a print is running or paused`, `a heater is set to a temperature`, or `Klipper didn't report whether the printer is idle` | Wait until the printer is idle, with every heater off, and Klipper is ready. |
| `The firmware update needs <N> MiB free in /home/qidi.` or `there isn't enough free space on the printer` | The update already removed old logs and QIDI's leftover download. Free up more space in `/home/qidi`, such as large G-code files, timelapse videos, or old `vo-before-…zip` backups in `~/printer_data/`. `df -h /home/qidi` shows the free space. On the Max 4 the update needs about 2.1 GB. |
| `The firmware package could not be downloaded from this project's mirror` or `the firmware download couldn't be reached` | Check that the printer is online and can reach `github.com`. A partial download resumes next time. |
| `The downloaded firmware package does not match its pinned size and SHA-256.` | Try again. The bad download is deleted. If it keeps happening, [report it](#reporting-a-problem). |
| `sudo needs the qidi password, which isn't QIDI's default; run ./install.sh over SSH and enter it` | An install that couldn't ask for the [`qidi` password](install.md#the-qidi-password), such as `./install.sh --yes`, started the update. Run `./install.sh` over SSH and enter the password when asked, or run it with `sudo`. |
| `sudo needs the mks account's password, which isn't QIDI's default; run ./install.sh over SSH and enter it` | On the Q2, an install run over SSH as `qidi` reaches root through QIDI's `mks` account, and one that couldn't ask for its [password](install.md#the-qidi-password), such as `./install.sh --yes`, started the update. Run `./install.sh` over SSH and enter the `mks` password when asked. |
| `sudo authentication failed: neither the printer's user nor the mks account may run sudo` or `sudo authentication failed: the printer's user may not run sudo, and the mks account's login shell, <shell>, can't run Valve Oil's commands` | Valve Oil has no way to reach root on this printer: QIDI's `sudo` refuses `qidi`, and `mks` can't be used instead. No password fixes it. [Report it](#reporting-a-problem) with the [printer details](#printer-details). |
| `a board's bootloader or firmware isn't supported yet`, or `the THR firmware can't be updated for QIDI firmware … by this release` | Report the board with the link in its printer warning. |
| What to run first, such as `a mainboard firmware write wasn't verified; run ./mainboard-firmware.sh rescue first`, or `an earlier installer or firmware operation needs recovery first; run the Valve Oil installer to see what is needed` | Finish that first. See the board's [rescue](#a-board-flash-couldnt-be-verified), or [Restore a backup](#restore-a-backup). |
| `the printer's firmware is now …` | The QIDI firmware changed between the check and the start. Run the installer again. |

### A QIDI firmware update stopped part way

The touchscreen shows `The firmware update didn't finish. Don't turn the printer off. Open Fluidd on a computer to see what to do next.`, and Fluidd shows `A QIDI firmware update didn't finish.` with what to do. Once nothing prints and no heater is on, continue it by running `~/valve-oil/install.sh` over SSH, or with **Update now**. It continues from the step where it stopped.

What it says, and what to do:

- **`Installing QIDI firmware … failed`** or **`The board firmware could not be updated (…); no board was written.`**: run `./install.sh` to try again.
- **`A board firmware write could not be verified`**: the board may hold part of an image. See [A board flash couldn't be verified](#a-board-flash-couldnt-be-verified), then run `./install.sh` to finish the update.
- **`The THR firmware could not be verified`**: turn the printer off with its power switch, wait 10 seconds, and turn it on again. Then run `./install.sh` to finish the update. This one is safe to turn off, whatever the touchscreen says.
- **`The mainboard was not found on USB`**: check that the printer is fully powered, then run `./install.sh`.
- **`The mainboard still runs firmware …, which the Klipper in QIDI firmware … can't use`**: run `./install.sh` again, which updates the mainboard and finishes the update. If the mainboard still isn't updated, [report it](#reporting-a-problem).
- **`QIDI firmware … and the board firmware are installed, but installing Valve Oil for it failed`**: run `./install.sh` again.
- **`The firmware update stopped continuing at boot after 3 attempts`**: run `./install.sh` to continue it, and [report it](#reporting-a-problem) if it stops again.
- **`Not carried over:`** after a finished update, or **`The saved calibration could not be restored`**: that part of your saved calibration isn't in the new `printer.cfg`. Copy what you need by hand from `config/printer.cfg` in the backup the message names, or calibrate again. Don't restore that whole backup with `./restore.sh`, because it holds the old firmware's stock config files.
- **`This release can't continue the firmware update`**: another Valve Oil release started it. Run the command the message gives, which installs that release and finishes it.

The update's log is `~/.cache/valve-oil/firmware-update/update.log`, with QIDI's package output in `qidi-package.log` beside it.

### A board flash couldn't be verified

The board may hold part of an image. Klipper and the touchscreen stay stopped, and other installer commands refuse to run until the board is rescued. **Don't turn the printer off** unless the THR is the only board named. Run the command the installer printed, from `~/valve-oil`:

- Mainboard: `./mainboard-firmware.sh rescue`. See [If a flash fails](../firmware/MAINBOARD_FIRMWARE.md#if-a-flash-fails).
- USB Box: `./box-firmware.sh rescue --box N`. See [If a flash fails](../firmware/BOX_FIRMWARE.md#if-a-flash-fails).
- THR: nothing to run. Turn the printer off with its power switch, wait 10 seconds, and turn it on again. Valve Oil finishes the THR firmware as the printer starts. `./install.sh` finishes it too, unless it says to turn the printer off and on. See [If a THR flash is interrupted](firmware.md#if-a-thr-flash-is-interrupted).

If this happened during a QIDI firmware update, run `./install.sh` after the rescue to finish the update.

### The closed-loop motor drivers weren't updated

On the Max 4, a QIDI firmware update updates the closed-loop motor drivers only when both report exactly the firmware and hardware Valve Oil expects. The update's result and the **Valve Oil** section say which driver didn't and what it reported. Valve Oil leaves them on their firmware. If they should have been updated, use **Report this board** to open a support issue. See [Closed-loop motor drivers](firmware.md#closed-loop-motor-drivers).

### The closed-loop motor driver update failed

On the Max 4, the update stopped with `The closed-loop motor driver update failed:` and why. QIDI's firmware wasn't installed and the other driver wasn't touched. Klipper may say it can't reach the driver that failed. Run `./install.sh` again to retry. If it keeps failing, open the support issue the result links. If it also says Valve Oil couldn't reset the motor drivers' connection, turn the printer off and on before using it. Don't print until both drivers report their firmware again.

<a id="the-touchscreen-says-printer-service-failed-to-start"></a>

## Fluidd and Valve Oil UI can't connect to the printer

If the pages load but can't connect, Moonraker isn't running. Over SSH, `systemctl status moonraker` shows why, and the end of `~/printer_data/logs/moonraker.log` usually names the error. If only the touchscreen is frozen, [restart it](fluidd.md#restart-the-touchscreen-app).

## Klipper says `Can not update MCU 'mcu' config as it is shutdown`

Klipper restarted while a heater was on, and the board running that heater shut down. Tap **Firmware restart** on the touchscreen, or run `FIRMWARE_RESTART` from Fluidd's console.

## Klipper says `Option 'serial' in section 'mcu' must be specified`

Klipper and the touchscreen show this when `~/printer_data/config/printer.cfg` is empty. A factory reset isn't needed. Over SSH, put back `printer.cfg` from the newest backup of a Valve Oil install or update, and run the installer again, which puts back its own changes to the file:

```bash
cd ~/printer_data && ls -t vo-before-install-*.zip | head -1
unzip -p <that backup>.zip config/printer.cfg > config/printer.cfg
cd ~/valve-oil && ./install.sh
```

Then tap **Firmware restart** on the touchscreen, or run `FIRMWARE_RESTART` from Fluidd's console. Calibration saved since that backup, such as an input shaper result, isn't in it, so run it again.

## The toolhead is stuck in the filament cutter

If a cut stopped with the toolhead pressed against the cutter, homing Y can catch on it. Turn the motors off with `M84`, or turn the printer off, slide the toolhead away from the cutter by hand, then home. On the Max 4, Plus 5, and Q2 the cutter is at the front left, so slide the toolhead right. On the Smart 5 it's at the front right, so slide it left.

## A filament change without a QIDI Box doesn't stop for a new spool

A filament change you add in the slicer, such as OrcaSlicer's **Change filament** on a layer, switches to another tool. With no USB Box, or with **Use QIDI Box** off, nothing loads the new tool's filament, so the printer purges at the chute and goes on with the filament already loaded. To swap the spool by hand partway through a print, add a pause at that layer instead (OrcaSlicer's **Add pause**). When the print pauses, unload and load from the touchscreen, Fluidd, or Valve Oil UI, then resume.

## The camera doesn't show in Fluidd

QIDI's `makerbase-webcam.service` can write an empty `device:` line into `~/printer_data/config/crowsnest.conf` at boot, and then Fluidd shows no camera. Run `sudo systemctl restart makerbase-webcam` over SSH. The camera comes back about 30 seconds later. If it still doesn't, `systemctl status crowsnest` and the end of `~/printer_data/logs/crowsnest.log` show why.

## Restore a backup

Every install and uninstall saves a backup `.zip` of your configuration under `/home/qidi/printer_data/`, named `vo-before-install-...zip` or `vo-before-uninstall-...zip`. Links in the config folder are saved as links, without the files they point to, and a restore makes the same links again.

Restore interactively over SSH:

```bash
cd ~/valve-oil && ./restore.sh
```

Restore a specific backup:

```bash
cd ~/valve-oil && ./restore.sh --backup /home/qidi/printer_data/<backup-name>.zip
```

Restore refuses while a print is running or paused, or a heater is on. It stops Klipper, puts the backup's files back, and starts Klipper again. It uses `sudo` with QIDI's default password, `qiditech`, and asks for yours if it has been changed.

A backup made by an update holds the configuration of the release before it. Restore can't put that release's Klipper and programs back, so after restoring such a backup it installs the release the printer has over it, as an update would. Klipper then starts, with your settings from the backup.

A `vo-before-install-...zip` backup puts back the configuration from before Valve Oil, but Valve Oil's changes outside the config folder stay. Run [Uninstall](install.md#uninstall) afterwards to undo them.

If restore completed and the recovery sentinel is still present, clear it with:

```bash
cd ~/valve-oil && ./install.sh --clear-recovery-sentinel
```

To remove everything instead, see [Uninstall](install.md#uninstall).

## Box link monitor

When a Box drops with `Lost communication with MCU 'mcu_boxN'`, nothing records why by default. The Box link monitor does. It's **off by default**. Turn it on from Fluidd's console:

```gcode
SAVE_VARIABLE VARIABLE=vo_box_link_monitor VALUE=1
```

It writes `printer_data/logs/vo_box_link.log`, which the [support bundle](#reporting-a-problem) includes. Set the variable back to `0` to stop recording. Both take effect without a restart.

**To find out why a Box dropped:**

1. Turn the Box off and on before printing.
2. After a drop, use `RESTART` or restart the Klipper service, not `FIRMWARE_RESTART`, so the monitor reads the Box before Klipper restarts it.

### Reading the log

The `reset-reason mcu_boxN` lines give the most serious reset each Box has had since it was turned on:

- `PowerOn`: nothing but power-on, or a power dip.
- `Software`: Klipper restarted the Box with `FIRMWARE_RESTART`, and nothing more serious happened.
- `IndependentWatchdog`: the Box's firmware stopped responding and its watchdog restarted it at least once.

## The printer running low on memory

The printers have 486 MB of memory. When something takes most of it, the system pushes everything else out to make room, and Klipper can stop for a few seconds. A print can then lose steps and shift its layers. Add-ons are the usual cause, since they run alongside Klipper and Moonraker.

Valve Oil keeps `printer_data/logs/vo_memory.log` for this. It's in Fluidd's log list and the [support bundle](#reporting-a-problem). When the printer's available memory drops below 64 MB, or falls 60 MB within 5 seconds on its way there, the log records the time, memory and swap, and the processes holding the most memory and those that grew the most, with how much each grew. It also adds up the processes of each name, since a program can start many of them, as SSH does for each connection. A line follows once memory has recovered, with how low it went and for how long. Look for the process, or the name, that grew by a hundred megabytes or more in seconds. The biggest process isn't always the cause, since others' memory goes to swap to make room. If it's an add-on, update it or remove it. A burst of SSH connections comes from something on your network logging in over and over. Either way, [report it](#reporting-a-problem) with the support bundle if it keeps happening.

Each snapshot also gives the memory the kernel holds and can't free, normally 25 to 30 MB. When that is in the hundreds, no program is to blame and only restarting the printer gives it back. Restart it, and [report it](#reporting-a-problem) with the support bundle, which holds the kernel's own report of what it held when it ran out.

## Diagnostics

**Diagnostics**, on the Diagnostics tab of Valve Oil UI's [System](valve-oil-ui.md#diagnostics) screen, checks the printer's `klippy.log` for faults Valve Oil knows, and says what each one means and what to do. Pick how far back to look: since Klipper last started, the last 24 hours, or the whole log. **Download report** saves what it found, to attach to an issue. **Download support bundle** downloads the [support bundle](#reporting-a-problem), which includes the last report.

Each finding says whether it needs you:

- **Needs attention:** it happened, and the Valve Oil release installed now doesn't fix it.
- **Fixed by the release installed now:** it happened on an earlier release.
- **Valve Oil repaired it:** it happened, and Valve Oil repaired it each time before it failed anything.
- **For reference:** QIDI's error codes, with the lines before each.

To check a log someone sent, run `python3 scripts/check_klippy_log.py klippy.log` from a copy of this repository. It also takes a support bundle's zip.

### Box unload stopped inside a cancelled part

A filament change ran inside a part you'd cancelled, and its moves were dropped, so the filament wasn't cut or pulled back. The current release lets a filament change's moves through a [cancelled part](qidi-box.md#filament-changes-inside-a-cancelled-part). If Diagnostics says it needs attention, update Valve Oil. To free the filament, see [Filament caught at the toolhead](qidi-box.md#filament-caught-at-the-toolhead).

### Box slot step clock

The Box's slot motor timing got out of step with Klipper's, so an unload pulled that slot back late or in bursts and the toolhead sensor never cleared. Diagnostics names the slot and how far off it was. It also shows **A slot's step clock was reset during a Box feed** when a load or unload homed another slot while the Box was feeding.

The current release lines the timing back up before each unload, so this needs nothing from you. If Diagnostics says it needs attention, update Valve Oil. Until then, restarting Klipper clears it until the next print start. On the Q2, which has no QIDI Box auto-feed, nothing lines the timing up before an unload.

### The Box switched off a slot motor Klipper had on

The Box switched off a slot motor that Klipper still had on, so Klipper's next move of that slot didn't move the filament. If a load, unload, or jog of that slot didn't move the filament, run it again. [Report it](#reporting-a-problem) with the support bundle.

### The Box fed a slot during a Valve Oil move

The Box fed a slot, or switched its motor off, while Valve Oil was moving that slot: a [jog](qidi-box.md#moving-a-slot-by-hand), a spool turn, a spool tag read, or a Box load or unload move. The slot's filament may not be where either expected. Check the slot before its next load, and [report it](#reporting-a-problem) with the support bundle.

### The Box fed a slot while Klipper was moving it

The Box's auto-feed drove a slot's motor while Klipper was moving that slot, fed again after auto-feed was aborted, or the abort dropped Klipper's moves for that slot. Diagnostics says which. Check the slot's filament before its next load. If a load or unload stopped around that time, free the filament and run it again. [Report it](#reporting-a-problem) with the support bundle.

### Toolhead load-cell readings lost

Two parts of QIDI's code asked the toolhead's load cell for a reading at the same moment, and both lost it (`Data error, discard the data value=999.9` in `klippy.log`). A Box load around that time can stop with `QDE_004_024`, the filament failed to enter the extruder, whether or not it did. Check the filament at the nozzle and run the load again. [Report it](#reporting-a-problem) if it recurs.

### A board stopped taking Klipper's commands

A board, usually the toolhead board (THR), stopped taking Klipper's commands for several seconds while it went on sending its reports. On the THR the nozzle cools, and Klipper shuts down with an error that names something else, such as `Heater extruder not heating at expected rate`, `Probing failed due to printer shutdown`, or `MCU 'THR' shutdown: Missed scheduling of next digital out event`. The console says so, for example `THR took no commands from Klipper for about 42 s`.

Turn the printer off and reseat the board's cable at both ends. Where screws hold a plug, loosen them, push the plug fully in, and tighten them again. If it keeps happening, [report it](#reporting-a-problem) with the support bundle and say where the toolhead was each time.

### A board ran events late

`THR ran 3 timed events late, by up to 4.2 ms, and carried on.` in the console means Klipper's commands reached the toolhead board after they were due. The board ran them as soon as they came, and the print goes on. A few of these at a busy moment do no harm. If they keep coming, or a print shows marks where they did, [report it](#reporting-a-problem) with the support bundle.

### The load cell stopped giving readings

Homing or probing stopped with `WEIGHT sensor error`, and the console says `Load-cell probe stopped because the load cell gave no usable readings`. The toolhead board stopped the move because it couldn't tell whether the nozzle touched the bed. Turn the printer off, reseat the toolhead's cables, and home again. If it comes back, contact QIDI support about the load cell. When the console says `Load-cell probe endstop sync failure` instead, a board or Klipper answered too late. [Report it](#reporting-a-problem) if it keeps happening.

### A board's connection keeps losing Klipper's commands

Klipper had to send a board, usually the toolhead board (THR), its commands again and again because the board didn't get them. A healthy board needs no resends. The console says so, for example `Klipper had to resend commands to THR 9 times in the last 10 minutes`, and repeats it at most once an hour. A printer warning, such as `The connection to THR keeps losing Klipper's commands.`, stays until the board has gone an hour without a resend or Klipper restarts. Each loss delays the board's commands, heater changes included. A longer one [stops the board taking commands](#a-board-stopped-taking-klippers-commands) and can end a print.

Turn the printer off and reseat the board's cable at both ends. Where screws hold a plug, loosen them, push the plug fully in, and tighten them again. Check the cable for damage where it bends. If it keeps happening, replace the cable or contact QIDI support.

### A closed-loop motor driver isn't answering

On the Max 4, the X or Y closed-loop motor driver went more than 30 seconds without answering Klipper as ready. The console and the printer warnings say which, for example `The Y closed-loop motor driver has been silent or not ready for over 30 seconds`, and the warning stays until the driver answers. Each Klipper start takes a few seconds before the drivers answer, and that isn't counted.

Check that motor's cable, then turn the printer off and on. If it comes back, or it started after a QIDI firmware update, see [The closed-loop motor driver update failed](#the-closed-loop-motor-driver-update-failed), and [report it](#reporting-a-problem) with the support bundle.

### Box unload stopped with filament at the toolhead

An unload pulled the filament back and the toolhead filament sensor still detected it. If Diagnostics also shows a [slot step clock](#box-slot-step-clock) or a [cancelled part](#box-unload-stopped-inside-a-cancelled-part), that's the cause. Otherwise see [Filament caught at the toolhead](qidi-box.md#filament-caught-at-the-toolhead).

### QIDI error codes

Diagnostics lists every error code QIDI's Box code reported, `Code:QDE_004_008; Message:Extruder unloading failure.` for example, with the lines before it. The Box's codes:

| Code | Means |
|---|---|
| `QDE_004_001` | A slot didn't load to the Box hub; check the slot's filament and reload it |
| `QDE_004_003` | A slot didn't unload; unload it again |
| `QDE_004_005` | Load the slot named first |
| `QDE_004_006`, `QDE_004_024` | The filament didn't reach, or enter, the extruder |
| `QDE_004_008`, `QDE_004_009`, `QDE_004_025` | The extruder didn't unload; see [Box unload stopped with filament at the toolhead](#box-unload-stopped-with-filament-at-the-toolhead) |
| `QDE_004_013` | The Box couldn't feed a spool that's tangled or stuck. See [When a spool is tangled](qidi-box.md#when-a-spool-is-tangled) |
| `QDE_004_016` | A slot ran out |
| `QDE_004_019` | Check that the PTFE tube isn't bent |
| `QDE_004_023` | Automatic reload after a runout failed |

## Reporting a problem

Open a [GitHub issue](https://github.com/thelegendtubaguy/valve-oil/issues/new/choose) and pick the form that fits. Each form asks for the printer details below, and for the logs that show what happened.

The quickest way is **Open an issue**, under **Report a problem** on Valve Oil UI's [Updates](valve-oil-ui.md#updates) screen or on its [Diagnostics](valve-oil-ui.md#diagnostics) tab. It has you download the support bundle, `valve-oil-support-<printer>-<time>.zip`, before it opens the bug report form with the printer details filled in. Drag the zip into the form's **Logs and files**. **Download support bundle**, beside it, downloads the same bundle on its own.

The bundle holds the printer's logs, the kernel's messages about USB devices and drives, which show a USB drive, Box, or board dropping off the printer's USB, the kernel's warnings and errors and its messages about memory and serial ports, what the toolhead, mainboard, and Box firmware tools printed in their last three runs, the printer's Klipper config files, the last print's record and its slicer settings, how long the printer has been up, its free disk space, and whether its services are running and how often they restarted, the output of the last update, add-on change, and QIDI firmware update, the newest install and uninstall logs, the USB installer's hand-off log, the [memory log](#the-printer-running-low-on-memory) with a list of what holds the printer's memory as the bundle is made, the last [Diagnostics](#diagnostics) report with when it ran and on which release, and the printer details. Logs and config files can show the printer's network addresses, and the last print's name is in it, so look through it before you attach it. It doesn't include what the installer printed over SSH, so paste that in yourself.

For a board Valve Oil doesn't support yet, use the link in the installer's output or in the board's printer warning instead. It opens the support form with the board's report filled in.

### Printer details

SSH into the printer, paste this whole block, and copy everything it prints into the issue. It only reads and changes nothing, and it works whether or not Valve Oil is installed.

```bash
python3 - <<'PY'
import json, os, re, subprocess
def run(*cmd):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception as exc: return f"unavailable ({exc.__class__.__name__})"
home = os.path.expanduser("~")
config = os.path.join(home, "printer_data/config")
try:
    text = open(os.path.join(config, "vo_state.yaml")).read()
    try:
        state = json.loads(text)
        if "package" not in state:
            state = json.load(open(os.path.join(config, "vo_state.json")))
        print("Valve Oil:", state["package"]["version"], "installed", state["installed_at"])
    except ValueError:
        print("Valve Oil:", re.search(r"^  version: *'?([0-9.]+)", text, re.M).group(1),
              "installed", re.search(r"^installed_at: *'?([^'\n]+)", text, re.M).group(1))
except PermissionError:
    print("Valve Oil: only the qidi account can read it, so log in as qidi and run this again")
except Exception:
    print("Valve Oil: not installed")
try:
    for name, part in json.load(open("/home/qidi/update/firmware_manifest.json")).items():
        print(f"{name}: {part.get('version')} ({part.get('file')})")
except Exception as exc:
    print("Firmware manifest: unreadable", exc.__class__.__name__)
try:
    import urllib.request
    names = [("MCU", "mcu"), ("THR", "mcu THR")]
    try:
        names += [(f"BOX{n}", f"mcu mcu_box{n}") for n in re.findall(r"^\[mcu mcu_box([0-9]{1,2})\]\s*$", open(os.path.join(config, "box.cfg")).read(), re.M)]
    except OSError:
        pass
    q = "http://127.0.0.1:7125/printer/objects/query?" + "&".join(name.replace(" ", "%20") + "=mcu_version" for _, name in names)
    s = json.load(urllib.request.urlopen(q, timeout=5))["result"]["status"]
    boards = [f"{key} {s[name]['mcu_version']}" for key, name in names if (s.get(name) or {}).get("mcu_version")]
    print("Boards running:", ", ".join(boards) or "unknown")
except Exception:
    print("Boards running: unknown")
try:
    print("USB Boxes in box.cfg:", len(re.findall(r"^\[mcu mcu_box", open(os.path.join(home, "printer_data/config/box.cfg")).read(), re.M)))
except OSError:
    print("USB Boxes in box.cfg: no box.cfg")
print("Kernel:", run("uname", "-rv"))
print("Auto-updates:", "on" if os.path.isfile(os.path.join(home, "printer_data/.vo_auto_update_enrolled")) else "off")
try:
    print("zram:", "on" if "zram" in open("/proc/swaps").read() else "off")
except OSError:
    print("zram: unknown")
print("AI detection:", run("systemctl", "is-active", "algo_app.service") or "unknown")
print("THR fix backups:", "yes" if os.path.isdir(os.path.join(home, "printer_data/.vo_thr_firmware_backups")) else "no")
try:
    import urllib.request
    q = "http://127.0.0.1:7125/printer/objects/query?print_stats=state&webhooks=state,state_message"
    s = json.load(urllib.request.urlopen(q, timeout=5))["result"]["status"]
    print("Klipper:", s["webhooks"]["state"], "/", s["print_stats"]["state"])
except Exception as exc:
    print("Klipper: no answer from Moonraker", exc.__class__.__name__)
PY
```

It prints the installed Valve Oil version, QIDI's firmware versions for every board, the firmware Klipper says the mainboard, the THR, and each USB Box actually run (**Boards running**, which shows a Valve Oil build such as `open-valve-oil.5`), how many USB Boxes `box.cfg` lists, the kernel, whether automatic updates, zram, and QIDI AI detection are on, whether Valve Oil has saved toolhead board firmware backups, and Klipper's state.

### Logs

- **Support bundle:** **Download support bundle**, under **Report a problem** on Valve Oil UI's **Updates** screen, downloads `valve-oil-support-<printer>-<time>.zip`. It holds most of the logs below. See [Reporting a problem](#reporting-a-problem).
- **`klippy.log`:** in Fluidd, open **Configuration**, switch the file list to **logs**, and download `klippy.log`, or copy `~/printer_data/logs/klippy.log` over SSH. Get it right after the problem, before restarting Klipper again, since each restart starts a new log. If it's too big to attach, zip it.
- **Installer log:** each install, update, and uninstall saves `valve-oil-<run>-<date>.log` in `~/printer_data/logs`. The USB installer also saves it on the drive as `valve-oil-install.log`.
- **Installer output:** copy everything the installer printed, from the command to the end. For more detail, run it again with `--debug`, for example `~/valve-oil/install.sh --debug`.
- **Automatic update output:** `journalctl -u vo-auto-update.service --since "2 days ago"`.
- **QIDI firmware update output:** `~/.cache/valve-oil/firmware-update/update.log` and `qidi-package.log` beside it, and `journalctl -u vo-firmware-update.service --since "2 days ago"`.
- **Update now output:** `~/.cache/valve-oil/status/job.log`, the log **Show log** shows in Fluidd and Valve Oil UI.
- **Check now output:** `~/.cache/valve-oil/status/check.log`, from the last **Check now** on Valve Oil UI's Updates screen.
- **`moonraker.log`:** `~/printer_data/logs/moonraker.log`, for Fluidd or file upload problems.
- **The sliced file**, for print problems: attach the `.gcode` or `.gcode.3mf`, zipped.
