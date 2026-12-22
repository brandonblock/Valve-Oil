"""Runs a Valve Oil service, a subcommand of the vo-services program, as a process against a temporary printer, so a
test describes it from outside.

- `Printer` is the temporary printer: a root directory standing for `/`, with fake `ip`, `systemctl`, `systemd-run`,
  `busctl`, `sudo`, `chpasswd`, `nice`, and `ionice` commands in it and first on `PATH`. Each fake records its calls
  and keeps its state in `.fake/` under the root, so a test reads what the service ran and what that left behind.
- `FakeMoonraker` stands in for Moonraker's HTTP API on 127.0.0.1:7125 (`port(7125)`) and its Unix socket at
  `home/qidi/printer_data/comms/moonraker.sock` under the root.
- `Service` runs one service under the root, with `NOTIFY_SOCKET` pointing at a socket the test reads `READY=1` from.
- `implementations(name)` lists what can run a service here: the program, when `VO_SERVICES_BIN` names a build of
  `rust/` for this machine (the `rust` check sets it). A test module makes its test class with
  `for_each_implementation`, which skips it without a build.

The program moves every absolute path under `VO_SERVICES_TEST_ROOT`. A device is a regular file under the root; its
answer to an ioctl request is the file beside it named `<device>.ioctl-<request as 8 hex digits>`. A network
interface's address is the answer to `SIOCGIFADDR` from `/sys/class/net/<interface>.ioctl-00008915`
(`Printer.set_ipv4`), and an interface without that file has none.

Each test process has free ports of its own standing for the fixed ones (`FIXED_PORTS`), which
`VO_SERVICES_TEST_PORTS` hands the program, so test processes run side by side; `port(7133)` is where vo-status listens.

`Printer(time_scale=0.05)` sets `VO_SERVICES_TEST_TIME_SCALE`, which multiplies every wait a service makes of its own
(intervals, retries, settling times, not answers it waits for), so a test of a 40 s wait takes 2 s and still sees the
order and proportion of what the service does.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
FAKES = Path(__file__).resolve().parent / "fakes.py"
PROGRAM_ENV = "VO_SERVICES_BIN"
ROOT_ENV = "VO_SERVICES_TEST_ROOT"
TIME_SCALE_ENV = "VO_SERVICES_TEST_TIME_SCALE"
SIOCGIFADDR = 0x8915
FAKE_COMMANDS = {"ip": "/usr/bin/ip", "systemctl": "/bin/systemctl", "systemd-run": "/usr/bin/systemd-run",
                 "busctl": "/usr/bin/busctl", "sudo": "/usr/bin/sudo", "su": "/bin/su", "chpasswd": "/usr/sbin/chpasswd",
                 "nice": "/usr/bin/nice", "ionice": "/usr/bin/ionice", "timedatectl": "/usr/bin/timedatectl"}
PORTS_ENV = "VO_SERVICES_TEST_PORTS"
# Moonraker, vo-remote-screen, vo-addons, OctoEverywhere's plugin, vo-status, vo-ssh-console, vo-notify, vo-shares, and the camera
# stream.
FIXED_PORTS = (7125, 7130, 7131, 7132, 7133, 7134, 7136, 7139, 8080)
WAIT = 10.0


def free_ports(count: int) -> list[int]:
    """Ports nothing listens on now, each different."""
    sockets = [socket.socket(socket.AF_INET, socket.SOCK_STREAM) for _ in range(count)]
    try:
        for listener in sockets:
            listener.bind(("127.0.0.1", 0))
        return [listener.getsockname()[1] for listener in sockets]
    finally:
        for listener in sockets:
            listener.close()


def test_ports() -> dict[int, int]:
    """The runner's ports for this worker, or a free set for a direct test process."""
    configured = os.environ.get(PORTS_ENV)
    if configured is None:
        return dict(zip(FIXED_PORTS, free_ports(len(FIXED_PORTS))))
    try:
        ports: dict[int, int] = {}
        for pair in configured.split(","):
            fixed, moved = pair.split("=", 1)
            ports[int(fixed)] = int(moved)
    except ValueError as exc:
        raise RuntimeError(f"invalid {PORTS_ENV}") from exc
    if set(ports) != set(FIXED_PORTS) or len(set(ports.values())) != len(FIXED_PORTS):
        raise RuntimeError(f"invalid {PORTS_ENV}")
    return ports


PORTS = test_ports()


def port(fixed: int) -> int:
    """This process's port standing for a fixed one, such as 7133 for vo-status."""
    return PORTS[fixed]


