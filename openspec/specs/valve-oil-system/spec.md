# valve-oil-system Specification

## Purpose

The printer's system settings and tools in Valve Oil UI: the SSH console, logs, the state explorer, Wi-Fi, the time
zone, the clock, notifications, and the network share, which the VO screen offers too.

## Requirements

### Requirement: Every display shows the printer's clock
Valve Oil UI, the VO screen, and Fluidd SHALL show times of day on the printer's clock, which is Fluidd's own time
format setting in Moonraker's database: 12-hour when it is Fluidd's 12-hour format, else 24-hour. A change to it SHALL
reach the VO screen and an open Valve Oil UI within a minute, without a restart or reload. Valve Oil SHALL NOT change the
printer's OS locale.

#### Scenario: A 12-hour printer
- **WHEN** the printer's clock is 12-hour
- **THEN** Valve Oil UI and Fluidd show 3:04 PM where they showed 15:04, in every browser whatever its language
- **AND** the VO screen's top bar, standby and clock screensaver, the other screensavers' clocks, a print's "done at", and the time zone row show 3:04 PM

#### Scenario: Unset
- **WHEN** Fluidd's time format has never been set
- **THEN** every display shows 24-hour times, as Fluidd does

### Requirement: The clock follows the time zone until an operator picks one
While the printer's clock follows its time zone, Valve Oil SHALL set it to 12-hour when the usual clock of the zone's country is 12-hour and to 24-hour otherwise, within a minute of the zone changing, whether or not a display is open. It follows the zone from the start, and stops when an operator picks 12-hour or 24-hour or Fluidd's time format changes to anything Valve Oil didn't set. A zone with no country, such as UTC, SHALL give 24-hour.

#### Scenario: Install sets a US zone
- **WHEN** an install sets the time zone of a printer whose clock was never set to America/Chicago
- **THEN** the printer's clock becomes 12-hour, and every display shows it

#### Scenario: A printer updated from an earlier release
- **WHEN** a printer whose zone Valve Oil set to America/New_York earlier, and whose Fluidd time format nobody set, runs this release
- **THEN** its clock becomes 12-hour

#### Scenario: A 24-hour country
- **WHEN** the printer's zone is Europe/Berlin and its clock follows the zone
- **THEN** its clock is 24-hour

#### Scenario: The operator chose
- **WHEN** an operator picked 24-hour, in Valve Oil UI, on the VO screen, or in Fluidd's settings, and later sets the zone to America/Chicago
- **THEN** the clock stays 24-hour

### Requirement: Operators pick the clock
Valve Oil UI's Settings → General and the VO screen's Settings → About SHALL offer From time zone, 12-hour, and 24-hour, and show which is in effect. From time zone SHALL name the clock it gives. A pick SHALL apply to the whole printer, not to one browser.

#### Scenario: Pick 24-hour on a US printer
- **WHEN** an operator picks 24-hour in Valve Oil UI on a printer in America/Chicago
- **THEN** every display, in every browser, shows 24-hour times within a minute

#### Scenario: Back to the time zone
- **WHEN** an operator picks From time zone after picking 24-hour on a printer in America/Chicago
- **THEN** the clock becomes 12-hour and follows the zone again

### Requirement: The support bundle says which clock the printer uses
The support bundle's printer details SHALL give the printer's clock, 12-hour or 24-hour, and why: from the time zone with the zone's country, or chosen with Fluidd's value. The bundle SHALL hold Valve Oil's record of the clock when there is one.

#### Scenario: A bundle from a US printer that follows its zone
- **WHEN** an operator downloads a support bundle from a printer in America/Chicago whose clock follows the zone
- **THEN** its printer details say the clock is 12-hour, from the time zone, country US

### Requirement: Uninstall takes back the clock Valve Oil set
Uninstall SHALL remove the printer's clock when it is still the one Valve Oil set, and SHALL remove Valve Oil's record of it. A clock an operator chose SHALL stay.

#### Scenario: Uninstall on a US printer that followed its zone
- **WHEN** Valve Oil set the clock to 12-hour from America/Chicago and nobody changed it, and the operator uninstalls
- **THEN** Fluidd's time format is unset again, and Fluidd shows 24-hour times

