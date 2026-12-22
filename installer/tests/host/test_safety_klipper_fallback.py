from __future__ import annotations

import io
import json
import socket
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from installer.runtime import firmware_update, safety
from installer.runtime.errors import ActivePrintError, CommandRunningError, HeaterOnError, PrinterStateError

URL = "http://127.0.0.1:7125/printer/objects/query"


def moonraker_silent(url, timeout=0):
    # A Moonraker whose event loop is stalled accepts the connection and never answers (issue #489).
    raise socket.timeout("timed out")


def moonraker_refuses(url, timeout=0):
    raise urllib.error.HTTPError(url, 503, "Klippy Disconnected", {}, io.BytesIO())


class FakeKlipper:
    """Klipper's API socket: objects/query and info, each request JSON ended by 0x03."""

    def __init__(self, status: dict, state: str = "ready"):
        self.status, self.state, self.requests = status, state, []
        self.dir = tempfile.TemporaryDirectory(dir="/tmp")
        self.path = Path(self.dir.name) / "klippy.sock"
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(self.path))
        self.server.listen(4)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                buffer = b""
                while b"\x03" not in buffer:
                    data = conn.recv(4096)
                    if not data:
                        break
                    buffer += data
                if b"\x03" not in buffer:
                    continue
                request = json.loads(buffer.split(b"\x03", 1)[0])
                self.requests.append(request["method"])
                if request["method"] == "info":
                    result = {"state": self.state, "state_message": "Printer is ready" if self.state == "ready" else "Config error"}
                else:
                    result = {"eventtime": 1.0, "status": {name: self.status[name] for name in request["params"]["objects"] if name in self.status}}
                # Klipper's console output can come first on the same socket.
                conn.sendall(json.dumps({"params": {"response": "ok"}}).encode() + b"\x03"
                             + json.dumps({"id": request["id"], "result": result}).encode() + b"\x03")

    def close(self):
        # On Linux a listener closed while a thread waits in accept() keeps listening until that accept returns.
        # shutdown() wakes the accept.
        try:
            self.server.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.server.close()
        self.dir.cleanup()


def idle_status(state="standby", active=False, bed_target=0.0):
    return {
        "print_stats": {"state": state},
        "virtual_sdcard": {"is_active": active},
        "webhooks": {"state": "ready"},
        "heaters": {"available_heaters": ["heater_bed", "extruder"]},
        "heater_bed": {"target": bed_target},
        "extruder": {"target": 0.0},
    }


class KlipperFallbackTests(unittest.TestCase):
    def klipper(self, status, state="ready"):
        klipper = FakeKlipper(status, state)
        self.addCleanup(klipper.close)
        patcher = mock.patch.object(safety, "KLIPPER_API_SOCKET", klipper.path)
        patcher.start()
        self.addCleanup(patcher.stop)
        return klipper

    def test_a_stalled_moonraker_no_longer_blocks_the_idle_check(self):
        klipper = self.klipper(idle_status())
        self.assertEqual(safety.ensure_printer_idle(URL, urlopen=moonraker_silent, allow_halted=True), "standby")
        self.assertIn("objects/query", klipper.requests)

    def test_klipper_s_own_answer_still_refuses_prints_and_heating(self):
        self.klipper(idle_status(state="printing"))
        with self.assertRaises(ActivePrintError):
            safety.ensure_printer_idle(URL, urlopen=moonraker_silent)
        self.klipper(idle_status(bed_target=60.0))
        with self.assertRaises(HeaterOnError):
            safety.ensure_printer_idle(URL, urlopen=moonraker_silent)

    def test_a_calibration_counts_as_busy(self):
        """A user's printer updated in the middle of a phase correction calibration, which runs with no print and every
        heater off."""
        for name, status in (("idle_timeout", {"state": "Printing"}), ("manual_probe", {"is_active": True}),
                             ("bed_screws", {"is_active": True})):
            with self.subTest(object=name):
                self.klipper({**idle_status(), name: status})
                with self.assertRaises(CommandRunningError):
                    safety.ensure_printer_idle(URL, urlopen=moonraker_silent)
                blockers = firmware_update.printer_blockers(SimpleNamespace(moonraker_url=URL), urlopen=moonraker_silent)
                self.assertEqual([blocker.code for blocker in blockers], ["klipper_busy"])
        self.klipper({**idle_status(), "idle_timeout": {"state": "Ready"}, "manual_probe": {"is_active": False},
                      "bed_screws": {"is_active": False}})
        self.assertEqual(safety.ensure_printer_idle(URL, urlopen=moonraker_silent), "standby")

    def test_a_move_that_ends_within_the_wait_is_waited_out(self):
        klipper = self.klipper({**idle_status(), "idle_timeout": {"state": "Printing"}})

        def sleep(_seconds):
            klipper.status["idle_timeout"]["state"] = "Ready"

        with mock.patch.object(safety.time, "sleep", side_effect=sleep) as slept:
            self.assertEqual(safety.ensure_printer_idle(URL, urlopen=moonraker_silent, wait_seconds=60.0), "standby")
        slept.assert_called_once()

    def test_a_halted_klipper_answers_for_the_operations_that_repair_it(self):
        self.klipper({}, state="error")
        self.assertEqual(safety.ensure_printer_idle(URL, urlopen=moonraker_silent, allow_halted=True), "error")

    def test_no_answer_from_either_stays_unknown(self):
        with mock.patch.object(safety, "KLIPPER_API_SOCKET", Path("/tmp/vo-no-such-klippy.sock")):
            with self.assertRaises(PrinterStateError):
                safety.ensure_printer_idle(URL, urlopen=moonraker_silent, allow_halted=True)

    def test_what_moonraker_answers_stands_and_other_reads_keep_moonraker_only(self):
        klipper = self.klipper(idle_status())
        with self.assertRaises(PrinterStateError):
            safety.ensure_printer_idle(URL, urlopen=moonraker_refuses, allow_halted=True)
        with self.assertRaises(PrinterStateError):
            safety.query_printer_state(URL, urlopen=moonraker_silent)
        with self.assertRaises(PrinterStateError):
            safety.klipper_state(URL, urlopen=moonraker_silent)
        self.assertEqual(klipper.requests, [])


if __name__ == "__main__":
    unittest.main()
