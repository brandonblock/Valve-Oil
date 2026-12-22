# Design

## Context

Measured on a Plus 5 on 2026-12-22, with kernel modules built for the test and the server frozen partway through a copy with its connection left open:

| Kernel mount | What happened |
|---|---|
| NFS v3 | The copy gave up by itself after 57 s. |
| NFS v4 | The copy ended only when killed. The connection stayed after a lazy unmount until the server came back in one run, and was released with the server still frozen in another. |
| SMB 3.1.1 | The copy ignored SIGKILL, and its module couldn't be unloaded, until the server came back. |

A process waiting inside a kernel filesystem can't always be killed, and its connection belongs to the kernel, so nothing Valve Oil runs could promise to clean it up. A process waiting on an ordinary socket can always be killed, and its sockets close with it.

## Goals / Non-Goals

**Goals:** every limit in the spec holds by construction, without the server's, the library's, or the service's cooperation.

**Non-Goals:** speed. The printer's Wi-Fi is the limit. The same Plus 5 copied 1.3 to 1.8 MB/s through an SSH tunnel at -78 dBm.

## Decisions

### Ordinary programs, not kernel mounts

All three protocols run in user space. This also works on every printer's kernel, the Q2's included, and after a QIDI kernel update, and a fault in a client ends one process instead of the printer. Kernel modules were built and loaded in the test, and were rejected for the behavior above. FUSE was rejected because it puts the same kind of wait back into whatever reads the mount.

### One process for each use

`vo-shares` (`vo-services shares`) never talks to the server. For each listing, copy, or settings check it starts `vo-services share-worker`, which opens the connection, does that one thing, signs off, and exits. No connection is kept between uses, so there is no pool to leak. Opening each folder costs a new sign-in, which is the price of that.

One slot holds the running worker. The next one starts only after the last has been reaped. Waiting requests are counted, and the fifth is answered 503. The same folder asked for twice at once is listed once.

### Two limits that don't depend on each other

1. The service kills the worker with SIGKILL at the limit and reaps it. The worker tells it over a pipe when it has signed in and how much it has copied, and only that moves it on to the next limit.
2. The worker arms `alarm()` for 1 s past the same limits, and a copy arms it again on each 64 KB. SIGALRM's default action ends the process even inside a library call, so it ends when the service hangs.

The worker also sets `PR_SET_PDEATHSIG` to SIGKILL, checking its parent after setting it, so it dies with the service. The unit has `KillMode=control-group` and `TimeoutStopSec=5`, so a stop, update, or shutdown never waits for a server. The libraries' own timeouts are set too, but only give better messages. Name lookups run in the worker, so they fall under the same limits.

### Sockets that vanish on close

Each socket gets `SO_LINGER` with a time of 0. However it closes, by exit or by SIGKILL, the kernel drops it at once and tells the server with a reset, so none stays behind in a closing state. After a normal use, the worker has signed off before that. `libsmb2` and `libnfs` are compiled with their `socket` call routed to a small function that sets this and close-on-exec and refuses a fourth open socket. FTP's sockets are made by Valve Oil's code and get the same.

A server whose network is cut can't be told anything. It drops the connection by its own keepalive, and since nothing is tried again by itself, it is left with that one use's connections.

### Runs only when used

`vo-shares.socket` listens on 127.0.0.1:7139 and starts the service on the first request, as `vo-ssh-console.socket` does (`installer/runtime/ssh_console.py`). The service exits after 60 s without a request or a worker. The Share tab shows from the saved settings, not from whether the server answers, so showing Files contacts nothing. Both UIs ask the service for the settings when Files opens and when they change, and each second only while a copy runs.

### The copy

The service opens an unnamed file (`O_TMPFILE`) on the storage `gcodes` is on and hands it to the worker, which can only write to it. The kernel frees an unnamed file when its last user ends or the power goes, so a partial copy can't be left behind. When the worker has exited cleanly and the size matches the server's, the service flushes the file, gives it the server's date, links it into `~/.cache/valve-oil/shares/`, and renames it to `gcodes/Share/<folder>/<name>`. Moonraker sees a file moved in and tells the UIs. The service then has Moonraker read the file's metadata (`server.files.metascan`) and waits up to 60 s for it before it calls the copy done, since the print dialog can't start a print without it. The service empties that cache folder when it starts, for a power cut between the link and the rename. An unchanged file is one with the server's size and date.

Names with a slash, a control character, or that are `.` or `..` are left out of listings. A path to copy is checked again when used, and folders are opened one by one without following links. A listing stops at 5000 entries and says so.

### Knowing that a print starts

While a worker runs, the service asks Moonraker for the print state every second, waiting at most a second for the answer, and judges it with `addons::busy_state`, as the add-ons do. Busy, or no answer twice in a row, kills the worker. It also asks once before each start. The worker runs at nice 19 on CPU 0, with idle disk priority, as `vo-notify`'s work does. The worker sets its own nice value and disk priority, and the unit sets the CPU. An address space limit of 128 MB keeps a bad answer from taking the printer's memory.

### Clients

- **SMB:** `libsmb2`, for SMB 2 and 3 with NTLM sign-in. The `smb2` crate is pure Rust but needs an async runtime, which `rust/README.md` rules out. Kernel code and Samba's own library were rejected for the reasons above and for size.
- **NFS:** `libnfs`, by the same author and with the same kind of interface. Setting up tries v3 for 5 s and then v4, and saves the one that worked. Many servers take NFS only from ports under 1024, so the unit has `CAP_NET_BIND_SERVICE` as its only capability. The server sees user ID 1001, the printer's `qidi`.
- **FTP:** a client of Valve Oil's own, in `vo-share`, for the few commands a listing and a download need. The `suppaftp` crate was rejected because it brings a regular expression and a date library, and servers without `MLSD` still need their listings parsed. The printer's `curl` was rejected, since its sockets can't be given the setting above.

Both C libraries read data from the network. They run in a process with no root rights and `NoNewPrivileges` that ends after one use. The unit can write only under `/home/qidi`. Naming `gcodes` and the cache folder one by one would make each a mount of its own, and a file can't be renamed from one mount to another.

### Settings

`~/printer_data/valve_oil/share.json`, mode 0600, beside `notifications.json` and outside the folders Moonraker serves. The password goes to the worker on standard input. The address takes `host` or `host:port`.

## Risks / Trade-offs

- [FTP and NFS send files, and FTP the password, unencrypted] → `docs/network-shares.md` recommends SMB and a read-only account made for the printers.
- [Printers and the server on separate networks] → A router that blocks the printers from opening connections makes the share look dead. The docs and the error say to check that. The test Plus 5's network does this.
- [The program grows by two C libraries] → The first task measures it before the rest is built.
- [A slow but working server hits a limit] → 64 KB in 15 s is under 5 KB/s, slower than a copy anyone would wait for.

## Migration Plan

Install and update add the units and the nginx route, and nothing contacts a network until a share is set up. Uninstall stops the socket and the service, which ends a copy, and removes them. An earlier version ignores `share.json`.
