# Design

## Context

The performance review's vo-services lane (findings 1 to 9 and N1 to N4, with the verifier's variants) and the Klipper lane's klippy-background-4 found the costs the proposal lists. Each change here keeps what the services answer. Where the reviewer's change would have answered differently, the verifier's variant is used.

## Decisions

### Klipper answers a plain query at once

`QueryStatusHelper._handle_query` queued every query for `_do_query`, which runs once a second while any subscription exists, and Moonraker always holds one. A query that isn't a subscription now builds its answer from each object's `get_status` when it arrives, in the shape `_do_query` gave it (the fields asked for, missing fields as null, an unknown object as `{}`), and returns. It doesn't touch `last_query`, so the next pass still sends subscribers every change since the last pass, including one a query already showed. `box_extras`' temperatures go through `_hold_box_temps` against `last_query`, so a query shows the temperature the stream last reported while it stays within 0.1 °C. Subscriptions are unchanged. Calling `get_status` outside the pass is what every macro does when it reads `printer.<object>`, so QIDI's modules already allow it. A `get_status` that raises now fails that one request, where in the pass it would have reached the reactor. QIDI's Klipper isn't changed, so on QIDI's Klipper the status answer still waits for one pass.

### One Klipper query per status answer

`live_printer` asked for `print_stats`, `virtual_sdcard`, `webhooks`, and `heaters`, then for each heater in `heaters.available_heaters`. It now remembers the heaters Klipper listed and asks for them in the first query. When the list in the answer is the remembered one and each heater has a finite `target`, the targets come from that answer. Otherwise it remembers the new list and asks for the heaters on their own as before, so a heater added, removed, or answered without a target reads exactly as it did. The Klipper-socket fallback sends the same names with null field lists. The first poll after a start, and the first after the heaters change, still make two queries.

### The launcher's check runs when what it reads changes

`klipper::check` kept the `--check` answer for 60 s, or until the stat of the launcher, the choice file, the launch status file, or the tree's folder changed, and then ran Klipper's Python again. Most of what the check reads is outside those four: the tree's marker and every file it lists, QIDI's compiled modules, the chelper folder, the firmware manifest, the pending-update, hold, and ready files, and the drop-in. A longer expiry would have shown a file edited in place as available for longer, so the expiry stays at 60 s. When it runs out, the service hashes the lstat (times, size, inode, mode) of every one of those files, the marker's list kept until the marker changes, the names and stats of the chelper folder's files, and the `.so` files `os.walk` finds under QIDI's klippy (not in `__pycache__` or a linked folder). It runs the Python only when that hash differs from the one taken for its last answer, or that answer was a failure. Anything the launcher's `_same` notices, a changed size or modification time, changes the hash, so the answer within any 60 s is the one today's code would give. A switch takes the hash at once instead of waiting out the minute. `vo_klipper_launch.py` names the same files, and `klipper.rs` says to keep the two in step.

### Unit states and the timer from one command each

The update check's service and the two touchscreen apps were three `busctl get-property ... ActiveState` calls with two 3 s caches, both shorter than the 10 s poll. One `systemctl is-active` now reads all three (the check's service only while its timer file exists, the VO screen only while its unit file does, as before), one line per unit in order, kept 3 s. `systemctl show --property=ActiveState` would read the same states, but systemd sends it every property of each unit, which on a Plus 5 cost `dbus-daemon` and PID 1 37 ms a call against 10 ms for one `busctl`, so it saved less than it cost there. A unit waiting to restart still reads `activating` and counts as running, and a stopping one still doesn't. The timer's next time asked `NextElapseUSecRealtime`, which is always 0 for this monotonic-only timer, and then `NextElapseUSecMonotonic`. One `busctl get-property` asks both and prints a line each. The cgroup test the reviewer proposed would have changed both edge cases, so it isn't used.

### frpc asked about when systemd records a start

`vo-qidi-block` stops QIDI's frpc while it runs or waits to restart, and asked `systemctl is-active frpc.service` every 30 s for that. The cgroup test alone isn't enough. frpc can exit soon after it starts when it can't log in, which the block makes sure of, and then waits 30 s to restart with no process, so a 5 s look at its control group could miss its starts, and it would keep restarting where today it is stopped during its wait. systemd links each unit's current invocation in `/run/systemd/units/invocation:<unit>`, and every start, an automatic restart included, makes a new invocation. The loop now reads that link every 5 s, with its other two stats, and asks `is-active` when it changed (also when it appears or goes), when the control group has a process 30 s after the last ask, and every 5 minutes regardless. Where `/run/systemd/units` isn't a folder it asks every 30 s as before. The state it acts on, and what it does, are the same. A frpc that starts is stopped within 5 s instead of up to 30.

### The add-on list kept across starts, the service state read when listed

