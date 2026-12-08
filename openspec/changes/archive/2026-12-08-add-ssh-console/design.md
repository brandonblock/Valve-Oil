# Design

## Context

See proposal.md for why. The pieces this builds on:

- `vo-remote-screen` (`rust/vo-services/src/remote_screen/`) already serves a WebSocket on loopback behind the nginx block in `installer/runtime/remote_screen.py`, where Moonraker's `/access/user` authorizes each client by trusted address or one-shot token, and the service refuses other origins. Valve Oil UI gets the one-shot token with `access.oneshot_token` (`ui/src/components/system/PrinterScreen.tsx`).
- `vo-status` checks the `qidi` password for Settings → Password with `sudo -k -S -v`, reading it from standard input (`rust/vo-services/src/status/wifi.rs`). QIDI's sudoers asks `qidi` for its password on all three printers (`openspec/observations/qidi-platform.md`).
- The services' units are guarded file patches registered in `installer/runtime/system_optimizations.py`, with the program from `installer/runtime/vo_services.py`. `vo_services.UNITS` restart when the program changes.
- Klipper runs on CPUs 1–2 and Moonraker on 0 and 3 (`installer/runtime/service_priority.py`).
- The printers run Debian bullseye: bash 5.1, with bracketed paste on by default. `vo-services` already depends on `libc`.
- The idle resource budget (15 MB proportional memory for all services, `installer-lifecycle`) is measured with no browser connected.

## Goals / Non-Goals

**Goals:**

- A shell that behaves like an SSH session as `qidi`, reachable only by a browser Moonraker authorizes and that knows the password.
- No memory or CPU used while nobody has the console open.
- Autocomplete that reads the real command line, without a second input box that would break full-screen programs.

**Non-Goals:**

- A real SSH connection to `sshd`, logins as other users, or keys.
- A console in Fluidd. The fork is unchanged.
- Several shells per page, a command library sidebar, or sharing one shell between two people at once.
- Limiting what the shell can do. `qidi` already reaches root through `sudo` and `systemd-run` over SSH.

## Decisions

### A pseudo-terminal as `qidi`, not an SSH client

The service runs as `qidi` and starts each shell itself on a new pseudo-terminal (`openpty`, then the shell in a new session with the terminal as its controlling terminal), with `HOME`, `USER`, `LOGNAME`, `SHELL`, `PATH`, `LANG`, and `TERM=xterm-256color`. The shell is the login shell `getpwuid` names, else `/bin/bash`.

Bridging to `sshd` on 127.0.0.1 would give real SSH logins, but needs an SSH client library (libssh2 and OpenSSL, or an async one where the program has no async runtime) and makes the program larger, which is memory for every service. Running the system `ssh` binary would need the password fed through `SSH_ASKPASS`. The shell sudo and the operator see is the same either way, so the PTY is the smaller program. The name "SSH console" is what operators call it.

### Sign-in uses the check Settings → Password already uses

The service checks the password with `sudo -k -S -v` as `qidi`, writing it to sudo's input, so it is on no command line, in no environment, and in no log, as `vo-status` does. sudo's ticket is tied to the terminal it ran on. The service's check has no terminal, so a shell's first `sudo` still asks.

A wrong password counts toward a service-wide count. The third in a row starts a 30 s wait in which every sign-in is refused with the time left. The service stays running until the wait ends, so exiting can't reset it.

### One WebSocket per page, the session key in the browser

`GET /ws` on `127.0.0.1:7134` is the only route. nginx proxies `/vo-ssh-console/` to it with the same `auth_request` to Moonraker as `/vo-status/`, inside the package's existing nginx block (`remote_screen.NGINX_BLOCK`), so there is no second site patch. The service refuses an `Origin` that isn't the `Host`, as `vo-remote-screen` does.

Control messages are JSON text frames with a `type`; terminal data is binary frames both ways. Each message is at most 64 KiB.

