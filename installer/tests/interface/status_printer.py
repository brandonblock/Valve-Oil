"""A printer for vo-status' interface tests: Valve Oil's bundle with fakes for the scripts the service runs from it
(fakes.py: `bootstrap`, `wifi_scan`, `wifi_join`, and the real Diagnostics checker), Klipper's Python answering the
launcher's `--check`, a fake Moonraker reporting an idle printer, the boot's ID and uptime, the zone files, and the
service listening on 127.0.0.1:7133 as vo-status.service runs it."""
from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from installer.tests.interface.harness import REPO_ROOT, WAIT, FakeMoonraker, Printer, Service, port

PORT = port(7133)
BASE = f"http://127.0.0.1:{PORT}"
HOME = "/home/qidi"
PRINTER_DATA = f"{HOME}/printer_data"
BUNDLE = f"{HOME}/valve-oil"
BOOTSTRAP = f"{BUNDLE}/installer/runtime/bootstrap.py"
WIFI_SCAN = f"{BUNDLE}/installer/runtime/wifi_scan.py"
WIFI_JOIN = f"{BUNDLE}/installer/runtime/wifi_join.py"
DIAGNOSTICS = f"{BUNDLE}/installer/runtime/diagnostics.py"
STATE_DIR = f"{HOME}/.cache/valve-oil/status"
STATUS_FILE = f"{PRINTER_DATA}/.vo_status.json"
ENROLLMENT = f"{PRINTER_DATA}/.vo_auto_update_enrolled"
EXPERIMENTAL = f"{PRINTER_DATA}/.vo_experimental_updates"
SETTINGS = f"{PRINTER_DATA}/.vo_auto_update_settings.json"
AUTO_UPDATE_STATE = f"{PRINTER_DATA}/config/vo_auto_update_state.json"
GLOBALS = f"{PRINTER_DATA}/config/vo-macros/globals.cfg"
MANIFEST = f"{HOME}/update/firmware_manifest.json"
LOGS = f"{PRINTER_DATA}/logs"
INSTALLER_LOCK = f"{PRINTER_DATA}/.vo_installer.lock"
FIRMWARE_RECORD = f"{PRINTER_DATA}/.vo_firmware_update_pending.json"
TIME_ZONE_RECORD = f"{PRINTER_DATA}/.vo_time_zone.json"
CLOCK_RECORD = f"{PRINTER_DATA}/.vo_clock.json"
TIMER = "/etc/systemd/system/vo-auto-update.timer"
KLIPPER_CHOICE = f"{PRINTER_DATA}/.vo_klipper.json"
KLIPPER_STATUS = f"{PRINTER_DATA}/.vo_klipper_status.json"
KLIPPER_READY = f"{PRINTER_DATA}/.vo_klipper_ready.json"
KLIPPER_LAUNCHER = "/usr/local/lib/vo_klipper_launch.py"
KLIPPER_PYTHON = f"{HOME}/klippy-env/bin/python"
KLIPPY_SOCKET = f"{PRINTER_DATA}/comms/klippy.sock"
BOOT_ID = "/proc/sys/kernel/random/boot_id"
# What Valve Oil UI sends with a POST (ui/src/qidi/vo-status.ts voStatusRequest), and a browser adds.
POST_HEADERS = {"X-Valve-Oil": "status", "Content-Type": "application/json"}
BROWSER = {**POST_HEADERS, "Host": "printer.local", "Origin": "http://printer.local"}
SYSTEMD_RUN = ["systemd-run", "--quiet", "--wait", "--pipe", "--collect", "--property=KillMode=process"]
# An idle printer, as Moonraker reports it.
IDLE = {"print_stats": {"state": "standby"}, "virtual_sdcard": {"is_active": False}, "webhooks": {"state": "ready"},
        "heaters": {"available_heaters": ["extruder", "heater_bed"]}, "extruder": {"target": 0.0},
        "heater_bed": {"target": 0.0}, "pause_resume": {"is_paused": False}}


class KlipperError(Exception):
    """A `methods` answer that Klipper sends as an error with this message."""


