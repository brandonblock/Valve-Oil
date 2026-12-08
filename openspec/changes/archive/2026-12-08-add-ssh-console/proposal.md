## Why

Operators open a separate SSH client to read a log, restart a service, or check the disk, and many don't have one set up or don't know the printer's address. Valve Oil UI already shows the touchscreen under System; a shell beside it, signed in with the printer's password, gives them the same access from the page they already have open.

## What Changes

- A new **SSH console** tab under System, after Printer screen, with a terminal that runs a shell on the printer as `qidi`: copy and paste, text size, full screen, clear, and Disconnect.
- A pop-out console opened from a top-bar button or Ctrl+` that floats over any screen, docks to the bottom or right, and keeps the same shell while the operator moves between screens. On a phone it opens as a full-screen sheet.
- Sign-in asks only for the `qidi` password. Three wrong passwords make sign-in wait before the next try. The console locks after 30 minutes without typing and asks for the password again.
- A shell keeps running for 10 minutes after its page closes, reloads, or loses the connection, and the same browser reattaches to it with its output. Disconnect ends it at once.
- Autocomplete while typing at the shell's prompt: grey ghost text and a popup of commands from Valve Oil's list and the operator's shell history, each from the list with a short description. Commands that restart Klipper are tagged as stopping a print.
- A row of quick commands under the terminal, with operator-added commands saved on the printer for every browser.
- Pasting more than one line asks first, showing the lines, with Paste and run and Paste without running, and warns when a line restarts Klipper.
- Running a command that restarts Klipper from the quick commands or the autocomplete list asks first while a print runs.
- On a phone, a row of keys a phone keyboard lacks: Esc, Tab, Ctrl, Alt, and the arrows.
- A new Valve Oil service, `vo-ssh-console`, run from the services' program and started only when a browser connects, behind an nginx route that Moonraker authorizes as it does the Printer screen's.
- The console is always on; there is no setting to turn it off.

## Capabilities

### New Capabilities

- `valve-oil-ssh-console`: the shell in Valve Oil UI, its sign-in, sessions, autocomplete, quick commands, paste, and pop-out, and the service and route behind it.

### Modified Capabilities

- `installer-lifecycle`: "Valve Oil's services run from one native program" names `vo-ssh-console` among the services the program runs, started on demand.

## Impact

- `rust/vo-services/`: a new `ssh-console` subcommand (pseudo-terminal sessions, sign-in, the WebSocket). `vo_common` takes a listening socket from systemd. The committed program is rebuilt.
- `installer/runtime/`: the unit, its socket unit, and the nginx route, under the same guarded host patches, ledger, rollback, and uninstall as the other services; `vo_services.UNITS`.
- `installer/tests/interface/`: the service's interface tests; lifecycle tests for the unit, socket, and route.
- `ui/`: the System tab, the pop-out and top-bar button, sign-in, autocomplete, quick commands, paste check, phone keys, translations (en, es, ru), and the fake Moonraker's stand-in. New dependency `@xterm/xterm` and its fit, search, and web-links addons (MIT), named in `THIRD_PARTY_NOTICES.md`.
- `docs/valve-oil-ui.md` and `CHANGELOG.md`.
