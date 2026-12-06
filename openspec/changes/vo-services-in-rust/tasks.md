## 1. Workspace, build, and checks

- [x] 1.1 Add the `rust/` Cargo workspace with `rust-toolchain.toml`, a committed `Cargo.lock`, and a `vo-services` binary that prints its version and package marker. Verify `cargo test` passes on the host. Done 2026-12-06: `rust/` with `vo-services` and the `vo-common`, `vo-http`, and `vo-moonraker` crates, toolchain 1.97.1. `vo-services --version` prints `vo-services 0.1.0 vo:services-program`, and `cargo test` passes on macOS.
- [x] 1.2 Add `scripts/build_vo_services.py`, which builds `aarch64-unknown-linux-musl` in a Rust image pinned by digest with `--locked`, LTO, `panic=abort`, stripping, and remapped paths. Commit the build under `installer/system/vo_services/`. Verify two clean builds give the same SHA-256 and that the program runs `--version` on a Max 4. Done: Rust's Alpine image for arm64 (`rust:1.97.1-alpine@sha256:58cc31b6…`), whose native target is the printers', plus pinned `cmake` and `make` for C dependencies. Two clean builds, one with an empty crate cache, gave `cdee8e6e…5d39b4` (1,658,840 bytes). A libjpeg-turbo test crate built with `turbojpeg` the same way twice gave the same bytes. Both ran on the Max 4.
- [x] 1.3 Add a `rust` check to `scripts/check_changed.py` (fmt, clippy with `-D warnings`, tests, and the reproducible-build comparison), and set up Rust for it in `.github/workflows/check-changed.yml`. Verify a source change without a rebuilt program fails the check. Done: `scripts/check_vo_services.py`, which also runs the interface tests against a host build and checks the license notices, on CI's `ubuntu-24.04-arm` runner. Changing a string in `main.rs` without a rebuild failed it with `installer/system/vo_services/vo-services (cdee8e6e…) is not the build of rust/`.
- [x] 1.4 Generate the crates' license notices into `THIRD_PARTY_NOTICES.md` and `LICENSES/` from `Cargo.lock`. Verify the `docs` and `bundle` checks pass. Done: `scripts/rust_licenses.py` writes the crates `cargo tree` lists for the target into `THIRD_PARTY_NOTICES.md` and `LICENSES/vo-services-crates.txt`, and the `rust` check runs it with `--check`. The `docs` and `bundle` checks pass.
- [x] 1.5 Install the program at `/usr/local/lib/valve-oil/vo-services` as a guarded host patch. It is root-owned, replaced by rename, recognized by its marker, and journaled by SHA-256, with uninstall removal and rollback. Add a row to `docs/under-the-hood.md`. Verify with host tests for absent, earlier-build, foreign-file, rollback, and uninstall cases. Done: `installer/runtime/vo_services.py` and a raw-bytes guarded patch with mode 0755 and root ownership, written beside the target, synced, and renamed into place. Uninstall also removes the empty `/usr/local/lib/valve-oil/`. `installer/tests/lifecycle/test_vo_services_install.py` covers absent, earlier build, foreign file, rollback, a second install, and uninstall.
- [x] 1.6 Add the shared library crates: the Moonraker Unix-socket and HTTP client, the `systemd-run` root helper, job and `.rc` files, and the `X-Valve-Oil` header check. Verify with unit tests against a fake Moonraker socket. Done: `vo-common` (paths, signals, readiness, commands, the root helper, job files, Python-style JSON), `vo-http` (tiny_http server and the `X-Valve-Oil` check), and `vo-moonraker` (Unix-socket JSON-RPC with ETX framing, one-shot socket requests, and the HTTP client). Their unit tests run against a fake Moonraker socket and HTTP server. `rust/README.md` describes their APIs.
- [x] 1.7 Add an interface-test harness in `installer/tests/` that runs a service as a process under a fake `PATH` (`systemd-run`, `ip`, `systemctl`, `busctl`), a fake Moonraker, and a temporary `printer_data`, and that can run against either the Python file or the program. Verify it runs the existing Python services green. Done: `installer/tests/interface/` (`harness.py`, `fakes.py`, `pylauncher.py`). `test_harness.py` runs `vo_status.py` and `vo_addons.py` green under it with the fake Moonraker and a fake `addons.sh`.
- [x] 1.8 Add `scripts/measure_vo_services.sh`, which samples CPU, RSS, and PSS of the Valve Oil services and the Python ones over 60 s from `/proc` over SSH. Verify it reproduces the 2026-12-06 survey's numbers on one printer. Done: on 2026-12-06 with the Python services, RSS plus swap per service was within about 10% of the survey on all three printers, such as `vo-qidi-block` at 10.5, 11.4, and 10.9 MB against the survey's 12, 12, and 12 MB, and `vo-status` at 23.7, 24.8, and 23.9 MB against 25, 25, and 26 MB.

## 2. vo-qidi-block

