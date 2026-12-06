# Valve Oil's Rust workspace

`vo-services` is the program Valve Oil's background services run from, one subcommand per service, each as its own systemd unit. The installer puts it at `/usr/local/lib/valve-oil/vo-services` (`installer/runtime/vo_services.py`). The OpenSpec change `vo-services-in-rust` moves the Python services into it one at a time; `vo-qidi-block` and `vo-remote-screen` have moved.

| Crate | What it is |
|---|---|
| `vo-services/` | The program. `main.rs` dispatches subcommands; each service is a module (`qidi_block.rs`, `remote_screen/`). |
| `crates/vo-common/` | What every service shares: host paths, device ioctls, signals, readiness, commands, the root helper, job files, Python-style JSON. |
| `crates/vo-http/` | The HTTP server for the services that listen, and the `X-Valve-Oil` check. |
| `crates/vo-moonraker/` | Moonraker's Unix socket (JSON-RPC) and its HTTP API. |

There is no async runtime. Each service is a few threads with blocking I/O, as the Python services were.

## Building and checking

- `cargo test` in `rust/` runs the unit tests with the toolchain `rust-toolchain.toml` pins. `cargo fmt` and `cargo clippy --all-targets -- -D warnings` must be clean.
- `python3 scripts/build_vo_services.py --install` builds the printers' program in its pinned container (Docker, arm64) and copies it to `installer/system/vo_services/vo-services`. Commit that file with the source change. Without `--install` the script fails when the committed program isn't the source's build.
- `python3 scripts/rust_licenses.py` rewrites the crates' notices in `THIRD_PARTY_NOTICES.md` and `LICENSES/vo-services-crates.txt` after a dependency change.
- `python3 scripts/check_vo_services.py` is the `rust` check in `scripts/check_changed.py`: the above, plus the interface tests against a host build.
- The build container has a musl C toolchain and CMake, so a crate that builds C, such as libjpeg-turbo for `turbojpeg`, needs nothing more. A CMake build follows its crate's `opt-level`, so `Cargo.toml` gives `turbojpeg-sys` level 3 instead of the program's `s`, which would build libjpeg-turbo as `MinSizeRel`. `scripts/rust_licenses.py` takes a bundled C library's license files from `BUNDLED_LICENSES`.

## Interface tests

`installer/tests/interface/` runs a service as a process against a temporary printer and checks what it does from outside: files, commands, HTTP, sockets, readiness. `harness.implementations(service)` gives the Python file while it is still in `installer/system/`, and the program when `VO_SERVICES_BIN` names a host build (`rust/target/debug/vo-services`). `for_each_implementation` makes a test class for each, so a service's tests run green against Python before it moves and against the program after.

- `Printer()`: a temporary root with fake `ip`, `systemctl`, `systemd-run`, and `busctl` first on `PATH` and at their printer paths. `printer.calls("systemctl")` lists their calls; `printer.fake_state("ip")` and `set_fake_state` read and set what they hold (routes, unit states, `refuse`, `busctl` answers). `printer.write("/etc/hosts", text)` and `printer.path(...)` work in printer paths.
- `FakeMoonraker(printer, objects=..., routes=..., methods=...)`: Moonraker's HTTP API on 127.0.0.1:7125 and its socket under the root. `requests` records every call.
- `Service(implementation, printer, *args)`: `start()`, `wait_ready()` for `READY=1`, `stop()` with SIGTERM, or `run()` for a one-shot command.

The program moves every absolute path under `VO_SERVICES_TEST_ROOT` (`vo_common::paths::host`). `pylauncher.py` does the same for a Python file's constants, and for `/dev/...` and `/sys/...` literals anywhere in it, so neither needs changing to be tested. A fake device is a regular file under the root. Its answer to an ioctl is the file beside it named `<device>.ioctl-<request as 8 hex digits>` (`vo_common::device::ioctl`, and `pylauncher.py` for Python), as `test_remote_screen.py` stands in a framebuffer and a touchscreen.

