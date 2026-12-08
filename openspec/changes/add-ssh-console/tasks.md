# Tasks

## 1. Approval

- [x] 1.1 Mock up the System tab, the pop-out, sign-in, the paste check, the phone keys, and the light theme; verify with screenshots the user approves (approved 2026-12-08, with the sign-in reduced to the password field and Connect).

## 2. The service

- [x] 2.1 `vo_common::listen::tcp` takes the listener systemd passes (`LISTEN_PID`, `LISTEN_FDS`, fd 3) and falls back to binding; verify with unit tests of the environment check and of serving a passed socket.
- [x] 2.2 `vo-services ssh-console`: sign-in through `sudo -k -S -v`, the three-wrong-password wait, and the four-session limit; verify with interface tests in `installer/tests/interface/test_ssh_console.py` against the fake `sudo` (right, wrong, wait, `full`, origin refused, password absent from the service's output).
- [x] 2.3 Sessions: the shell on a pseudo-terminal as the service's user with its login environment, resize, the 256 KiB replay, `attach` and `elsewhere`, `end`, and the shell exiting; verify with interface tests that run `bash`, read a command's output, reattach with the key and see it again, and see `ended` when the shell exits.
- [x] 2.4 Timers: detached 10 minutes ends the shell, idle 30 minutes locks it and the password unlocks it, and the service exits 60 s after the last session and wait; verify with interface tests under `Printer(time_scale=...)`.
- [x] 2.5 The bash integration script, written to the runtime folder, with the OSC 133 marks after the operator's files, and `attached`'s `history` from `~/.bash_history`; verify with interface tests that read `A`, `B`, `C`, and `D;0` around `true` with the `PS1` a test `~/.profile` sets kept, and the history's distinct lines.
- [x] 2.6 `cargo fmt`, `cargo clippy --all-targets -- -D warnings`, and `cargo test` clean, the program rebuilt with `scripts/build_vo_services.py --install`, and `rust/README.md` naming the service; verify with `python3 scripts/check_vo_services.py`.

## 3. Install, update, and uninstall

- [x] 3.1 `installer/runtime/ssh_console.py`: the socket and service units with their markers, `User=qidi`, `KillMode=control-group`, `Nice=10`, and `CPUAffinity=0 3`, `PartOf=` the socket, registered as guarded patches in `system_optimizations.py`, with the socket enabled and in `vo_services.UNITS`; verify with lifecycle tests for install, a new program, an operator-written unit preserved, a failed start taken back, and uninstall.
- [x] 3.2 The `/vo-ssh-console/` location in `remote_screen.NGINX_BLOCK`, authorized as `/vo-status/` with WebSocket upgrade; verify with the nginx block tests and the earlier-block fixtures still replaced whole.
- [x] 3.3 Confirm `installer/supported_upgrade_sources.yaml` needs no entry: it admits `printer.cfg` patch targets and Klipper source patches, not host units, which the guarded patches recognize by their markers; verify with `scripts/check_changed.py`.

## 4. Valve Oil UI

- [x] 4.1 Add `@xterm/xterm` and its fit, search, and web-links addons, loaded in their own chunk, and name them in `THIRD_PARTY_NOTICES.md`; verify `npm run build` and that xterm is only in its own chunk (the main chunk grew 1.4 kB, 0.55 kB gzipped, for the top-bar button and the launcher).
- [x] 4.2 The session store (socket, key in `localStorage`, `Terminal` and its element, messages, reconnect), and the fake Moonraker's stand-in `dev/fake/ssh-console.mjs` (sign-in with the fake's `qidi` password, a fake shell with OSC 133 marks and canned output, lock, `elsewhere`, `ended`, `full`); verify with store tests in `ui/src/components/ssh-console/` against message sequences.
- [x] 4.3 System → SSH console: the card, toolbar, status strip, sign-in (title, password, Connect only), locked, ended, elsewhere, and full states, the right-click menu, copy and paste keys, and the theme from the app's variables in light and dark; verify with screenshots against the approved mockups on the fake.
- [x] 4.4 Autocomplete: reading the command line between the marks, the ghost text and popup, ranking, Tab, →, ↑, ↓, and Esc, and nothing while a program runs; verify with unit tests over buffer text and mark positions, and on the fake.
- [x] 4.5 Valve Oil's command list, the `stopsPrint` tags, quick commands with operator commands in `valve_oil_ui` `sshConsole.quickCommands`, and the confirmation while printing; verify with unit tests and, on the fake's `printing` scenario, that a Klipper restart asks first.
- [x] 4.6 The paste check: line splitting, flagged lines, bracketed paste for both choices, and Paste without running disabled without bracketed paste; verify with unit tests.
- [x] 4.7 The pop-out window and top-bar button, Ctrl+`, docking, minimize, the tab and window sharing one terminal, and the full-screen sheet on a phone; verify on the fake that `tail -f` keeps running from Home to Files.
- [x] 4.8 The phone key row with latching Ctrl and Alt; verify at 390×844 on the fake that Ctrl then `c` interrupts.
- [x] 4.9 en, es, and ru text; verify with `npm run build` (the i18n check), `npm test`, and the `ui/README.md` fake options table naming the stand-in.

## 5. Records

- [x] 5.1 `docs/valve-oil-ui.md` SSH console section (sign-in, sessions, lock, autocomplete, quick commands, pop-out, memory caution) and a `CHANGELOG.md` entry; verify with `python3 scripts/check_changed.py`.

## Workflow follow-up

- Open one PR to `dev` for the change after `python3 scripts/check_changed.py` passes.
- Archive the change once the PR merges.