class FakeKlipper:
    """Klipper's API socket: answers `objects/query` from `status` and `info` with `state`, and each method in
    `methods` with its function of the params (raising KlipperError for an error), each request recorded with its
    time.monotonic() in `times`."""

    def __init__(self, path: Path, status: dict, state: str = "ready", methods: dict | None = None) -> None:
        self.status, self.state = status, state
        self.methods = methods or {}
        self.requests: list[dict] = []
        self.times: list[float] = []
        self.lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        self.path = path
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(str(path))
        self.listener.listen()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client: socket.socket) -> None:
        buffer = b""
        with client:
            while b"\x03" not in buffer:
                chunk = client.recv(65536)
                if not chunk:
                    return
                buffer += chunk
            request = json.loads(buffer.split(b"\x03", 1)[0])
            with self.lock:
                self.times.append(time.monotonic())
                self.requests.append(request)
            answer = {"id": request["id"]}
            if request["method"] in self.methods:
                try:
                    answer["result"] = self.methods[request["method"]](request["params"])
                except KlipperError as error:
                    answer["error"] = {"error": "WebRequestError", "message": str(error)}
            elif request["method"] == "info":
                answer["result"] = {"state": self.state}
            else:
                answer["result"] = {"eventtime": 1.0, "status": {name: self.status.get(name, {})
                                                                 for name in request["params"]["objects"]}}
            client.sendall(json.dumps(answer).encode() + b"\x03")

    def close(self) -> None:
        # On Linux a listener closed while a thread waits in accept() keeps listening until that accept returns.
        # shutdown() wakes the accept.
        try:
            self.listener.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.listener.close()
        self.path.unlink(missing_ok=True)