#### Scenario: Uninstall after a choice
- **WHEN** an operator picked 12-hour, and later uninstalls
- **THEN** Fluidd still shows 12-hour times

### Requirement: Joining a Wi-Fi network from Valve Oil UI
Valve Oil UI SHALL join a listed Wi-Fi network, asking for its password when it needs one. The printer SHALL keep its current network until the new one connects and has an address, and a join that fails or doesn't finish in time SHALL leave the printer on its previous network. Joining SHALL be refused while a print is running or paused, and no password SHALL appear in any answer, log, or support bundle.

#### Scenario: Joined
- **WHEN** an operator joins a listed network with the right password
- **THEN** the printer moves to that network and stays on it after a reboot, and QIDI's Wi-Fi page shows it as the connected network

#### Scenario: Wrong password
- **WHEN** an operator joins a network with a wrong password
- **THEN** the printer stays on its previous network and Valve Oil UI says the password was wrong

### Requirement: Valve Oil UI shows the printer's network
Valve Oil UI SHALL show whether the printer is connected over Wi-Fi and, on a printer with an Ethernet port an operator can reach, over Ethernet, with its address on each, and SHALL list the Wi-Fi networks the printer sees, strongest first, with the one it is on, each network's signal and band, and whether it needs a password.

#### Scenario: Networks are listed
- **WHEN** the operator opens Settings → Network on a printer that isn't printing
- **THEN** the printer scans and Valve Oil UI lists the networks it found by name, including names with colons, quotes, or characters outside ASCII exactly as broadcast, and marks the one the printer is on

#### Scenario: A link with no network
- **WHEN** an interface has a link but only the address the printer gives itself when no network answers (169.254.x.x)
- **THEN** Valve Oil UI shows that interface as not connected

#### Scenario: No reachable Ethernet port
- **WHEN** the operator opens Settings → Network on a printer whose Ethernet port is inside the case, such as the Smart 5
- **THEN** Valve Oil UI shows no Ethernet

### Requirement: Listing Wi-Fi networks changes nothing
The status service SHALL list networks through the `wpa_supplicant` QIDI's firmware runs, through its control interface, sending it nothing that changes a network or the connection, one scan at a time. It SHALL return no Wi-Fi password and no access point's hardware address.

#### Scenario: The scan can't run
- **WHEN** sudo doesn't accept the printer's default password, or `wpa_supplicant` isn't running on the Wi-Fi adapter
- **THEN** Valve Oil UI says why the scan failed, and the last list stays

### Requirement: Wi-Fi is not scanned during a print
A scan SHALL be refused while a print is running or paused, while the print state can't be read, and on a printer without a Wi-Fi adapter.

#### Scenario: A print is running
- **WHEN** a scan is asked for while a print is running or paused
- **THEN** it is refused with that reason, and nothing is sent to `wpa_supplicant`

### Requirement: Turning Wi-Fi off and on
Valve Oil UI and the VO screen SHALL turn the printer's Wi-Fi off and on through the status service. Turning Wi-Fi off SHALL be offered, and done, only while the printer is connected over Ethernet with an address, and turning it on SHALL be offered whenever it is off. Both SHALL be refused while a print is running or paused, while the print state can't be read, and while a scan, a join, or another switch runs. While QIDI's Wi-Fi switch can't be read, neither SHALL be offered.

#### Scenario: Off on Ethernet
- **WHEN** an operator turns Wi-Fi off on a printer connected over Ethernet
- **THEN** the printer leaves its Wi-Fi network and stays reachable over Ethernet

#### Scenario: Wi-Fi only
- **WHEN** the printer is connected over Wi-Fi alone, or Valve Oil UI asks to turn Wi-Fi off after Ethernet was unplugged
- **THEN** Valve Oil UI and the VO screen offer no way to turn Wi-Fi off, and the status service refuses the request with that reason

#### Scenario: On again
- **WHEN** an operator turns Wi-Fi on
- **THEN** the printer reconnects to its saved network, and Valve Oil UI and the VO screen list the networks it sees once it has connected

#### Scenario: A print is running
- **WHEN** Wi-Fi is to be turned off or on while a print is running or paused
- **THEN** it is refused with that reason, and nothing is sent to `wpa_supplicant`