| Direction | `type` | Fields and meaning |
|---|---|---|
| server → page | `ready` | `wait`: seconds left of the sign-in wait, 0 when none. Sent once on connecting. |
| server → page | `attached` | `session`, `history[]`. The page now shows that shell; its recent output follows as binary frames. |
| server → page | `unknown_session` | The key names no running shell, so it ended. |
| server → page | `wrong_password` | `wait`: as in `ready`. |
| server → page | `full` | Four shells already run. |
| server → page | `locked` | The session is locked; it takes no input and sends no output until `sign_in` with its key. |
| server → page | `elsewhere` | Another page attached to this session. The server closes this connection. |
| server → page | `ended` | `reason`: `exit` (with `status`), `end`, or `detached`. The shell ended. |
| page → server | `sign_in` | `password`, `cols`, `rows`, and `session` to unlock a locked session; without it a new shell starts. |
| page → server | `attach` | `session`, `cols`, `rows`. Moves the session to this connection. A locked session answers `locked`. |
| page → server | `resize` | `cols`, `rows`. |
| page → server | `end` | Ends the shell (Disconnect). |

Sign-in returns a session key (32 random bytes from `getrandom`, hex). The page keeps it in `localStorage` for the printer's origin, so a reload or another tab of the same browser can attach, and nothing else can. The password travels once, inside the WebSocket, never in a URL nginx might log. An update that restarts the service ends its shells, so the page's `attach` gets `unknown_session` and the console says the session ended.

A session holds the shell, the last 256 KiB of its output (replayed on attach, then a resize makes full-screen programs redraw), the time of the last input, and at most one connection. The server pings every 15 s.

Timers, all on one thread:

- **Detached 10 minutes:** no connection for 10 minutes ends the shell (SIGHUP to its process group, then SIGKILL after 5 s).
- **Idle 30 minutes:** no input for 30 minutes marks the session locked and sends `locked`. A locked session sends no output and accepts no input, and the shell keeps running. `sign_in` with the right password unlocks it. A locked page still counts as connected, so the shell lives while the page stays open.
- **Exit:** with no connection, no session, and no sign-in wait, the service exits 0 after 60 s.

At most four sessions. A fifth sign-in gets `full`.

### Socket activation

`vo-ssh-console.socket` listens on `127.0.0.1:7134` and starts `vo-ssh-console.service` on the first connection. `vo_common::listen::tcp` takes the listener systemd passes (`LISTEN_FDS`, fd 3). With no process at idle, the idle budget is unchanged.

The service unit runs `User=qidi` with `KillMode=control-group`, so stopping it ends every shell. It is `PartOf=` the socket, so install enables and restarts only the socket. A restart of the socket restarts a running console and leaves a stopped one stopped, and stopping the socket at uninstall stops the console. It has `Nice=10` and `CPUAffinity=0 3`, which the shells inherit. It can't take the sandbox options the other units use (`NoNewPrivileges`, `ProtectSystem`, `ProtectHome`, `PrivateTmp`), because sudo needs its setuid bit and the shell needs the system as SSH sees it. Its runtime folder, `/run/vo-ssh-console`, holds the shell integration script.

Putting shells in `vo-status` would add nothing to install, but a status restart would end every shell, and the status unit is sandboxed and pinned to CPU 0.

### Shell integration for autocomplete

For bash, the service starts `bash --init-file /run/vo-ssh-console/integration.bash`. That script does what a login shell does and sources `/etc/profile`, then the first of `~/.bash_profile`, `~/.bash_login`, and `~/.profile`. Then it adds the FinalTerm marks (OSC 133) that VS Code and other terminals use. `A` comes before the prompt, `B` after it, `C` when a command starts (from `PS0`), and `D;<status>` when it ends. They are added to `PROMPT_COMMAND`, `PS1`, and `PS0` without replacing what the operator's files set. Another shell starts as a login shell without the marks, and the console offers no suggestions there.

In Valve Oil UI, xterm.js's OSC handler tracks the marks. Between `B` and the next `C` the shell waits at its prompt, and the command line is the buffer text from the `B` position to the cursor, across wrapped rows. Suggestions show only there, and only with the cursor at the end of the line. A line that no longer starts at the `B` position, as in reverse search, hides them. The ghost text is an xterm decoration; accepting it sends the remaining characters to the shell as typed input.

