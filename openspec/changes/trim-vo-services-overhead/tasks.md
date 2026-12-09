# Tasks

## 1. Klipper's query path

- [x] 1.1 Answer a plain `objects/query` at once in `klipper/klippy/webhooks.py`, with Box temperatures held against the subscriptions' last status, and leave subscriptions on the pass; verify `installer/tests/host/test_klipper_status_query.py`, which fails on the earlier code.

## 2. vo-status

- [x] 2.1 Ask the heaters' targets with the print state from the heaters Klipper listed last, asking again as before when the list changed or a target is missing; verify in `test_status.py` (one query per poll after the first) and `test_status_klipper.py` (the socket fallback).
- [x] 2.2 Run the launcher's `--check` when its minute runs out only if the fingerprint of what it reads changed, and take the fingerprint at once for a switch; verify in `test_status_klipper.py` that no Python starts with nothing changed and one starts within 60 s of a change to a tree file or a QIDI module.
- [x] 2.3 Read the three units' states with one `systemctl is-active` and the timer's two times with one `busctl`; verify in `test_status.py` and `test_status_screen.py`.
- [x] 2.4 Read a job log's tail from its end; verify the equivalence unit test in `vo-common`.
- [x] 2.5 Read `/proc/locks` once per answer, and the boot ID and the test environment once per process.

## 3. vo-qidi-block

- [x] 3.1 Ask about frpc when systemd's invocation record changes, while its control group has a process, and every 5 minutes, or every 30 s without the records; verify the unit test and `test_qidi_block.py`.

## 4. vo-addons

- [x] 4.1 Keep the add-on list in `list.json` with its signature and the program's identity, and use it at start when both hold; verify in `test_addons.py`.
- [x] 4.2 Read each listed add-on's service state with one `systemctl is-active` per list request; verify in `test_addons.py`.
- [x] 4.3 Keep Tailscale's and ZeroTier's state for 10 s, dropped after their actions and finished changes; verify in `test_addons_remote.py`.

## 5. vo-qidi-agent and the remote screen

- [x] 5.1 Drop notifications the agent doesn't take after reading their method; verify the `vo-moonraker` unit tests.
- [x] 5.2 Keep the mkswifi buffer across its loop and `request_once`'s on the stack; stat a file-list entry only when it is a link; stop reading G-code comments once all three are found.
- [x] 5.3 Keep one pending value per print-state key; verify `PrintStateBacklog` in `test_qidi_agent.py`.
- [x] 5.4 Frame each screen JPEG once for every viewer; verify `test_remote_screen.py`.

## 6. Build and checks

- [x] 6.1 Rebuild the printers' program with `python3 scripts/build_vo_services.py --install`.
- [x] 6.2 Measure the installed release's status service against this build on a Smart 5 (design.md, Measurements).
- [x] 6.3 Run `python3 scripts/check_changed.py`.

## 7. On a printer with this build installed (for the owner)

- [x] 7.1 Smart 5 or Plus 5, idle, Valve Oil's Klipper: 30 `curl -s -o /dev/null -w '%{time_total}\n' 'http://127.0.0.1:7125/printer/objects/query?print_stats=state'` at random phases, three runs. Accept when the median is under 0.05 s and the worst under 0.2 s, and Fluidd's console still gets one status update a second. (Smart 5, 2026-12-09, dev 671f9748, Valve Oil's Klipper: three runs of 30 at random phases had medians of 0.016 s each and worsts of 0.041, 0.021 and 0.021 s. A WebSocket client subscribed to the heaters, toolhead and print state, as Fluidd is, got 29 status updates in 30 s, one in every second, while a fourth run of queries went on.)
- [x] 7.2 Same printer: 30 `GET http://127.0.0.1:7133/api/status` at random phases, three runs, the first answer discarded. Accept when the mean is at least 0.8 s below the installed release's (1.5 to 1.6 s before on Valve Oil's Klipper). (Smart 5, 2026-12-09, dev 671f9748: three runs of 29 after the discarded first had means of 0.065, 0.064 and 0.066 s, worst 0.121 s, against 1.90 s for the installed release in design.md, so 1.8 s lower.)
- [ ] 7.3 Leave Settings → About open on the VO screen for 10 minutes, and read `usage_usec` of `system.slice/vo-status.service` before and after (or run `scripts/measure_vo_services.sh --seconds 600`). Accept when the 10 minutes cost at least 70% less than with the installed release, and `touch -m` on a file in `~/vo-klipper/klippy/extras` (a test printer only) flips Klipper's availability in the status within 60 s. (Not passed as written. Plus 5, 2026-12-09, dev 671f9748, QIDI's Klipper: with Settings → About open on the VO screen for 607 s, kept awake by one tap on the About tab at 5 minutes, `vo-status` used 3.68 s of CPU and dbus-daemon with PID 1 0.95 s, against 14.40 s and 1.38 s for the build before in design.md's 10 minutes of the same polling on this Plus 5, so 74% less. On the Smart 5 a `touch -m` of `klippy/extras/adxl345.py` left Klipper available for 120 s, since the launcher's check hashes a file whose time changed and finds the same bytes. Changing one byte of a comment, size kept, made the status say "Valve Oil's Klipper files changed since they were installed." 60.4 s later by a 2 s poll, and putting the bytes and time back made it available again 60.6 s later.)
- [x] 7.4 `scripts/measure_vo_services.sh --host <printer> --seconds 1200` at idle, before and after: `vo-qidi-block`'s helpers drop by about 40 runs of `systemctl is-active`. Then `sudo systemctl start frpc.service` on a test printer: `journalctl -u vo-qidi-block -n 3` says "stopped QIDI's frpc" within 5 s. (Smart 5, 2026-12-09, dev 671f9748, idle: in 1,200 s `vo-qidi-block` ran `systemctl is-active frpc.service` 4 times, and `ip -4` and `ip -6 route show proto 86` 4 times each, counted with `strace -f -e trace=execve`. The build before asked `systemctl is-active` every 30 s, 40 times in 20 minutes, so 36 fewer. `systemctl start frpc.service` was answered 0.5 s later with "vo_qidi_block: stopped QIDI's frpc (active)", and frpc read inactive.)
- [ ] 7.5 Reboot a printer with an add-on installed. 120 s after boot, `usage_usec` of `system.slice/vo-addons.service` is under 50 ms (seconds before), the first `curl -w '%{time_total}' http://127.0.0.1:7131/api/addons` answers in under 0.2 s, and stopping the add-on's service by hand shows it stopped on the next poll of the page.

## Workflow follow-up

- Sync the delta specs and archive the change after review.
