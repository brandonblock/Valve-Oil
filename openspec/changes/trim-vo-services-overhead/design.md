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

The update check's service and the two touchscreen apps were three `busctl get-property ... ActiveState` calls with two 3 s caches, both shorter than the 10 s poll. One `systemctl show --property=ActiveState --value` now reads all three (the check's service only while its timer file exists, the VO screen only while its unit file does, as before), one line per unit in order, kept 3 s. A unit waiting to restart still reads `activating` and counts as running, and a stopping one still doesn't. The timer's next time asked `NextElapseUSecRealtime`, which is always 0 for this monotonic-only timer, and then `NextElapseUSecMonotonic`. One `busctl get-property` asks both and prints a line each. The cgroup test the reviewer proposed would have changed both edge cases, so it isn't used.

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

See tasks.md for the printer measurements, before and after.
