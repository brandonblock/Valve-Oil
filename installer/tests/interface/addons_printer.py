"""A printer for vo-addons' interface tests: the package's `addons.sh`, Tailscale's and ZeroTier's programs as fakes
(fakes.py), a fake Moonraker, OctoEverywhere's plugin on 127.0.0.1:7132, and OctoEverywhere's service as a local
HTTPS stand-in that the printer's trust store and name lookup lead to."""
from __future__ import annotations

import functools
import json
import shutil
import socket
import socketserver
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from installer.tests.interface.harness import WAIT, FakeMoonraker, Printer, Service, port

PORT = port(7131)
BASE = f"http://127.0.0.1:{PORT}"
BUNDLE = "/home/qidi/valve-oil"
ADDONS_SH = f"{BUNDLE}/addons.sh"
MANIFEST = f"{BUNDLE}/installer/package.yaml"
ADDONS_ROOT = "/home/qidi/vo-addons"
STATE_DIR = "/home/qidi/.cache/valve-oil/addons"
MOONRAKER_CONF = "/home/qidi/printer_data/config/moonraker.conf"
INSTALLER_LOCK = "/home/qidi/printer_data/.vo_installer.lock"
TAILSCALE = f"{ADDONS_ROOT}/tailscale/app/tailscale"
ZEROTIER = f"{ADDONS_ROOT}/zerotier/app/zerotier-one"
TRUST_STORE = "/etc/ssl/certs/ca-certificates.crt"
# What Valve Oil UI sends with a POST (ui/src/qidi/vo-addons.ts).
# How long the add-ons service keeps installed add-ons' service states, and the print state the page shows.
SERVICE_STATES_SECONDS = 9.0
SHOWN_PRINT_STATE_SECONDS = 2.0
POST_HEADERS = {"X-Valve-Oil": "addons", "Content-Type": "application/json"}


def entry(addon: str, state: str = "not_installed", **fields) -> dict:
    """An add-on as `addons.sh list --json` lists it, as ui/src/qidi/__tests__/vo-addons.test.ts's fixture has it."""
    return {"id": addon, "name": addon.title(), "description": f"{addon.title()} add-on.",
            "homepage": f"https://{addon}.example", "available_version": "1.0.0",
            "installed_version": "1.0.0" if state != "not_installed" else None, "state": state,
            "service": f"vo-{addon}.service" if state != "not_installed" else None, **fields}


LISTED = [entry("octoeverywhere"), entry("obico", "installed"), entry("tailscale", "installed"),
          entry("zerotier", "update_available")]


@functools.lru_cache(maxsize=1)
def certificates() -> dict[str, Path]:
    """A test CA and a server certificate it signed for octoeverywhere.com and spoolman.test, made once per run."""
    folder = Path(tempfile.mkdtemp(prefix="vo-if-tls-"))
    (folder / "ca.cnf").write_text(
        "[req]\ndistinguished_name = dn\nx509_extensions = v3_ca\nprompt = no\n[dn]\nCN = Valve Oil test CA\n"
        "[v3_ca]\nbasicConstraints = critical,CA:TRUE\nkeyUsage = critical,keyCertSign,cRLSign\n"
        "subjectKeyIdentifier = hash\n")
    (folder / "server.cnf").write_text(
        "[req]\ndistinguished_name = dn\nprompt = no\n[dn]\nCN = octoeverywhere.com\n")
    (folder / "server.ext").write_text(
        "basicConstraints = CA:FALSE\nkeyUsage = critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage = serverAuth\nsubjectAltName = DNS:octoeverywhere.com,DNS:spoolman.test\n"
        "authorityKeyIdentifier = keyid\n")
    for command in (
        ["req", "-x509", "-new", "-nodes", "-newkey", "rsa:2048", "-keyout", "ca.key", "-out", "ca.pem", "-days", "3",
         "-config", "ca.cnf"],
        ["req", "-new", "-nodes", "-newkey", "rsa:2048", "-keyout", "server.key", "-out", "server.csr",
         "-config", "server.cnf"],
        ["x509", "-req", "-in", "server.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial",
         "-out", "server.pem", "-days", "3", "-extfile", "server.ext"],
    ):
        subprocess.run(["openssl", *command], cwd=folder, check=True, capture_output=True)
    return {"folder": folder, "ca": folder / "ca.pem", "cert": folder / "server.pem", "key": folder / "server.key"}


def tearDownModule() -> None:  # noqa: N802 - unittest's name
    if certificates.cache_info().currsize:
        shutil.rmtree(certificates()["folder"], ignore_errors=True)
        certificates.cache_clear()