Suggestions come from:

1. Valve Oil's list (`ui/src/components/ssh-console/commands.ts`): command text, a translated description, a group, and `stopsPrint`. It covers logs, services (`klipper`, `moonraker`, `nginx`, `qidi-client`, and Valve Oil's `vo-*` units), disk, memory, processes, network, USB, and the config folder.
2. History: the `history` list in `hello`, which is the last 1000 distinct lines of `~/.bash_history`, plus the commands this page ran, read from the buffer at each `C` mark.

Prefix matches rank first, Valve Oil's list before history, then by length. Tab and → accept and ↑/↓ choose while the popup is open; with it closed they go to the shell, so bash's own completion and history keep working.

### Quick commands and confirmations

Quick commands type the command and Enter, and only between `B` and `C`; otherwise they are disabled. Operator commands are `{name, command}` entries in Moonraker's database, namespace `valve_oil_ui`, key `sshConsole.quickCommands`. A quick command or suggestion with `stopsPrint` asks first while `print_stats.state` is `printing` or `paused`.

The paste check splits pasted text into lines. With more than one line it asks first and flags lines matching the `stopsPrint` commands. Paste without running sends the text inside bracketed paste (`ESC[200~ … ESC[201~`), which bash 5.1 puts on the command line without running. Paste and run sends it the same way, then Enter. When the program hasn't turned on bracketed paste, Paste without running is disabled, since the lines would run anyway.

### One terminal for the tab and the pop-out

xterm.js's `Terminal` can open only once, so the console lives in a store at the App level (`ui/src/components/ssh-console/session.ts`) that owns the socket, the `Terminal`, and its element. The System tab and the pop-out window each render a slot, and the store moves the element into the one shown. With both open, the window has it and the tab says so, with a button to bring it back. Leaving System doesn't close the socket while the window is open. The window's position, size, and dock are kept in `localStorage`, as is the text size.

xterm.js (`@xterm/xterm` with the fit, search, and web-links addons) loads only when the console first opens, in its own chunk, as CodeMirror does. Its theme comes from the app's CSS variables: `--accent` for the cursor and selection, and the series colors for the ANSI palette, light and dark.

Phone keys show when the primary pointer is coarse (`(pointer: coarse)`). Ctrl and Alt latch for the next key.

## Risks / Trade-offs

- [A browser left signed in on a shared computer keeps the shell for as long as the page stays open, locked after 30 minutes] → The lock needs the password. Disconnect ends the shell, and closing the page ends it after 10 minutes.
- [A heavy command can starve Klipper of memory, as over SSH] → The CPU placement covers CPU, but memory is not capped, to keep parity with SSH, since a cap would also apply to `sudo` commands such as package installs. Documented in the operator docs.
- [The service is unsandboxed] → It listens only on loopback, behind Moonraker's authorization and an origin check, and starts nothing before the password check passes. It refuses messages over 64 KiB and connections over 4 sessions + 4 waiting.
- [Operators' shell files can break the marks, for example by setting `PROMPT_COMMAND` later or using another shell] → The console then offers no suggestions and works otherwise. Marks are added after the operator's files run.
- [Replaying the last 256 KiB can start mid-escape-sequence] → The replay starts after the first newline in the kept bytes and is followed by a resize, so full-screen programs redraw.
- [An update restarts the program and ends every shell] → The console says the session ended. Updates already restart Klipper and Moonraker.
- [The 30 s wait applies to everyone, so a guesser can keep the operator out] → Only clients Moonraker trusts can reach it at all.

## Migration Plan

Install and update add the socket and service units and the nginx location in the same guarded transaction as the other services. The units are recognized by their marker lines, as the other services' are. Rollback restores the earlier release's nginx block and removes the units. Uninstall stops and disables the socket and service, removes the unchanged units, and restores the site. A page from an earlier release has no console, so nothing it uses changes.
