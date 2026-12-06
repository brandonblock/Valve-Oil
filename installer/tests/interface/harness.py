"""Runs a Valve Oil service as a process against a temporary printer, so one test describes it whether it is the Python
file in installer/system/ or a subcommand of the vo-services program.

- `Printer` is the temporary printer: a root directory standing for `/`, with fake `ip`, `systemctl`, `systemd-run`,
  and `busctl` commands in it and first on `PATH`. Each fake records its calls and keeps its state in `.fake/` under
  the root, so a test reads what the service ran and what that left behind.
- `FakeMoonraker` stands in for Moonraker's HTTP API on 127.0.0.1:7125 and its Unix socket at
  `home/qidi/printer_data/comms/moonraker.sock` under the root.
- `Service` runs one service under the root, with `NOTIFY_SOCKET` pointing at a socket the test reads `READY=1` from.
- `implementations(name)` lists what can run a service here: the Python file while it is still in installer/system/,
  and the program when `VO_SERVICES_BIN` names a build of `rust/` for this machine (the `rust` check sets it). A test
  module makes one test class per implementation with `for_each_implementation`.

The program moves every absolute path under `VO_SERVICES_TEST_ROOT`. A Python file is run by `pylauncher.py`, which
moves the absolute paths in the file's constants and defaults under the same root, so the file itself stays as the
printer runs it. A device is a regular file under the root; its answer to an ioctl request is the file beside it named
`<device>.ioctl-<request as 8 hex digits>`.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SYSTEM = REPO_ROOT / "installer/system"
LAUNCHER = Path(__file__).resolve().parent / "pylauncher.py"
FAKES = Path(__file__).resolve().parent / "fakes.py"
PROGRAM_ENV = "VO_SERVICES_BIN"
ROOT_ENV = "VO_SERVICES_TEST_ROOT"
# Each service's Python file and its subcommand of vo-services.
PYTHON_FILES = {
    "qidi-block": "vo_qidi_block.py",
    "remote-screen": "vo_remote_screen.py",
    "qidi-agent": "vo_qidi_agent.py",
    "addons": "vo_addons.py",
    "status": "vo_status.py",
}
FAKE_COMMANDS = {"ip": "/usr/bin/ip", "systemctl": "/bin/systemctl", "systemd-run": "/usr/bin/systemd-run",
                 "busctl": "/usr/bin/busctl"}
WAIT = 10.0


@dataclass(frozen=True)
class Implementation:
    name: str  # "python" or "program"
    service: str

    def command(self, args: tuple[str, ...] = ()) -> list[str]:
        if self.name == "python":
            return [sys.executable, "-I", str(LAUNCHER), str(SYSTEM / PYTHON_FILES[self.service]), *args]
        return [os.environ[PROGRAM_ENV], self.service, *args]


def implementations(service: str) -> list[Implementation]:
    found = []
    if (SYSTEM / PYTHON_FILES[service]).is_file():
        found.append(Implementation("python", service))
    program = os.environ.get(PROGRAM_ENV)
    if program and Path(program).is_file():
        found.append(Implementation("program", service))
    return found


def for_each_implementation(service: str, namespace: dict, base: type) -> None:
    """Add a test class to `namespace` for each implementation of `service`, from the mixin `base`; with none, a skipped
    one says why."""
    found = implementations(service)
    for implementation in found:
        name = f"{base.__name__}_{implementation.name}"
        namespace[name] = type(name, (base, unittest.TestCase), {"implementation": implementation})
    if not found:
        reason = f"no implementation of {service} here: its Python file is gone and {PROGRAM_ENV} isn't set"
        namespace[f"{base.__name__}_none"] = unittest.skip(reason)(type(f"{base.__name__}_none", (unittest.TestCase,), {}))


class Printer:
    """A temporary printer root with fake commands on PATH."""

    def __init__(self) -> None:
        # Short, so Unix socket paths under it stay within the 104-byte limit on macOS.
        self.root = Path(tempfile.mkdtemp(prefix="vo-if-", dir="/tmp"))
        self.fake_dir = self.root / ".fake"
        self.fake_dir.mkdir()
        bin_dir = self.root / ".fake/bin"
        bin_dir.mkdir()
        for name, path in FAKE_COMMANDS.items():
            script = f"#!{sys.executable}\nimport sys\nsys.path.insert(0, {str(FAKES.parent)!r})\nimport fakes\nfakes.main({name!r})\n"
            for target in (self.path(path), bin_dir / name):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(script)
                target.chmod(0o755)
        self.bin_dir = bin_dir

    def path(self, printer_path: str) -> Path:
        """Where a printer path is under the root."""
        return self.root / printer_path.lstrip("/")

    def write(self, printer_path: str, text: str) -> Path:
        target = self.path(printer_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return target

    def read(self, printer_path: str) -> str:
        return self.path(printer_path).read_text(encoding="utf-8")

    # ---- The fakes' state and calls ----

    def fake_state(self, command: str) -> dict:
        try:
            return json.loads((self.fake_dir / f"{command}.json").read_text())
        except FileNotFoundError:
            return {}

    def set_fake_state(self, command: str, state: dict) -> None:
        (self.fake_dir / f"{command}.json").write_text(json.dumps(state))

    def calls(self, command: str | None = None) -> list[list[str]]:
        """The fakes' calls in order: [command, *args]."""
        try:
            lines = (self.fake_dir / "calls.jsonl").read_text().splitlines()
        except FileNotFoundError:
            return []
        calls = [json.loads(line) for line in lines]
        return [call for call in calls if command is None or call[0] == command]

    def routes(self, protocol: str | None = None) -> set[str]:
        """The fake `ip`'s prohibit routes' addresses, those of one protocol when given."""
        return {route["address"] for route in self.fake_state("ip").get("routes", [])
                if protocol is None or route["protocol"] == protocol}

    def environment(self) -> dict[str, str]:
        env = {key: value for key, value in os.environ.items() if key not in ("NOTIFY_SOCKET", "PYTHONPATH")}
        env[ROOT_ENV] = str(self.root)
        env["PATH"] = f"{self.bin_dir}{os.pathsep}{env.get('PATH', '/usr/bin:/bin')}"
        return env

    def remove(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


class Service:
    """One service process on a `Printer`."""

    def __init__(self, implementation: Implementation, printer: Printer, *args: str) -> None:
        self.implementation = implementation
        self.printer = printer
        self.args = args
        self.process: subprocess.Popen | None = None
        self.output = ""
        self._notify: socket.socket | None = None

    def start(self) -> "Service":
        notify_path = self.printer.fake_dir / "notify.sock"
        notify_path.unlink(missing_ok=True)
        self._notify = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self._notify.bind(str(notify_path))
        env = self.printer.environment()
        env["NOTIFY_SOCKET"] = str(notify_path)
        self.process = subprocess.Popen(self.implementation.command(self.args), env=env, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return self

    def wait_ready(self, timeout: float = WAIT) -> bool:
        """Whether the service sent READY=1 before `timeout` or its exit."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._notify.settimeout(0.1)
            try:
                if b"READY=1" in self._notify.recv(4096).split(b"\n"):
                    return True
            except socket.timeout:
                if self.process.poll() is not None:
                    return False
        return False

    def stop(self, timeout: float = WAIT) -> int:
        """Send SIGTERM, as systemd stops a service, and return its exit status."""
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
        try:
            self.output += self.process.communicate(timeout=timeout)[0] or ""
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.output += self.process.communicate()[0] or ""
            raise AssertionError(f"{self.implementation} didn't stop within {timeout} s:\n{self.output}") from None
        finally:
            self._notify.close()
        return self.process.returncode

    def run(self, timeout: float = WAIT) -> subprocess.CompletedProcess:
        """Run to completion, for a one-shot command such as `qidi-block clear`."""
        result = subprocess.run(self.implementation.command(self.args), env=self.printer.environment(),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                timeout=timeout)
        self.output = result.stdout
        return result


class FakeMoonraker:
    """Moonraker's HTTP API on 127.0.0.1:7125 and its Unix socket under a `Printer`'s root.

    `objects` answers /printer/objects/query; `routes` maps "GET /path" or "POST /path" to a JSON answer or a
    (status, JSON) pair; `methods` maps a JSON-RPC method on the socket to its result. Every request is recorded in
    `requests` as (method, path or RPC method, body or params)."""

    SOCKET = "/home/qidi/printer_data/comms/moonraker.sock"

    def __init__(self, printer: Printer, *, port: int = 7125, objects: dict | None = None,
                 routes: dict | None = None, methods: dict | None = None) -> None:
        self.printer = printer
        self.objects = objects if objects is not None else {"print_stats": {"state": "standby"},
                                                            "idle_timeout": {"state": "Idle"}}
        self.routes = routes or {}
        self.methods = methods or {"server.info": {"klippy_state": "ready"}}
        self.requests: list[tuple] = []
        self.clients: list[socket.socket] = []
        moonraker = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def _answer(self, method: str) -> None:
                path, _, query = self.path.partition("?")
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                moonraker.requests.append((method, self.path, body.decode("utf-8", "replace")))
                status, answer = 404, {"error": {"code": 404, "message": "Not Found"}}
                if f"{method} {path}" in moonraker.routes:
                    answer = moonraker.routes[f"{method} {path}"]
                    status, answer = answer if isinstance(answer, tuple) else (200, answer)
                elif method == "GET" and path == "/printer/objects/query":
                    names = [part.split("=", 1)[0] for part in query.split("&") if part]
                    status = 200
                    answer = {"result": {"eventtime": 1.0,
                                         "status": {name: moonraker.objects.get(name, {}) for name in names}}}
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self._answer("GET")

            def do_POST(self) -> None:
                self._answer("POST")

        self.http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        socket_path = printer.path(self.SOCKET)
        socket_path.parent.mkdir(parents=True, exist_ok=True)
        self.unix = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.unix.bind(str(socket_path))
        self.unix.listen()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self.unix.accept()
            except OSError:
                return
            self.clients.append(client)
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client: socket.socket) -> None:
        buffer = b""
        while True:
            try:
                chunk = client.recv(65536)
            except OSError:
                return
            if not chunk:
                return
            buffer += chunk
            while b"\x03" in buffer:
                raw, buffer = buffer.split(b"\x03", 1)
                message = json.loads(raw)
                self.requests.append(("RPC", message.get("method"), message.get("params")))
                if "id" in message and "method" in message:
                    if message["method"] in self.methods:
                        reply = {"jsonrpc": "2.0", "id": message["id"], "result": self.methods[message["method"]]}
                    else:
                        reply = {"jsonrpc": "2.0", "id": message["id"],
                                 "error": {"code": -32601, "message": f"Method not found: {message['method']}"}}
                    client.sendall(json.dumps(reply).encode() + b"\x03")

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()
        self.unix.close()
        for client in self.clients:
            client.close()
