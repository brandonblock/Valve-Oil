# valve-oil-ssh-console Specification

## Purpose

Give operators a shell on the printer inside Valve Oil UI, signed in with the `qidi` password, so they can read logs, check the system, and run commands without a separate SSH client.

## Requirements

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