@dataclass(frozen=True)
class Implementation:
    name: str  # "program"
    service: str  # its subcommand of vo-services

    def command(self, args: tuple[str, ...] = ()) -> list[str]:
        return [os.environ[PROGRAM_ENV], self.service, *args]


def implementations(service: str) -> list[Implementation]:
    found = []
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
        reason = f"no implementation of {service} here: {PROGRAM_ENV} isn't set"
        namespace[f"{base.__name__}_none"] = unittest.skip(reason)(type(f"{base.__name__}_none", (unittest.TestCase,), {}))


class Printer:
    """A temporary printer root with fake commands on PATH."""

    def __init__(self, *, time_scale: float | None = None) -> None:
        self.time_scale = time_scale
        # More of the services' environment, such as VO_SERVICES_TEST_RESOLVE.
        self.extra_env: dict[str, str] = {}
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

    def add_fake(self, name: str, printer_path: str) -> Path:
        """Put the fake command `name` (fakes.py) at a printer path, as an add-on's program is."""
        target = self.path(printer_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"#!{sys.executable}\nimport sys\nsys.path.insert(0, {str(FAKES.parent)!r})\nimport fakes\n"
                          f"fakes.main({name!r})\n")
        target.chmod(0o755)
        return target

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

    def set_ipv4(self, interface: str, address: str | None) -> None:
        """Give a network interface an IPv4 address, or take it away with None: the `struct ifreq` SIOCGIFADDR fills."""
        answer = self.path(f"/sys/class/net/{interface}.ioctl-{SIOCGIFADDR:08x}")
        if address is None:
            answer.unlink(missing_ok=True)
            return
        answer.parent.mkdir(parents=True, exist_ok=True)
        ifreq = interface.encode().ljust(16, b"\0") + struct.pack("<HH", socket.AF_INET, 0) + socket.inet_aton(address)
        answer.write_bytes(ifreq.ljust(40, b"\0"))

    # ---- The fakes' state and calls ----

    def fake_state(self, command: str) -> dict:
        try:
            return json.loads((self.fake_dir / f"{command}.json").read_text())
        except FileNotFoundError:
            return {}

    def set_fake_state(self, command: str, state: dict) -> None:
        """Replaces the file whole, as `fakes.save` does: a fake that polls it, such as a held `addons.sh`, would
        otherwise read it empty or cut short while it's written, fail, and fail the test's job."""
        temporary = self.fake_dir / f".{command}.{os.getpid()}.tmp"
        temporary.write_text(json.dumps(state))
        temporary.replace(self.fake_dir / f"{command}.json")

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
        env[PORTS_ENV] = ",".join(f"{fixed}={moved}" for fixed, moved in PORTS.items())
        if self.time_scale is not None:
            env[TIME_SCALE_ENV] = repr(self.time_scale)
        env["PATH"] = f"{self.bin_dir}{os.pathsep}{env.get('PATH', '/usr/bin:/bin')}"
        env.update(self.extra_env)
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


WEBSOCKET_KEY = "dGhlIHNhbXBsZSBub25jZQ=="  # RFC 6455's example


class WebSocketClient:
    """A WebSocket client as a browser behind nginx is: masked frames, Host and Origin headers. A subclass sets the
    service's `port`."""

    port = 0

    def __init__(self, request: bytes) -> None:
        self.socket = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        self.socket.sendall(request)
        self.buffer = b""
        head = self._read_until(b"\r\n\r\n")
        self.head = head.decode("latin-1")

    @staticmethod
    def request(*, path: str = "/ws?token=abc", method: str = "GET", host: str = "printer.local",
                origin: str | None = "http://printer.local", version: str = "13", key: str | None = WEBSOCKET_KEY,
                upgrade: str = "websocket", connection: str = "keep-alive, Upgrade") -> bytes:
        lines = [f"{method} {path} HTTP/1.1", f"Host: {host}", f"Upgrade: {upgrade}", f"Connection: {connection}",
                 f"Sec-WebSocket-Version: {version}"]
        if key is not None:
            lines.append(f"Sec-WebSocket-Key: {key}")
        if origin is not None:
            lines.append(f"Origin: {origin}")
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")

    @classmethod
    def connect(cls, **options) -> "WebSocketClient":
        return cls(cls.request(**options))

    def _recv(self) -> bytes:
        chunk = self.socket.recv(65536)
        if not chunk:
            raise EOFError("connection closed")
        return chunk

    def _read_until(self, separator: bytes) -> bytes:
        while separator not in self.buffer:
            self.buffer += self._recv()
        head, _, self.buffer = self.buffer.partition(separator)
        return head + separator

    def _read(self, count: int) -> bytes:
        while len(self.buffer) < count:
            self.buffer += self._recv()
        data, self.buffer = self.buffer[:count], self.buffer[count:]
        return data

    def message(self, timeout: float = 10.0) -> tuple[int, bytes]:
        self.socket.settimeout(timeout)
        first, second = self._read(2)
        assert first & 0x80 and not first & 0x70, "a server frame is final with no extensions"
        assert not second & 0x80, "a server frame is not masked"
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._read(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._read(8))[0]
        return first & 0x0F, self._read(length)

    def json(self, timeout: float = 10.0) -> dict:
        opcode, payload = self.message(timeout)
        assert opcode == 0x1, (opcode, payload[:40])
        return json.loads(payload)

    def send(self, opcode: int, payload: bytes, *, mask: bool = True, final: bool = True) -> None:
        head = bytes((0x80 * final | opcode,))
        flag = 0x80 if mask else 0
        if len(payload) < 126:
            head += bytes((flag | len(payload),))
        elif len(payload) < 1 << 16:
            head += bytes((flag | 126,)) + struct.pack("!H", len(payload))
        else:
            head += bytes((flag | 127,)) + struct.pack("!Q", len(payload))
        key = os.urandom(4) if mask else b""
        body = bytes(byte ^ key[index % 4] for index, byte in enumerate(payload)) if mask else payload
        self.socket.sendall(head + key + body)

    def closed(self, timeout: float = 5.0) -> bool:
        """Whether the server closes the connection, past anything it sends first."""
        self.socket.settimeout(timeout)
        try:
            while True:
                self._recv()
        except EOFError:
            return True
        except ConnectionResetError:
            return True
        except socket.timeout:
            return False

    def close(self) -> None:
        self.socket.close()