class StatusCase:
    """A test mixin: a printer with Valve Oil's bundle, vo-status run on it, and Moonraker's side."""

    implementation = None
    time_scale = 0.05

    def setUp(self) -> None:
        self.printer = Printer(time_scale=self.time_scale)
        self.addCleanup(self.printer.remove)
        self.addCleanup(self.stop_runs)
        printer = self.printer
        # The program runs the printer's Python, and reads the zone files and the boot's ID, at the printer's paths.
        python = printer.path("/usr/bin/python3")
        python.parent.mkdir(parents=True, exist_ok=True)
        python.symlink_to(sys.executable)
        printer.path("/usr/share").mkdir(parents=True, exist_ok=True)
        printer.path("/usr/share/zoneinfo").symlink_to("/usr/share/zoneinfo")
        printer.write(BOOT_ID, "boot-2\n")
        printer.write("/proc/uptime", "600.00 1200.00\n")
        printer.write("/proc/swaps", "Filename\tType\tSize\tUsed\tPriority\n/dev/zram0 partition 241660 0 100\n")
        printer.path(f"{PRINTER_DATA}/config").mkdir(parents=True)
        printer.add_fake("bootstrap", BOOTSTRAP)
        printer.add_fake("wifi_scan", WIFI_SCAN)
        printer.add_fake("wifi_join", WIFI_JOIN)
        printer.add_fake("klippy_python", KLIPPER_PYTHON)
        # The service's state folder, as an earlier start left it.
        printer.path(STATE_DIR).mkdir(parents=True)
        self.moonraker = FakeMoonraker(printer, objects=json.loads(json.dumps(IDLE)), routes={
            "GET /printer/info": lambda body: {"result": dict(self.klippy)},
            "GET /server/info": lambda body: {"result": {"klippy_state": self.klippy["state"]}},
            "POST /machine/services/restart": {"result": "ok"},
            "POST /printer/firmware_restart": {"result": "ok"},
        })
        self.addCleanup(self.moonraker.close)
        self.klippy = {"state": "ready", "state_message": "Printer is ready", "klipper_path": f"{HOME}/klipper"}
        self.service: Service | None = None

    # ---- The service ----

    def start(self) -> Service:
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

    def restart(self) -> Service:
        self.service.stop()
        return self.start()

    def runs(self) -> list[dict]:
        """The bundle's bootstrap.py runs, in order."""
        try:
            lines = self.printer.path("/.fake/bootstrap.jsonl").read_text().splitlines()
        except FileNotFoundError:
            return []
        return [json.loads(line) for line in lines]

    def stop_runs(self) -> None:
        """End every run the service left going, with its session."""
        self.printer.set_fake_state("bootstrap", {})
        for run in self.runs():
            try:
                os.killpg(run["session"], signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

    def install_diagnostics(self, *, hold: bool = False) -> Path:
        """The bundle's Diagnostics checker, the repository's, which waits while `hold` until the returned file exists."""
        checker = self.printer.path(f"{BUNDLE}/installer/runtime/checker.py")
        shutil.copy(REPO_ROOT / "installer/runtime/diagnostics.py", checker)
        go = self.printer.path("/.fake/diagnostics-go")
        if not hold:
            go.touch()
        self.printer.write(DIAGNOSTICS, (
            "import os, runpy, sys, time\n"
            f"while not os.path.exists({str(go)!r}):\n    time.sleep(0.01)\n"
            "sys.argv[0] = 'checker.py'\n"
            f"runpy.run_path({str(checker)!r}, run_name='__main__')\n"))
        return go

    def python_command(self, argv: list[str]) -> list[str]:
        """`argv` with the printer's Python as /usr/bin/python3 and the root taken off the paths."""
        root = str(self.printer.root)
        python = argv[0]
        if python in (sys.executable, root + "/usr/bin/python3"):
            python = "/usr/bin/python3"
        return [python, *(item.replace(root, "") for item in argv[1:])]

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

    def fluidd_time_format(self, value: str | None = None) -> dict:
        """Fluidd's time format in the fake Moonraker's database (`uiSettings.general.timeFormat` in `fluidd`), as the
        status service reads, writes, and deletes it; `value` None is no value. Returns the store, whose `value` the
        test reads and changes."""
        store = {"value": value}
        missing = (404, {"error": {"code": 404, "message": "Key 'uiSettings.general.timeFormat' in namespace 'fluidd' "
                                                         "not found"}})

        def item(value):
            return {"result": {"namespace": "fluidd", "key": "uiSettings.general.timeFormat", "value": value}}

        def post(body: bytes):
            store["value"] = json.loads(body)["value"]
            return item(store["value"])

        def delete(_body: bytes):
            if store["value"] is None:
                return missing
            value, store["value"] = store["value"], None
            return item(value)

        self.moonraker.routes.update({
            "GET /server/database/item": lambda _body: missing if store["value"] is None else item(store["value"]),
            "POST /server/database/item": post,
            "DELETE /server/database/item": delete,
        })
        return store

    def get(self, path: str = "/api/status") -> tuple[int, dict]:
        status, _, data = self.call("GET", path)
        return status, json.loads(data)

    def status(self) -> dict:
        status, body = self.get()
        self.assertEqual(status, 200)
        return body

    def post(self, path: str, body: dict | None = None, *, headers: dict | None = None, raw: bytes | None = None,
             timeout: float = 30) -> tuple[int, dict]:
        data = raw if raw is not None else json.dumps(body if body is not None else {}).encode()
        status, _, answer = self.call("POST", path, body=data, headers=headers if headers is not None else POST_HEADERS,
                                      timeout=timeout)
        return status, json.loads(answer)

    def codes(self, blocked: list[dict]) -> list[str]:
        return [item["code"] for item in blocked]

    def wait_until(self, condition, message: str, timeout: float = WAIT):
        deadline = time.monotonic() + timeout
        while True:
            value = condition()
            if value:
                return value
            if time.monotonic() > deadline:
                raise AssertionError(f"{message} not within {timeout} s")
            time.sleep(0.02)

    # ---- Files ----

    def write_json(self, printer_path: str, value) -> Path:
        return self.printer.write(printer_path, json.dumps(value))

    def read_json(self, printer_path: str):
        return json.loads(self.printer.read(printer_path))

    def exists(self, printer_path: str) -> bool:
        return self.printer.path(printer_path).exists()

    def installed(self, version: str = "26.11.11.3") -> None:
        """The macros an install leaves in Klipper's config, which carry the installed release."""
        self.printer.write(GLOBALS, f'[gcode_macro _vo_globals]\nvariable_package_version: "{version}"\n')
