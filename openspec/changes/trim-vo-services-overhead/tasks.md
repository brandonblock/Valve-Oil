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

- [ ] 7.1 Smart 5 or Plus 5, idle, Valve Oil's Klipper: 30 `curl -s -o /dev/null -w '%{time_total}\n' 'http://127.0.0.1:7125/printer/objects/query?print_stats=state'` at random phases, three runs. Accept when the median is under 0.05 s and the worst under 0.2 s, and Fluidd's console still gets one status update a second.
- [ ] 7.2 Same printer: 30 `GET http://127.0.0.1:7133/api/status` at random phases, three runs, the first answer discarded. Accept when the mean is at least 0.8 s below the installed release's (1.5 to 1.6 s before on Valve Oil's Klipper).
- [ ] 7.3 Leave Settings → About open on the VO screen for 10 minutes, and read `usage_usec` of `system.slice/vo-status.service` before and after (or run `scripts/measure_vo_services.sh --seconds 600`). Accept when the 10 minutes cost at least 70% less than with the installed release, and `touch -m` on a file in `~/vo-klipper/klippy/extras` (a test printer only) flips Klipper's availability in the status within 60 s.
- [ ] 7.4 `scripts/measure_vo_services.sh --host <printer> --seconds 1200` at idle, before and after: `vo-qidi-block`'s helpers drop by about 40 runs of `systemctl is-active`. Then `sudo systemctl start frpc.service` on a test printer: `journalctl -u vo-qidi-block -n 3` says "stopped QIDI's frpc" within 5 s.
- [ ] 7.5 Reboot a printer with an add-on installed. 120 s after boot, `usage_usec` of `system.slice/vo-addons.service` is under 50 ms (seconds before), the first `curl -w '%{time_total}' http://127.0.0.1:7131/api/addons` answers in under 0.2 s, and stopping the add-on's service by hand shows it stopped on the next poll of the page.
- [ ] 7.6 Max 4: the same as 7.1 and 7.2 once a print the owner starts is running, to see the query path while printing.
- [ ] 7.7 Measure the services' idle budget on a Max 4, a Plus 5, and a Smart 5 with the release installed, since this change rebuilds the program.

## Workflow follow-up

- Sync the delta specs and archive the change after review.