class UnixHTTPServer(ThreadingHTTPServer):
    address_family = socket.AF_UNIX

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)


class StandIn:
    """An HTTP or HTTPS server on an ephemeral port, or on a Unix socket at `path`, that answers from `routes` ("METHOD /path" to a JSON answer, a
    (status, JSON) pair, or a function of the body returning one) and records each request as (method, path, headers
    with lower-case names, body)."""

    def __init__(self, routes: dict, *, tls: bool = False, port: int = 0, path: Path | None = None) -> None:
        self.routes = routes
        self.requests: list[tuple[str, str, dict, bytes]] = []
        self.received = threading.Event()
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def _answer(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                stand_in.requests.append((self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                stand_in.received.set()
                answer = stand_in.routes.get(f"{self.command} {self.path}", (404, {"error": "Not found"}))
                answer = answer(body) if callable(answer) else answer
                status, answer = answer if isinstance(answer, tuple) else (200, answer)
                data = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = _answer

        self.server = UnixHTTPServer(str(path), Handler) if path else ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        if tls:
            files = certificates()
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(files["cert"], files["key"])
            self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.port = None if path else self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class AddonsCase:
    """A test mixin: a printer with Valve Oil's bundle and add-ons, vo-addons run on it, and Moonraker's side."""

    implementation = None
    time_scale = 0.05
    listed = LISTED

    def setUp(self) -> None:
        self.printer = Printer(time_scale=self.time_scale)
        self.addCleanup(self.printer.remove)
        self.printer.add_fake("addons.sh", ADDONS_SH)
        self.printer.write(MANIFEST, "package: valve-oil\n")
        self.printer.path(ADDONS_ROOT).mkdir(parents=True)
        self.printer.path("/etc/systemd/system").mkdir(parents=True)
        # As the service leaves it, so making it doesn't change the home directory the list depends on.
        self.printer.path(STATE_DIR).mkdir(parents=True)
        self.printer.set_fake_state("addons.sh", {"list": {"addons": self.listed}})
        self.moonraker = FakeMoonraker(self.printer, http=True)
        self.addCleanup(self.moonraker.close)
        self.service: Service | None = None

    def start(self, *, resolve: dict | None = None) -> Service:
        """Start the service and wait until it listens. `resolve` answers name lookups (`VO_SERVICES_TEST_RESOLVE`)."""
        if resolve:
            self.printer.extra_env["VO_SERVICES_TEST_RESOLVE"] = ",".join(f"{k}={v}" for k, v in resolve.items())
        service = Service(self.implementation, self.printer).start()
        self.addCleanup(lambda: service.process.poll() is None and service.stop())
        deadline = time.monotonic() + 15
        while True:
            if service.process.poll() is not None:
                raise AssertionError(f"{self.implementation} exited:\n{service.process.communicate()[0]}")
            try:
                socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise AssertionError(f"{self.implementation} never listened on {PORT}") from None
                time.sleep(0.02)
        self.service = service
        return service

    def trust_stand_ins(self) -> None:
        """Put the test CA in the printer's trust store, as Debian's ca-certificates bundle."""
        self.printer.write(TRUST_STORE, certificates()["ca"].read_text())

    # ---- Requests ----

    def call(self, method: str, path: str, *, body: bytes | None = None, headers: dict | None = None,
             timeout: float = 30) -> tuple[int, dict, bytes]:
        """The status, headers (lower-case names), and body bytes of a request to the service."""
        request = urllib.request.Request(BASE + path, data=body, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as reply:
                return reply.status, {k.lower(): v for k, v in reply.headers.items()}, reply.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, {k.lower(): v for k, v in error.headers.items()}, error.read()

    def get(self, path: str = "/api/addons") -> tuple[int, dict]:
        status, _, data = self.call("GET", path)
        return status, json.loads(data)

    def post(self, path: str, body: dict | None = None, *, headers: dict | None = None,
             timeout: float = 30) -> tuple[int, dict]:
        status, _, data = self.call("POST", path, body=json.dumps(body if body is not None else {}).encode(),
                                    headers=headers if headers is not None else POST_HEADERS, timeout=timeout)
        return status, json.loads(data)

    def wait_until(self, condition, message: str, timeout: float = WAIT):
        deadline = time.monotonic() + timeout
        while True:
            value = condition()
            if value:
                return value
            if time.monotonic() > deadline:
                raise AssertionError(f"{message} not within {timeout} s")
            time.sleep(0.02)

    def finished_job(self) -> dict:
        return self.wait_until(lambda: (job := self.get()[1]["job"]) and job["state"] != "running" and job,
                               "the job finishing")