`addons.sh list --json` takes seconds of Python, and `vo-addons` ran it at every start. After a successful list the service writes it to `~/.cache/valve-oil/addons/list.json` with the signature it already compares (the manifest's, the add-on folder's, each add-on record's, the unit folder's, and the home folder's modification times) and the running program's identity (device, inode, size, and time of `/proc/self/exe`, which still names the file running after an update replaced it). At start it uses that list when both match, and otherwise loads in the background as before. Each list request then runs one `systemctl is-active` for every listed add-on that has a service and puts each state in its entry's `service.active`, as `addons.py` reads it, "unknown" when systemctl can't run. Before, the state was as old as the list, which a running service never reloads unless its files change.

### Tailscale's and ZeroTier's state for one poll

The add-ons page polls every 10 s, every 2 s while a change runs, and each poll ran Tailscale's or ZeroTier's program. Their state is now kept 10 s. Each of their actions, and every finished add-on change, drops it, and an action's own answer is read fresh as before.

### A log's tail from its end

`jobs::tail` read the whole log to give its last 200 lines. It now reads the last 64 kB, starting after the first `\n` in it, and reads four times further back until it has the lines or reaches the start. An ASCII byte is never part of a longer UTF-8 character, so the text after a `\n` decodes, with invalid bytes replaced, and breaks into lines exactly as in the whole file. A unit test compares the two on generated logs with every kind of line end, multi-byte characters, and invalid bytes, cut at every window size from 1 byte.

### The small ones

- `/proc/locks` is read once per status answer and passed to the blocks that read it up to six times. The boot ID and the test environment are read once per process.
- The agent's connection reads a notification's `method` without building the rest and drops those its handler doesn't take. The agent takes seven. Moonraker sends it process statistics every second and history, file, and service notifications.
- The mkswifi responder's 64 kB buffer, allocated every 3 s, is a 1023-byte one kept across its loop, which is all of a request it ever looked at. `request_once` reads into a 16 kB stack buffer.
- The agent's file list takes a folder entry's type from the directory entry, with a stat only for a link, and stops reading a G-code's comments once it has all three it wants, without building a list of the block's lines.
- The remote screen frames each JPEG as its WebSocket message once and writes that to every viewer.
- The agent keeps one pending value per print-state key, in the order first asked, in place of an unbounded queue. When Moonraker keeps up nothing changes. After a stall each key is written once with its newest value, so the table ends the same. Writing each status update's rows in one call (the review's step 2) changes what Moonraker logs and needs a power-cut test on each printer, and isn't part of this change.

## Not done

- vo-services-6, starting `vo-remote-screen` and `vo-addons` from sockets, would save 0.8 to 1.6 MB of memory but changes how the units behave: both are enabled at boot today, so an update would have to disable the services, stop the running ones before their sockets can take the ports, and a rollback enable them again. The installer's guarded units don't do that today, and it needs printer tests of install, update, and rollback. Left for a change of its own.
- The agent's three subscriptions read once per start, the repeated "Moonraker not reachable" log and the restarts when the manifest names no printer, tiny_http's idle threads, and reading `job.json`, the state file, and the firmware manifest once per answer: either the change shows differently (logs, restart policy, when `box_count` is seen) or it saves microseconds for a larger edit.
- nginx caching the authorization of requests, which would keep a revoked login working for the cache's life.

## Measurements

On a Plus 5 (QIDI's Klipper, idle, nothing moving or heating), dev's program and this change's each ran `vo-services status` beside the installed service, on ports of their own, from a test root in `/dev/shm` whose state folder was a copy and whose other paths linked to the printer's own. Each was polled with `GET api/status` once a second for 60 s at time scale 0.1, which is 10 minutes of the 10 s poll a Settings screen makes, with its caches and the launcher check's minute scaled the same way. CPU is the process with the commands it started and reaped, and the `usage_usec` of `dbus.service`, `init.scope`, and `moonraker.service` over the same window. Two rounds each, alternating:

| Plus 5, 10 minutes of polling | dev | this change |
|---|---|---|
| vo-status and its commands | 14.40, 14.33 s | 3.77, 3.77 s |
| dbus-daemon and PID 1 | 1.38, 1.40 s | 1.10, 1.16 s |
| Moonraker | 8.39, 8.45 s | 6.17, 6.13 s |
| All three, as a share of one core over 10 minutes | 4.0% | 1.8% |
| Answer, mean (median, worst) | 1.94 s (1.85, 3.46), 1.89 s (1.80, 3.48) | 0.77 s (0.75, 1.13), 0.74 s (0.74, 1.11) |
| Private memory at the end | 3.43 MB | 3.66 MB |

Both programs ran from memory, as `/dev/shm` doesn't allow running a file, so the private memory includes the program's own pages for both. A first round read the three units with `systemctl show`, which cut vo-status's own CPU to 5.1 s but raised dbus-daemon's and PID 1's to 2.5 s, so it was replaced with `systemctl is-active`.

Unit costs, measured as `qidi` at nice 19 (child CPU, then dbus-daemon and PID 1), on the Plus 5 and a Smart 5 (Valve Oil's Klipper):

| | Plus 5 | Smart 5 |
|---|---|---|
| Launcher `--check` | 0.58 to 0.60 s CPU | 0.64 to 0.65 s CPU |
| `busctl get-property` of one unit's `ActiveState` | 53 + 10 ms | 48 + 10 ms |
| `busctl get-property` of the timer's two times | 46 + 13 ms | 47 + 12 ms |
| `systemctl show --property=ActiveState --value` of three units | 44 + 38 ms | 45 + 37 ms |
| `systemctl is-active` of three units | 22 + 15 ms | not measured |
| `systemctl is-active frpc.service` | 22 + 13 ms | 22 + 14 ms |
| `find` with a stat of each of the trees' 954 to 1074 files, more than the fingerprint reads | 120 ms | 120 ms |
| `addons.sh list --json` | 7.96 s CPU | 8.30 s CPU |
| A plain `objects/query` through Moonraker, 12 at random phases | 0.64 s mean | 0.50 s mean |
| Two queries in a row, as the status asked | 1.48 s mean | 1.56 s mean |
| `GET api/status` of the installed service, 10 at random phases | 1.59 s mean | 1.90 s mean |

Both printers' job logs are under 200 bytes, so the log tail changes nothing there. On a Mac the windowed tail read a 200 kB log in 0.10 ms against 0.26 ms whole, and a 5 MB log in 0.09 ms against 5.4 ms. Reading a 922-byte `notify_proc_stat_update` took 1.4 µs for its method against 7.6 µs whole.