### Requirement: Wi-Fi stays off through a restart
The status service SHALL keep the choice to turn Wi-Fi off or on in QIDI's own Wi-Fi switch, so that QIDI's touchscreen app shows it and applies it at its start. When the status service starts with the VO screen on the touchscreen and the switch off, it SHALL turn Wi-Fi off again only while the printer is connected over Ethernet, and otherwise SHALL leave Wi-Fi on and turn the switch on. A choice the switch couldn't keep SHALL leave Wi-Fi on.

#### Scenario: Restart after turning Wi-Fi off
- **WHEN** an operator turned Wi-Fi off on a printer connected over Ethernet, and the printer restarts
- **THEN** Wi-Fi is off again after the restart, whichever touchscreen app runs

#### Scenario: No Ethernet at a start
- **WHEN** Wi-Fi was turned off and the printer starts with the VO screen on the touchscreen and no Ethernet connection
- **THEN** Wi-Fi stays on and its switch shows on, so the printer stays on its Wi-Fi network

#### Scenario: Moonraker doesn't save the switch
- **WHEN** an operator turns Wi-Fi off and Moonraker doesn't save the switch
- **THEN** Wi-Fi is left on and the operator is told why

### Requirement: Operators set the printer's time zone
Valve Oil UI and the VO screen SHALL show the printer's time zone and its current local time, and SHALL set the printer's system time zone to any zone the printer's zone database knows. Valve Oil UI SHALL offer the browser's zone in one tap. Setting the zone SHALL work whatever the qidi password is, SHALL refuse a name the printer doesn't know, and SHALL change nothing else on the printer.

#### Scenario: Set from Valve Oil UI
- **WHEN** an operator picks America/Chicago in Valve Oil UI's Settings
- **THEN** the printer's system time zone becomes America/Chicago and stays after a reboot
- **AND** the VO screen's clocks show Chicago time within a minute, without restarting

#### Scenario: Set on the touchscreen
- **WHEN** an operator picks a region and then a place on the VO screen's time zone page
- **THEN** the printer's system time zone becomes that zone, and Valve Oil UI shows it

#### Scenario: An unknown name
- **WHEN** a zone name the printer's zone database doesn't hold is posted
- **THEN** it is refused with that reason and the printer's zone is unchanged

### Requirement: An install sets the time zone once
An install or update SHALL set the printer's time zone only while the printer is on UTC and Valve Oil has never set it, from the update window's saved zone when an operator or browser chose one, else from a geolocation lookup of the printer's public address. A printer on any other zone SHALL keep it.

#### Scenario: A printer still on UTC
- **WHEN** an install runs on a printer on UTC that Valve Oil has never set the zone on, and the lookup answers Europe/Berlin
- **THEN** the printer's zone becomes Europe/Berlin, and the install says it set it and from where

#### Scenario: A zone the operator chose
- **WHEN** an install or update runs on a printer whose zone isn't UTC, or whose zone Valve Oil already set
- **THEN** the zone is left alone and no lookup is made

#### Scenario: Offline
- **WHEN** neither lookup answers
- **THEN** the printer stays on UTC, the install says so and goes on, and the next install or update tries again
- **AND** a second lookup service is tried when the first fails, and an answer the printer's zone database doesn't hold counts as no answer

### Requirement: Uninstall puts the time zone back
Uninstall SHALL set the printer's time zone back to the zone it had before Valve Oil first set it, and remove Valve Oil's record of it. A printer whose zone Valve Oil never set SHALL keep its zone.

#### Scenario: Uninstall after the install set the zone
- **WHEN** Valve Oil set the zone from UTC to Europe/Berlin and the operator later uninstalls
- **THEN** the printer is on UTC again after the uninstall

### Requirement: A shell on the printer
Valve Oil UI SHALL have an **SSH console** whose terminal runs an interactive login shell on the printer as `qidi`, with that user's groups, home folder, and environment. Full-screen programs, colors, and resizing SHALL work as they do over SSH, and `sudo` SHALL ask for the password as it does over SSH.

#### Scenario: Running a command
- **WHEN** a signed-in operator types `df -h` and presses Enter
- **THEN** the shell runs it on the printer as `qidi` and the terminal shows its output

