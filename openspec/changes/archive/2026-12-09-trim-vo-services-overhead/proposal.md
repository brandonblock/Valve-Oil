# Proposal

## Why

A performance review of Valve Oil's services found that what they cost is mostly outside their own processes: the commands they start (`busctl`, `systemctl`, a Python), the Moonraker and Klipper requests they make, and a Python list at every boot. Most of it is paid while Settings, Updates, or About is open on the VO screen or in Valve Oil UI, and one part all the time.

- A status answer (`GET api/status`) asks Klipper two queries in a row, and Klipper answers a query only at its next subscription pass, once a second, so each answer waited about 1.5 s.
- The status service runs the Klipper launcher's `--check` in Klipper's Python every 60 s while the status is polled, though what it checks rarely changes.
- It starts two to four `busctl` per 10 s poll: one per touchscreen unit, one for the update check's service, and two for the timer's next time, whose realtime value is always unset.
- `vo-qidi-block` forks `systemctl is-active frpc.service` every 30 s, always: 2880 processes a day.
- `vo-addons` runs `addons.sh list --json`, seconds of Python, at every boot, and the add-ons' service state it shows is as old as that list.
- The add-ons page starts the Tailscale or ZeroTier program at every poll, also each 2 s while a change runs.
- Each status answer reads the whole last job's log for its last 200 lines.
- Smaller things: `/proc/locks` read up to six times per answer, the boot ID and the test environment read again on each use, every Moonraker notification parsed in full by the agent though it takes seven kinds, a 64 kB buffer allocated every 3 s and per Klipper socket question, two stats per file in the agent's file list and every line of a G-code's 576 kB built into a list, two copies of each screen frame per viewer, and print-state rows queued without limit behind a stalled Moonraker.

## What Changes

- Valve Oil's Klipper answers a plain `objects/query` at once from the objects' status, and keeps subscriptions on their pass. Box temperatures in the answer are held as the subscription last reported them.
- The status asks Klipper's print state and the heaters' targets in one query, from the heaters Klipper listed last time; a heater list that changed, or a target missing, asks again as before.
- When the launcher check's minute runs out, the status service compares a fingerprint of the stat of every file the check reads and starts the Python only when it changed. A Klipper switch compares it at once.
- One `systemctl is-active` reads the update check's service and both touchscreen apps' states, and one `busctl` reads both of the timer's times.
- `vo-qidi-block` asks systemd about frpc when systemd's invocation record for it changes (each start and restart makes a new one), while its control group has a process, and every 5 minutes, or every 30 s as before where systemd keeps no such records.
- `vo-addons` keeps the list in `~/.cache/valve-oil/addons/list.json` with what it was read from and the program's identity, uses it at start when both still hold, and reads each installed add-on's service state with one `systemctl is-active` per list request.
- Tailscale's and ZeroTier's state is kept for one poll, 10 s, and dropped after their actions and finished add-on changes.
- A job log's tail is read from its end.
- The small items are fixed as listed, and the agent keeps one pending value per print-state key.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `installer-lifecycle`: Valve Oil's Klipper answers plain status queries at once; the add-ons page keeps its list across starts, reads service states when listed, and keeps Tailscale's and ZeroTier's state for one poll.

## Impact

- `klipper/klippy/webhooks.py` (the query path only) and a host test.
- `rust/vo-services/src/status/`, `addons/`, `qidi_block.rs`, `qidi_agent/`, `remote_screen/`; `rust/crates/vo-common/`, `vo-moonraker/`; the interface tests and their fakes; the committed `installer/system/vo_services/vo-services`.
- No unit, installer, or UI change. Operators see faster Settings, Updates, and About screens and an add-ons page that answers at once after a boot.