class RpcFailure(Exception):
    """Raised by a `FakeMoonraker` method to answer with a JSON-RPC error."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"{code} {message}")
        self.code, self.message = code, message


class FakeMoonraker:
    """Moonraker's HTTP API on 127.0.0.1:7125 and its Unix socket under a `Printer`'s root.

    `objects` answers /printer/objects/query (each name unquoted); `routes` maps "GET /path", "POST /path", or
    "DELETE /path" to a JSON answer or a (status, JSON) pair, or to a function of the request's body that returns one;
    `methods` maps a JSON-RPC method on the socket to its result, or to a function of the params that returns it or
    raises `RpcFailure`. With
    `drop` set, HTTP connections close without an answer, as a stuck or restarting Moonraker drops them, so a client
    sees no answer rather than an error. Every request is recorded in `requests` as (method, path or RPC method,
    body or params), and each RPC call also in `calls` as (time.monotonic(), method, params). With `http=False` only the
    socket is served.

    For a client that is an agent, as vo-qidi-agent is: `notify` sends it a notification, `request` calls one of its
    methods and returns the answer and its bytes, `disconnect` closes the connection as a Moonraker restart does, and
    `wait_for` waits for a call."""

    SOCKET = "/home/qidi/printer_data/comms/moonraker.sock"

    def __init__(self, printer: Printer, *, port: int = 7125, objects: dict | None = None,
                 routes: dict | None = None, methods: dict | None = None, http: bool = True) -> None:
        self.printer = printer
        self.objects = objects if objects is not None else {"print_stats": {"state": "standby"},
                                                            "idle_timeout": {"state": "Idle"}}
        self.routes = routes or {}
        self.methods = methods if methods is not None else {"server.info": {"klippy_state": "ready"}}
        self.requests: list[tuple] = []
        self.drop = False
        self.calls: list[tuple] = []
        self.clients: list[socket.socket] = []
        self._replies: dict[int, tuple[dict, bytes]] = {}
        self._changed = threading.Condition()
        self._send_lock = threading.Lock()
        self._next_id = 10000
        moonraker = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def _answer(self, method: str) -> None:
                path, _, query = self.path.partition("?")
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                moonraker.requests.append((method, self.path, body.decode("utf-8", "replace")))
                if moonraker.drop:
                    self.close_connection = True
                    return
                status, answer = 404, {"error": {"code": 404, "message": "Not Found"}}
                if f"{method} {path}" in moonraker.routes:
                    answer = moonraker.routes[f"{method} {path}"]
                    answer = answer(body) if callable(answer) else answer
                    status, answer = answer if isinstance(answer, tuple) else (200, answer)
                elif method == "GET" and path == "/printer/objects/query":
                    names = [urllib.parse.unquote(part.split("=", 1)[0]) for part in query.split("&") if part]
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

            def do_DELETE(self) -> None:
                self._answer("DELETE")

        self.http = None
        if http:
            self.http = ThreadingHTTPServer(("127.0.0.1", PORTS[port]), Handler)
            self.http.daemon_threads = True
            threading.Thread(target=self.http.serve_forever, daemon=True).start()
        socket_path = printer.path(self.SOCKET)
        socket_path.parent.mkdir(parents=True, exist_ok=True)
        socket_path.unlink(missing_ok=True)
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
            with self._changed:
                self.clients.append(client)
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _send(self, client: socket.socket, message: dict) -> None:
        with self._send_lock:
            try:
                client.sendall(json.dumps(message).encode() + b"\x03")
            except OSError:
                pass

    def _serve(self, client: socket.socket) -> None:
        buffer = b""
        while True:
            try:
                chunk = client.recv(65536)
            except OSError:
                break
            if not chunk:
                break
            buffer += chunk
            while b"\x03" in buffer:
                raw, buffer = buffer.split(b"\x03", 1)
                message = json.loads(raw)
                if "method" not in message:
                    with self._changed:
                        self._replies[message.get("id")] = (message, raw)
                        self._changed.notify_all()
                    continue
                # Answered before it is recorded, so a test that saw a call knows its answer is on its way.
                if "id" in message:
                    self._answer_call(client, message)
                self.requests.append(("RPC", message.get("method"), message.get("params")))
                with self._changed:
                    self.calls.append((time.monotonic(), message["method"], message.get("params")))
                    self._changed.notify_all()
        with self._changed:
            if client in self.clients:
                self.clients.remove(client)
            self._changed.notify_all()
        client.close()

    def _answer_call(self, client: socket.socket, message: dict) -> None:
        method = message["method"]
        reply = {"jsonrpc": "2.0", "id": message["id"]}
        if method not in self.methods:
            reply["error"] = {"code": -32601, "message": f"Method not found: {method}"}
        else:
            answer = self.methods[method]
            try:
                reply["result"] = answer(message.get("params")) if callable(answer) else answer
            except RpcFailure as failure:
                reply.pop("result", None)
                reply["error"] = {"code": failure.code, "message": failure.message}
        self._send(client, reply)

    # ---- A client that is an agent ----

    def connected(self) -> list[socket.socket]:
        with self._changed:
            return list(self.clients)

    def notify(self, method: str, params=None) -> None:
        """A notification to every connected client, as Moonraker sends Klipper's status and events."""
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        for client in self.connected():
            self._send(client, message)

    def status_update(self, changes: dict) -> None:
        self.notify("notify_status_update", [changes, 1.0])

    def request(self, method: str, params=None, timeout: float = WAIT) -> tuple[dict, bytes]:
        """Call one of the connected agent's methods; returns its answer, parsed and as the bytes it sent."""
        [client] = self.connected()
        with self._changed:
            self._next_id += 1
            request_id = self._next_id
        message = {"jsonrpc": "2.0", "method": method, "id": request_id}
        if params is not None:
            message["params"] = params
        self._send(client, message)
        with self._changed:
            if not self._changed.wait_for(lambda: request_id in self._replies, timeout):
                raise AssertionError(f"no answer to {method} within {timeout} s")
            return self._replies.pop(request_id)

    def disconnect(self) -> None:
        """Close every client's connection, as Moonraker does when it restarts."""
        for client in self.connected():
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            client.close()

    def called(self, method: str) -> list:
        """The params of each call of `method`, in order."""
        with self._changed:
            return [params for _, name, params in self.calls if name == method]

    def wait_for(self, method: str, count: int = 1, timeout: float = WAIT, where=None) -> list:
        """Wait until `method` has been called `count` times (those whose params pass `where`); returns their params."""
        def matching():
            return [params for params in self.called(method) if where is None or where(params)]
        with self._changed:
            if not self._changed.wait_for(lambda: len(matching()) >= count, timeout):
                raise AssertionError(f"{method} called {len(matching())} times, not {count}, within {timeout} s: "
                                     f"{[name for _, name, _ in self.calls]}")
        return matching()

    def wait_until(self, condition, timeout: float = WAIT, message: str = "condition") -> None:
        deadline = time.monotonic() + timeout
        with self._changed:
            while not condition():
                left = deadline - time.monotonic()
                if left <= 0:
                    raise AssertionError(f"{message} not met within {timeout} s")
                self._changed.wait(min(left, 0.05))

    def stop_http(self) -> None:
        """Stop answering HTTP, as a Moonraker that is down, keeping the port's lock until `close`."""
        if self.http is not None:
            self.http.shutdown()
            self.http.server_close()
            self.http = None

    def close(self) -> None:
        self.stop_http()
        # On Linux a socket closed while another thread waits in accept() or recv() stays open until that call
        # returns. shutdown() wakes it.
        try:
            self.unix.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.unix.close()
        self.disconnect()