#### Scenario: A full-screen program
- **WHEN** the operator runs `top` and then makes the browser window narrower
- **THEN** `top` fills the terminal, redraws at the new size, and quits on `q`

### Requirement: Copy and paste
The terminal SHALL copy selected text with Ctrl+Shift+C (Cmd+C on a Mac), the Copy button, or the right-click menu, and paste with Ctrl+Shift+V (Cmd+V on a Mac), the Paste button, or the right-click menu. Ctrl+C SHALL interrupt the running program. Copied text SHALL be the text shown, without trailing spaces on its lines.

#### Scenario: Copying output
- **WHEN** the operator selects a line of output and presses Ctrl+Shift+C
- **THEN** the clipboard holds that line's text, and the shell receives nothing

#### Scenario: Ctrl+C with a selection
- **WHEN** a program is running and the operator presses Ctrl+C
- **THEN** the program is interrupted, whether or not text is selected

### Requirement: Pasting several lines asks first
Pasting text of more than one line SHALL show the lines and ask whether to paste and run them, paste them without running, or cancel. It SHALL warn when a line restarts Klipper. Pasting one line SHALL paste it without asking.

#### Scenario: Paste without running
- **WHEN** the operator pastes four lines at the shell's prompt and chooses Paste without running
- **THEN** the four lines are on the shell's command line and none has run

#### Scenario: A pasted line restarts Klipper
- **WHEN** one of the pasted lines is `sudo systemctl restart klipper`
- **THEN** the question says which line restarts Klipper and that it stops a print

### Requirement: Sign-in with the qidi password
The console SHALL ask only for the `qidi` password before starting a shell, and SHALL start one only when the password is that user's current password. While that password is QIDI's default, the console SHALL start and unlock shells without asking. The password SHALL never be stored, logged, or kept in the browser. After three wrong passwords in a row, the next sign-in SHALL wait 30 seconds.

#### Scenario: Right password
- **WHEN** the operator enters the `qidi` password, as changed in Settings or over SSH
- **THEN** the console connects and shows a new shell

#### Scenario: QIDI's default password
- **WHEN** the operator opens the console on a printer whose `qidi` password is still QIDI's default
- **THEN** the console shows a new shell without asking for a password

#### Scenario: Wrong passwords
- **WHEN** a wrong password is entered three times in a row
- **THEN** each says the password is wrong, no shell starts, and sign-in is refused for 30 seconds from any browser

### Requirement: Access follows Moonraker authorization
The console's service SHALL accept a browser only if Moonraker authorizes it, by trusted address or by a one-shot token from its session, and only from the printer's own web origin. It SHALL listen only on the printer's loopback address.

#### Scenario: A page from another origin
- **WHEN** a page served from another site opens the console's WebSocket in a browser on a trusted network
- **THEN** the connection is refused and no shell starts

### Requirement: A shell outlives its page for 10 minutes
A shell SHALL keep running for 10 minutes after the last page showing it closes, reloads, or loses its connection, and the same browser SHALL reattach to it without the password, with its recent output. After 10 minutes detached it SHALL end. Disconnect SHALL end it at once, as SHALL the shell exiting.

#### Scenario: Reload
- **WHEN** the operator reloads the page while `tail -f` runs in the console
- **THEN** the console reattaches to the same shell, shows the recent output, and `tail -f` is still running

#### Scenario: Gone for longer
- **WHEN** the page has been closed for more than 10 minutes
- **THEN** the shell and its programs have ended, and opening the console asks for the password and starts a new shell

#### Scenario: The service restarts
- **WHEN** an update restarts the console's service
- **THEN** its shells end, and the console says the session ended and offers to sign in again

### Requirement: The console locks when idle
After 30 minutes without typing in a shell, the console SHALL lock that session and ask for the password before showing or taking input again, unless the password is QIDI's default. The shell SHALL keep running while locked, and the right password SHALL reattach to it.

#### Scenario: Back after lunch
- **WHEN** the operator returns after 40 minutes without typing, with the page still open
- **THEN** the console asks for the password, and after it shows the same shell with what ran meanwhile

### Requirement: One page shows a shell at a time
A shell SHALL be shown on one page at a time. Opening it on a second page of the same browser SHALL move it there, and the first page SHALL say it is open elsewhere and offer to bring it back. At most four shells SHALL run at once; signing in for a fifth SHALL say so and start none.