## Shared APIs

### `vo_common`

- `paths::host("/etc/hosts") -> PathBuf`: a printer path, moved under the test root in the interface tests. Use it for every absolute path a service reads, writes, or runs.
- `device::ioctl(&file, path, request, &mut buffer)`: an ioctl that fills a buffer, answered from the file beside a fake device in the interface tests. `device::strerror(&error)`: an OS error's text as Python's `strerror` gave it on the printer, glibc's wording, without std's " (os error N)".
- `signals::Stop::install()`: catches SIGTERM and SIGINT. `stop.wait(duration)` sleeps until the timeout or a stop and returns whether a stop came; `stop.requested()`.
- `notify::ready()`: sends `READY=1` for a `Type=notify` unit; does nothing outside one.
- `command::run(program, args, timeout) -> io::Result<Output>`: runs to completion with output captured, killed after the timeout. `Output { status, stdout, stderr, timed_out }`.
- `root::AsRoot::new().cwd(dir).env(name, value).command(&argv)`: the `systemd-run --quiet --wait --pipe --collect --property=KillMode=process` command line, options in the order added. `root::refused(output)` tells a polkit refusal.
- `jobs::JobFiles::new("/home/qidi/.cache/valve-oil/<service>")`: `job.json`, `job.log`, and `job.rc`. `read()`, `write(&value)` (through `job.tmp` and a rename), `exit_status()`, `log_tail(n)`, and `start(&argv, cwd, rc_env, &env)`, which runs the command from a new session through `/bin/sh -c '"$@"; echo $? > "$<rc_env>"'` with its output in `job.log`. Also `alive(pid)`, `boot_id()`, `now_utc()`, `read_json(path, limit)`, `write_json`, `tail`.
- `pyjson::dumps(&value)` and `dumps_compact`: JSON as Python's `json.dumps` writes it (key order kept, non-ASCII escaped, Python's separators and float forms), so answers and files keep their bytes. `serde_json` is built with `preserve_order`.

### `vo_http`

- `Server::bind("127.0.0.1:7133")`, then `serve_replies(|request| -> Reply)` or `serve(|request| ...)` to answer or `request.upgrade(...)` yourself. Each request runs on its own thread.
- `Request`: `method()`, `path()`, `query()`, `header(name)`, `body(limit)`.
- `Reply::json(status, &value)` (with `Cache-Control: no-store`), `Reply::error(status, message)` for `{"error": message}`, `Reply::bytes`, `Reply::stream`, `Reply::empty`, `.header(name, value)`.
- `ActionCheck { service: "status", max_body, refuse_transfer_encoding, bad_length_status }.check(&mut request)`: the POST check the Python services made, in their order, returning the JSON object or an `HttpError { status, message }`.

### `vo_moonraker`

- `rpc::Connection::connect(path, handler)`: a JSON-RPC connection with a reader thread. `call(method, params, timeout)`, `notify(method, params)`, `wait_closed()`, `close()`. A `Handler` answers Moonraker's requests (`request`, each on its own thread) and takes its notifications (`notification`). `NoHandler` makes calls only.
- `rpc::request_once(path, method, params, timeout)`: one question on a socket, as vo-status asks Klipper's.
- `http::Client::new(vo_moonraker::URL)`: `get_json(path, timeout)` and `post_json(path, body, timeout)`; a status outside 2xx is `Error::Status`.

## Adding a service

1. Write its interface tests in `installer/tests/interface/` and run them green against the Python file.
2. Add a module to `vo-services/src/` and its subcommand to `main.rs`; run the tests green against the program.
3. Point its unit's `ExecStart` at `vo_services.command("<subcommand>")`, add the unit to `vo_services.UNITS`, and remove its Python files through the installer as `qidi_agent.BLOCK_PYTHON` does.
4. Rebuild with `scripts/build_vo_services.py --install` and commit the program.
