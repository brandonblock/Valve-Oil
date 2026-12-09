# Tasks

## 1. Touchscreen GIF compare

- [x] 1.1 Resolve the GIF archive in `_operation_needs_apply` as the apply does, refuse a symlink at the destination and at each archive member under it, and hand the one parsed member list to `_gifs_match_archive`; verify with a host test, failing before the change, where a symlinked GIF whose target matches the archive is refused and left in place with no journal.

## 2. Memory ceilings

- [x] 2.1 Check how a changed unit reaches the printer on update. The units are guarded host patches with a restart service and aren't in `REBOOT_RECOMMENDING_OPERATIONS`, so a changed unit restarts its service and needs no reboot.
- [x] 2.2 Remove `MemoryMax=` from `vo-qidi-agent`, `vo-qidi-block`, and `vo-screen`, say in the comments why there is none, and drop it from the unit tests; verify `installer/tests/host/test_vo_screen_service.py` and `installer/tests/lifecycle/test_vo_services_install.py` pass.

## 3. VO screen at Klipper's status rate

- [x] 3.1 Take the chart sample with the status update that comes near its time (`pace::Sampler`), keep the half-second hold for updates that come sooner, and correct the four-a-second comments in `pace.rs`, `print_flow.rs`, and `cli.rs`; verify `cargo test -p vo-screen` with frames for updates once a second, updates stopping, and updates four a second.
- [x] 3.2 Send the bench relay's updates once a second, and make `bench/measure.sh` stop and start whichever touchscreen app runs.
- [x] 3.3 Re-measure Printing with the relay at one update a second on a Smart 5 and record it in design.md, beside the add-vo-screen table's figure.
- [x] 3.4 Rebuild the printers' program with `python3 scripts/build_vo_services.py --install`.

## 4. Measuring the services

- [x] 4.1 Read each service's CPU from its unit's cgroup in `scripts/measure_vo_services.sh`, keep the per-process figure and the difference as helpers, show `dbus.service` and `init.scope`, and keep memory from `/proc`; verify on a Smart 5 beside the earlier script over the same window.

## 5. Checks

- [x] 5.1 Run `python3 scripts/check_changed.py` with `.venv-thr`.

## Workflow follow-up

- Before the release, measure the services on a Max 4, a Plus 5, and a Smart 5 with the release installed, as the resource budget's scenario asks, since this change rebuilds the program.
- Sync the delta specs and archive the change after review.