#### Scenario: A second browser tab
- **WHEN** the console is open in one tab and the operator opens it in another tab of the same browser
- **THEN** the second tab shows the shell, and the first says it is open in another tab, with a button to use it here

### Requirement: The console is a window over any screen
A top-bar button and Ctrl+` SHALL open the console in a window over the current screen that can be moved, resized, docked to the bottom or right, minimized, and closed, with copy, paste, clear, text size, full screen, and disconnect, and the quick commands. It SHALL keep its shell while the operator moves between screens. On a phone it SHALL open full screen. System SHALL have no console tab; a link to the tab it had SHALL open the window.

#### Scenario: Moving between screens
- **WHEN** the operator pops out the console, starts `tail -f`, and goes from Home to Files
- **THEN** the window stays open with `tail -f` running

#### Scenario: Closing the window
- **WHEN** the operator closes the pop-out window
- **THEN** the shell keeps running and the top-bar button shows it again

### Requirement: Autocomplete at the prompt
While the operator types a command at the shell's prompt, the console SHALL suggest completions from Valve Oil's list of printer commands and from the shell's history. The best SHALL show as grey text after the cursor and the others in a list, each from Valve Oil's list with a short description. Tab or → SHALL accept, ↑ and ↓ choose, and Esc dismiss. No suggestions SHALL show while a program runs.

#### Scenario: Suggestions as you type
- **WHEN** the operator types `sudo systemctl rest` at the prompt
- **THEN** the console suggests restarting Moonraker, Klipper, and Valve Oil's services, and Tab puts the highlighted one on the command line without running it

#### Scenario: Inside a program
- **WHEN** a program such as `nano` or `python3` is running
- **THEN** no suggestions show, and Tab and the arrows go to the program

### Requirement: Commands that stop a print are marked
A command in Valve Oil's list that restarts or stops Klipper or the printer SHALL be tagged as stopping a print wherever the console suggests or lists it. While a print runs, running such a command from the quick commands or the suggestions SHALL ask first. A command the operator types SHALL run as typed.

#### Scenario: Restarting Klipper during a print
- **WHEN** a print is running and the operator chooses a quick command that restarts Klipper
- **THEN** the console asks first, and runs it only if the operator confirms

### Requirement: Quick commands
The console SHALL show a row of quick commands that run in the shell when chosen while it waits at its prompt. Valve Oil SHALL supply commands for its logs, services, disk, memory, processes, network, and the config folder. Operators SHALL be able to add, rename, and remove their own, which Valve Oil UI SHALL save on the printer for every browser.

#### Scenario: Running a quick command
- **WHEN** the shell is at its prompt and the operator chooses Disk use
- **THEN** the shell runs `df -h` and shows its output

#### Scenario: A command added in another browser
- **WHEN** an operator adds a quick command in one browser
- **THEN** it is in the console's quick commands in every browser connected to the printer

### Requirement: Phone keys
On a touch screen, the console SHALL show a row of keys a phone keyboard lacks: Esc, Tab, Ctrl, Alt, and the four arrows. Ctrl and Alt SHALL apply to the next key typed.

#### Scenario: Ctrl+C from a phone
- **WHEN** the operator taps Ctrl and then types `c` on the phone keyboard
- **THEN** the running program is interrupted

### Requirement: Shells never take the CPU from Klipper
Programs started from the console SHALL run at a lower CPU priority than Klipper and Moonraker and off the CPUs Valve Oil gives Klipper, as other Valve Oil services do.

#### Scenario: A heavy command during a print
- **WHEN** the operator runs a CPU-heavy command in the console during a print
- **THEN** it runs on the CPUs Klipper doesn't use, below Klipper's priority

### Requirement: The console's service is installed with the package and runs only when used
Install and update SHALL provide the console's service and its nginx route under the same recognition, preservation, journaling, rollback, and restoration as the other package services. The service SHALL start when a browser first connects and exit once no browser is connected and no shell runs, so it uses no memory while the console is not in use.

#### Scenario: Idle printer
- **WHEN** no browser has opened the console since the printer started, or every shell has ended
- **THEN** no process of the console's service is running

#### Scenario: Uninstall
- **WHEN** Valve Oil is uninstalled
- **THEN** the console's units are stopped, disabled, and removed while unchanged, and the nginx site no longer routes to it

### Requirement: The console doesn't keep calling an absent service unseen
When the console's service doesn't answer, the console SHALL keep trying only while its window shows on a visible page, and SHALL try again when it's opened or the page is shown. A shell the page had in the last 10 minutes SHALL be sought regardless, so it isn't left to end.

#### Scenario: Service missing, window closed
- **WHEN** the console said the service is unavailable and the operator closed its window
- **THEN** the page stops trying, and opening the window tries again

#### Scenario: Connection lost with a shell running
- **WHEN** the connection drops while a shell runs and the window is closed
- **THEN** the console reconnects to the same shell as soon as the service answers

### Requirement: Following a log reads only what's new
Valve Oil UI's log viewer SHALL first read the end of a log, and then, when following or refreshed, only what was written since its last read. Following SHALL wait while the page is hidden and catch up when it's shown. **Show more** SHALL read only the older lines it adds, and SHALL not be offered once the viewer holds its line limit or the whole log. The size the viewer says it shows SHALL be in bytes. A log rolled over while open SHALL be read again from the new file's end.

#### Scenario: Following through a print
- **WHEN** an operator follows `klippy.log` for an hour during a print
- **THEN** each read carries only the lines written in the seconds since the last one

#### Scenario: Rolled over while followed
- **WHEN** `klippy.log` rolls over at midnight while the viewer follows it
- **THEN** the viewer shows the end of the new `klippy.log`, from its first line if it is short

#### Scenario: At the line limit
- **WHEN** the viewer holds its 20,000 lines
- **THEN** **Show more** is not offered

### Requirement: System's tools don't ask the printer from a hidden page
While the page is hidden, Valve Oil UI's Diagnostics charts SHALL stop collecting and the state explorer SHALL stop querying. A chart's lines SHALL break for the hidden time.

#### Scenario: Tab left in the background
- **WHEN** an operator opened Diagnostics with a chart of an unsubscribed `gcode_macro` variable, then switched to another browser tab
- **THEN** the printer gets no query from that page until the operator comes back, and the chart's line breaks for that time

### Requirement: The state explorer reads its objects together
The state explorer SHALL read all its open objects that the page doesn't subscribe to with one request every 2 seconds, and `configfile` and `gcode`, which change only when Klipper restarts, once each time they're opened and after each Klipper start.

#### Scenario: Several objects open
- **WHEN** an operator opens `gcode`, `gcode_macro VARS`, and `gcode_macro PRINT_START` in the state explorer
- **THEN** `gcode` is read once, and the other two are read together every 2 seconds

### Requirement: The console's command help comes with Klipper's command list
Valve Oil UI's console SHALL show each command's help from the command list it reads when Klipper starts, without asking Klipper again for each screen. A Klipper whose command list has no help SHALL be asked for it once per start.

#### Scenario: Opening the Console
- **WHEN** an operator opens Home and then the Console
- **THEN** the command list shows every command's help and Klipper gets no help request

### Requirement: Printer details name the firmware each board runs
Printer details SHALL give the firmware the mainboard, the THR, and each USB Box in box.cfg report to Klipper, beside QIDI's firmware versions from its update package, so a report shows a board that runs Valve Oil's firmware or another build. Before Klipper has reported a board's firmware, they SHALL say it is unknown.

#### Scenario: A printer whose THR runs Valve Oil's firmware
- **WHEN** an operator opens an issue from a Max 4 whose THR runs `02.02.01.08-valve-oil.1`
- **THEN** its printer details list QIDI's THR firmware `02.02.01.08` and say the THR runs `02.02.01.08-valve-oil.1`

#### Scenario: Klipper hasn't reported the boards
- **WHEN** an operator downloads a support bundle before Klipper has reported any board's firmware
- **THEN** its printer details say the boards' firmware is unknown

### Requirement: Operators set up notifications
Valve Oil UI's Settings SHALL let an operator add, edit, remove, and test up to 10 services that get messages about the printer, from every service Apprise knows that isn't a program on the printer itself. No account of Valve Oil's or Apprise's SHALL be needed. For each, the operator SHALL pick the events it gets and, where the service takes one, whether a camera photo goes along. An address Apprise doesn't recognize SHALL be refused with why.

#### Scenario: Adding a service
- **WHEN** an operator picks Telegram, enters the bot token and chat ID, and adds it
- **THEN** it is listed with the events that need someone or end a print and no photo, and Send test sends it a message and says whether the service took it

#### Scenario: Something is missing
- **WHEN** an operator fills in a service's user name without the password it goes with
- **THEN** the form names the field still needed, and the service can't be added

### Requirement: The printer sends notifications
The printer SHALL tell every service that picked it about a print that started, finished, was cancelled, or failed with Klipper's reason, a print that paused without the operator asking with why, its resume, and Klipper stopping. The operator's own pause and resume SHALL send nothing. Messages SHALL carry the printer's name and be in the VO screen's language. Sending SHALL NOT take memory or CPU a print needs.

#### Scenario: A tangled spool
- **WHEN** a print pauses because a Box slot's spool is tangled
- **THEN** the services that picked it get one message that the spool is tangled, and nothing more until the print resumes, pauses again, or ends

#### Scenario: Klipper restarts between prints
- **WHEN** Klipper stops and is ready again within 30 seconds with no print running
- **THEN** no message is sent

### Requirement: Each event is told once
One end of a print SHALL give one message, with the best reason known within a few seconds. A restart of the service, Moonraker, Klipper, or the printer SHALL neither repeat a message nor lose the end of a print. A message that fails SHALL be tried again for about 20 minutes, except one about a pause that is over, and Valve Oil UI SHALL show why the last message to a service failed.

#### Scenario: A power cut during a print
- **WHEN** the printer loses power during a print and starts again
- **THEN** one message says the print failed because the printer or Klipper restarted before it finished

#### Scenario: Wi-Fi is away
- **WHEN** a print finishes while the printer can't reach the service, and it can again 5 minutes later
- **THEN** the message arrives without its photo

### Requirement: Notification addresses stay on the printer
The addresses, which hold tokens and passwords, SHALL be readable only by the printer's own user. Valve Oil UI, the logs, and the support bundle SHALL NOT show one whole. Uninstall SHALL keep them for a later install and remove everything else notifications put on the printer. A printer with no service set up SHALL NOT be followed for notifications.

#### Scenario: Looking at a service set up before
- **WHEN** an operator opens a service to edit it
- **THEN** its address shows with its secrets masked, and saving without a new address keeps it

### Requirement: Operators set up a network share
Valve Oil UI's Settings SHALL let an operator set up, change, and remove one network share over SMB, NFS, or FTP, with its server, its folder, and, for SMB and FTP, a user name and password. Saving SHALL first open the share, and a share that can't be opened SHALL NOT be saved and SHALL say why. Files in Valve Oil UI and on the VO screen SHALL offer the share only once one is set up.

#### Scenario: Setting up a share
- **WHEN** an operator enters an SMB server, folder, user name, and password that work, and saves
- **THEN** Files offers the share in Valve Oil UI and on the VO screen

#### Scenario: A wrong password
- **WHEN** the server refuses the password
- **THEN** Settings says so, and the share set up before is kept

### Requirement: Print files are copied from the share before printing
The share's folders and print files SHALL be listed with their names, sizes, and dates. Picking a file SHALL copy it to the printer, show how far the copy is, and offer to cancel it, and SHALL then open the usual print dialog where it was picked. A print SHALL NOT read its file from the share, and nothing SHALL be written to the share.

#### Scenario: Printing a file from the share
- **WHEN** an operator picks a file on the share
- **THEN** it is copied into the printer's `Share` folder, and the print dialog opens with its thumbnail, filaments, and print time

#### Scenario: The page is closed during a copy
- **WHEN** the operator closes the browser while a file is being copied
- **THEN** the copy finishes and no print starts

### Requirement: Copies from the share are whole and stay
A copied file SHALL appear among the printer's files only once it is whole, and SHALL stay until the operator deletes it. Picking a file that hasn't changed since it was copied SHALL use that copy, and picking one that has SHALL replace it. A copy that would leave under 1 GB of storage free SHALL be refused.

#### Scenario: Printing the same file again
- **WHEN** an operator picks a file that was copied before and is the same on the share
- **THEN** the print dialog opens without copying it again

#### Scenario: Power is lost during a copy
- **WHEN** the printer loses power partway through a copy
- **THEN** no part of the file is among the printer's files, and the storage it took is free again after the printer starts

### Requirement: The share is left alone while the printer is busy
While a print runs or is paused, or Klipper is running a calibration or another command, the printer SHALL have no connection to the share and Files SHALL NOT offer it. A copy or listing under way when that begins SHALL end within 3 seconds without delaying the print. A printer whose state Moonraker doesn't give SHALL count as busy, and one whose Klipper has stopped SHALL NOT.

#### Scenario: A scheduled print starts during a copy
- **WHEN** a scheduled print's time comes while a file is being copied
- **THEN** the print starts on time, the copy ends, what it copied is removed, and Valve Oil UI says the copy stopped because a print started

#### Scenario: Between prints
- **WHEN** a print ends or is cancelled
- **THEN** Files offers the share again without a reload

### Requirement: Nothing on a share can hang the printer
Every use of the share SHALL end by itself, whatever the server or the network does. Connecting and signing in SHALL take at most 10 seconds, listing a folder at most 20 seconds in all, and a copy SHALL end once it gets less than 64 KB in 15 seconds. At a limit, the use SHALL be ended by force within 1 second without waiting for the server, also when the service that watches it hangs, and the operator SHALL be told that the server stopped answering.

#### Scenario: The server freezes during a copy
- **WHEN** the server stops answering partway through a copy and keeps the connection open
- **THEN** the copy ends within 16 seconds, what it copied is removed, and no process or connection of it is left while the server is still frozen

#### Scenario: A server that sends almost nothing
- **WHEN** a server keeps a copy going with a few bytes every second
- **THEN** the copy ends as one that stopped answering

#### Scenario: Restarting with a frozen server
- **WHEN** the operator restarts or shuts down the printer while a copy waits for a server that stopped answering
- **THEN** the restart or shutdown doesn't wait for the server, and the printer's own files, Moonraker, and Klipper worked normally meanwhile

#### Scenario: Wi-Fi is lost
- **WHEN** the printer's Wi-Fi drops during a listing or a copy
- **THEN** it ends within the same limits, and the share works again once Wi-Fi is back, without a restart

### Requirement: Share connections never pile up
The printer SHALL use the share for one thing at a time, over at most 3 connections, which SHALL close when that use ends, however it ends. No new use SHALL start before the last one's process and connections are gone. At most 4 requests SHALL wait their turn, for at most 20 seconds, and more SHALL be refused. A stop, crash, or restart of the share's service, an update, and an uninstall SHALL end its use and close its connections.

#### Scenario: Hundreds of folders on a server that doesn't answer
- **WHEN** 500 listings are asked for in a row while the server accepts connections and never answers
- **THEN** there is never more than one use of the share, and once the last request is answered no process, connection, open file, or partial copy of them is left

#### Scenario: The service is killed
- **WHEN** the service is killed during a copy
- **THEN** the copy's process and connections are gone within 1 second, and the next use works

### Requirement: The share is contacted only when an operator uses it
The printer SHALL contact the share only because an operator opened it, picked a file, or saved its settings. It SHALL NOT check the share in the background or try again by itself.

#### Scenario: The server is off for a day
- **WHEN** the share's server is off and nobody opens the share
- **THEN** the printer doesn't try to reach it

#### Scenario: Nobody uses the share
- **WHEN** nobody has used the share for a minute
- **THEN** none of its processes run on the printer, and the server has no connection from it

### Requirement: The share's password stays on the printer
The share's password SHALL be readable only by the printer's own user and SHALL NOT be shown in Valve Oil UI, the logs, the support bundle, or the list of running programs. Changing the server or the kind of share SHALL ask for the password again. Names from the server SHALL NOT let a copy be written outside the printer's `Share` folder. Uninstall SHALL keep the share's settings for a later install, and the copied files, and remove everything else of it.

#### Scenario: Pointing the share at another server
- **WHEN** someone changes the server's address without entering the password
- **THEN** the share isn't opened or saved, and the saved password isn't sent