- [x] 2.1 Write interface tests for `/etc/hosts` blocks, prohibit routes, `frpc`, the database rows, `READY=1`, and `clear`, and run them green against `vo_qidi_block.py`. Done: `installer/tests/interface/test_qidi_block.py`, 11 tests, green against `vo_qidi_block.py` on 2026-12-06 before it was removed.
- [x] 2.2 Implement `vo-services qidi-block` and run the 2.1 tests green against it. Done: `rust/vo-services/src/qidi_block.rs`, with unit tests on a fake clock for the 5 s check, the 5-minute rewrite, and the 30 s frpc check. The 11 interface tests pass against it. Two deliberate differences, both where the Python service crashed: a public IPv6 address from QIDI's cloud is blocked instead of failing to sort against the IPv4 ones, and an `ip` or `systemctl` that times out or is missing is logged and the loop goes on. It also stops at once on SIGTERM instead of after its current 5 s sleep.
- [x] 2.3 Switch the unit's `ExecStart`, remove the Python file through the installer, and verify the host tests for the move, a changed Python file, and a service that doesn't start (rollback). Done: `vo-qidi-block.service` runs `/usr/local/lib/valve-oil/vo-services qidi-block`, and the `qidi_block` operation now removes the package's `vo_qidi_block.py`. Host tests cover the move, a changed Python file (kept, reported, and not run), and a start that fails, which rolls the unit, the Python file, and the program back and enables and restarts the earlier unit. That last part needed a fix: restoring an earlier release's unit used to disable and stop it.
- [x] 2.4 Install on a Max 4, a Plus 5, and a Smart 5. Verify QIDI's names don't resolve, routes are in place, `frpc` stays stopped, and uninstall clears everything. Record the budget measurement. Done 2026-12-06 on the Max 4, Plus 5, and Smart 5, each installed over the dev release with `build_copy_dry_run.sh --install`: QIDI's names resolve to 0.0.0.0 and `::`, the three prohibit routes are in place and refuse connections, GitHub still answers, `frpc` is inactive, the unit is `Type=notify` and active, and Moonraker and the touchscreen app are ordered after it. `qidi-block clear` removed the block and the routes, and a restart, which returns once the service is ready, took about 0.2 s and put them back. A second install on each printer changed nothing on the host and left the service's process and the program's inode as they were. Uninstall's removal is covered by the host tests, since a full uninstall also flashes QIDI's board firmware back. Measurements, 60 s at idle with Klipper ready (CPU %, then PSS and swap in kB):

  | Printer | Python | vo-services |
  |---|---|---|
  | Max 4 | 0.05%, 3,645 + 2,820 | 0.00%, 1,368 + 0 |
  | Plus 5 | 0.07%, 3,673 + 2,836 | 0.03%, 1,368 + 0 |
  | Smart 5 | 0.03%, 3,595 + 2,852 | 0.02%, 1,372 + 0 |

## 3. vo-remote-screen

- [ ] 3.1 Write interface tests for the WebSocket handshake, Origin check, viewer limit, `hello`/`error`, frames on change, pings, and touch events written to a fake evdev node, and run them green against `vo_remote_screen.py`.
- [ ] 3.2 Implement `vo-services remote-screen` with `turbojpeg` and a static libjpeg-turbo (design.md, Libraries), and run the 3.1 tests green against it.
- [ ] 3.3 Switch the unit off Moonraker's virtualenv, keeping its sandbox, groups, and quota, and remove the Python file. Verify with host tests as in 2.3.
- [ ] 3.4 On each printer, watch the screen from VO UI and Fluidd with view and control. Measure watched CPU against the Python service on the same screen, which it must not exceed. Record the budget measurement.

## 4. vo-qidi-agent

- [ ] 4.1 Write interface tests for agent identification, power-loss print state, error resume timings, `box_count`, the error list and file methods with their `api.` aliases, and LAN discovery packets, and run them green against the Python agent.
- [ ] 4.2 Implement `vo-services qidi-agent` with its errors, files, and LAN parts, and run the 4.1 tests green against it.
- [ ] 4.3 Switch the unit, remove the four Python files, and verify with host tests as in 2.3.
- [ ] 4.4 On each printer, verify QIDI Studio finds the printer, QIDI's app lists files and errors, and the power-loss record is written. Use only reads, restarts, and installs, with no motion. Record the budget measurement.

## 5. vo-addons

- [ ] 5.1 Write interface tests for every `/vo-addons/` route and header, the one-job lock, Spoolman configure and probe, the Tailscale and ZeroTier calls, and the OctoEverywhere calls against a local HTTPS stand-in, and run them green against `vo_addons.py`.
- [ ] 5.2 Implement `vo-services addons` and run the 5.1 tests green against it, including `ui/src/qidi/__tests__/vo-addons.test.ts` fixtures.
- [ ] 5.3 Switch the unit, remove the Python file, and verify with host tests as in 2.3.
- [ ] 5.4 On each printer, list, install, and remove an add-on from VO UI and configure Spoolman. Record the budget measurement.

## 6. vo-status

- [ ] 6.1 Write interface tests for every `/vo-status/` route, header, cache interval, job and `.rc` file, root helper call, the Klipper socket fallback, and `klipper_switch.py`'s POST, and run them green against `vo_status.py`.
- [ ] 6.2 Implement `vo-services status` and run the 6.1 tests green against it, including `ui/src/qidi/__tests__/vo-status.test.ts` fixtures.
- [ ] 6.3 Switch the unit, remove the Python file, and verify with host tests as in 2.3.
- [ ] 6.4 On each printer, from VO UI, run Check now, Diagnostics, the support bundle, a Wi-Fi scan, the Klipper switch, and Update now to the same release, with no motion. Record the budget measurement.

## 7. All five together

- [ ] 7.1 With all five moved, run `scripts/measure_vo_services.sh` on a Max 4, a Plus 5, and a Smart 5 and verify the budget: at most 15 MB summed PSS, and less idle CPU than the Python services measured on the same printer. Record the numbers in this change.
- [ ] 7.2 Auto-update from the last all-Python release to the all-Rust release and roll it back on one printer. Verify every service answers after each step.
