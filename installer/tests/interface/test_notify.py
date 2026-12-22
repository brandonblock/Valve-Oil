"""vo-services notify: destinations are set up over its API and messages about the printer go out through Apprise
(openspec/specs/valve-oil-system, "The printer sends notifications"). A stand-in for the printer's Python records what
the service hands `installer/system/vo_notify.py` and answers as it does; test_vo_notify.py covers that script."""
from __future__ import annotations

import http.client
import json
import stat
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from installer.tests.interface.harness import WAIT, FakeMoonraker, Printer, Service, for_each_implementation, port

DESTINATIONS = "/home/qidi/printer_data/valve_oil/notifications.json"
CACHE = "/home/qidi/.cache/valve-oil/notify"
SECRET = "very-secret-topic"
POST_HEADERS = {"Content-Type": "application/json", "X-Valve-Oil": "notify"}
# Answers `check` by the address and `send` with the failures the test asked for, and keeps each run.
HELPER = """#!{python}
import json, pathlib, sys
fake = pathlib.Path({fake!r})
script, wheels, cache, job = sys.argv[2:]
given = json.load(sys.stdin) if job != "services" else None
if job == "send":
    for message in given["messages"]:
        message["photo"] = message["photo"] and pathlib.Path(message["photo"]).read_bytes().hex()
with open(fake / "apprise.jsonl", "a") as runs:
    runs.write(json.dumps([job, given]) + "\\n")
(pathlib.Path(cache) / "apprise-1").mkdir(parents=True, exist_ok=True)
if job == "services":
    answer = {{"services": [{{"id": "ntfys", "name": "ntfy"}}]}}
elif job == "check":
    known = given["url"].startswith("ntfys://")
    answer = {{"ok": True, "service": "ntfy", "photo": True, "address": "ntfys://v...c"}} if known else \\
        {{"ok": False, "error": "Apprise doesn't recognize this address."}}
else:
    failing = fake / "failing"
    fails = int(failing.read_text()) if failing.exists() else 0
    failing.write_text(str(max(0, fails - 1)))
    answer = {{"results": [{{"id": m["id"], "ok": not fails, "error": "No route to host" if fails else None}}
                         for m in given["messages"]]}}
print(json.dumps(answer))
"""


class NotifyCase:
    def setUp(self) -> None:
        self.printer = Printer(time_scale=0.05)
        self.addCleanup(self.printer.remove)
        python = self.printer.write("/usr/bin/python3", HELPER.format(python=sys.executable,
                                                                      fake=str(self.printer.fake_dir)))
        python.chmod(0o755)
        self.status = {"webhooks": {"state": "ready", "state_message": "Printer is ready"},
                       "print_stats": {"state": "standby", "filename": "", "message": ""},
                       "vo_load_alert": {"pause": None}, "vo_step_loss_monitor": {"cancellation": None}}
        self.moonraker = FakeMoonraker(
            self.printer,
            objects={"print_stats": {"state": "complete", "total_duration": 4980.0}},
            methods={"printer.objects.subscribe": lambda _params: {"eventtime": 1.0, "status": self.status}})
        self.addCleanup(self.moonraker.close)
        self.service = Service(self.implementation, self.printer)
        self.addCleanup(self.service.stop)

    # ---- The service ----

    def call(self, method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
        connection = http.client.HTTPConnection("127.0.0.1", port(7136), timeout=WAIT)
        try:
            connection.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers or {})
            answer = connection.getresponse()
            return answer.status, json.loads(answer.read())
        finally:
            connection.close()

    def post(self, path: str, body: dict) -> tuple[int, dict]:
        return self.call("POST", path, body, POST_HEADERS)

    def start(self) -> None:
        self.service.start()
        self.until(self.listening, "the service listening")

    def listening(self) -> bool:
        try:
            return self.call("GET", "/api/destinations")[0] == 200
        except OSError:
            return False

    def until(self, condition, what: str):
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            value = condition()
            if value:
                return value
            time.sleep(0.02)
        raise AssertionError(f"{what} not within {WAIT} s")

    def add(self, **more) -> int:
        """Set up a destination and wait until the service follows the printer."""
        followed = len(self.moonraker.called("printer.objects.subscribe"))
        status, answer = self.post("/api/save", {"id": None, "name": "Phone", "url": f"ntfys://{SECRET}",
                                                 "events": ["attention", "finished", "failed"], "photo": False, **more})
        self.assertEqual(status, 200, answer)
        if not followed:
            self.moonraker.wait_for("printer.objects.subscribe")
        return answer["id"]

    def runs(self, job: str) -> list:
        try:
            lines = (self.printer.fake_dir / "apprise.jsonl").read_text().splitlines()
        except FileNotFoundError:
            return []
        return [given for name, given in map(json.loads, lines) if name == job]

    def messages(self) -> list[dict]:
        return [message for run in self.runs("send") for message in run["messages"]]

    def sent(self, count: int) -> list[dict]:
        return self.until(lambda: len(self.messages()) >= count and self.messages(), f"{count} messages")

    # ---- Setting up ----

    def test_a_destination_is_kept_privately_and_shown_without_its_secrets(self) -> None:
        self.start()
        destination = self.add()
        status, answer = self.call("GET", "/api/destinations")
        self.assertEqual(status, 200)
        self.assertNotIn(SECRET, json.dumps(answer))
        self.assertEqual(answer["destinations"], [{
            "id": destination, "name": "Phone", "service": "ntfy", "takes_photo": True, "address": "ntfys://v...c",
            "events": ["attention", "finished", "failed"], "photo": False, "last": None}])
        self.assertEqual(stat.S_IMODE(self.printer.path(DESTINATIONS).stat().st_mode), 0o600)

        # An edit without an address keeps it, and it survives a restart.
        self.assertEqual(self.post("/api/save", {"id": destination, "name": "My phone", "url": None,
                                                 "events": ["finished"], "photo": True})[0], 200)
        self.assertEqual(len(self.runs("check")), 1)
        self.service.stop()
        self.start()
        self.assertEqual(self.post("/api/test", {"id": destination})[0], 200)
        [message] = self.messages()
        self.assertEqual(message["url"], f"ntfys://{SECRET}")
        self.assertEqual(message["title"], "Test notification")

    def test_what_cant_be_saved_is_refused(self) -> None:
        self.start()
        new = {"id": None, "name": "Phone", "url": f"ntfys://{SECRET}", "events": ["finished"], "photo": False}
        for change, status in (({"url": "nonsense"}, 400), ({"url": None}, 400), ({"name": " "}, 400),
                               ({"name": "x" * 61}, 400), ({"events": ["layer"]}, 400), ({"id": 9}, 404),
                               ({"url": "ntfys://" + "x" * 2048}, 400)):
            self.assertEqual(self.post("/api/save", {**new, **change})[0], status, change)
        self.assertEqual(self.call("POST", "/api/save", new, {"Content-Type": "application/json"})[0], 403)
        self.assertEqual(self.post("/api/test", {"id": 1})[0], 404)
        self.assertFalse(self.printer.path(DESTINATIONS).exists())
        for index in range(10):
            self.assertEqual(self.post("/api/save", {**new, "name": f"Phone {index}"})[0], 200)
        self.assertEqual(self.post("/api/save", new)[0], 400)

    def test_nothing_is_followed_or_kept_without_a_destination(self) -> None:
        self.start()
        self.assertEqual(self.call("GET", "/api/services")[1], {"services": [{"id": "ntfys", "name": "ntfy"}]})
        time.sleep(0.3)
        self.assertEqual(self.moonraker.connected(), [])
        destination = self.add()
        self.until(self.printer.path(f"{CACHE}/seen.json").exists, "what was told being kept")
        self.assertEqual(self.post("/api/delete", {"id": destination})[0], 200)
        self.until(lambda: not self.moonraker.connected(), "Moonraker's connection closing")
        self.until(lambda: list(self.printer.path(CACHE).iterdir()) == [], "the cache emptying")

    def test_a_failed_test_says_why(self) -> None:
        (self.printer.fake_dir / "failing").write_text("1")
        self.start()
        destination = self.add()
        self.assertEqual(self.post("/api/test", {"id": destination}), (502, {"error": "No route to host"}))
        [shown] = self.call("GET", "/api/destinations")[1]["destinations"]
        self.assertEqual(shown["last"]["error"], "No route to host")

    # ---- Messages ----

    def test_a_finished_print_is_told_once_in_the_printers_words(self) -> None:
        self.moonraker.routes["GET /server/database/item"] = lambda _body: {
            "result": {"value": "fr" if "vo_screen.language" in self.moonraker.requests[-1][1] else "Garage Max"}}
        self.start()
        self.add()
        self.moonraker.status_update({"print_stats": {"state": "printing", "filename": "parts/cube.gcode"}})
        self.moonraker.status_update({"print_stats": {"state": "complete"}})
        [message] = self.sent(1)
        self.assertEqual(message["title"], "Garage Max · Impression terminée")
        self.assertEqual(message["body"], "cube\n1 h 23")
        self.assertEqual(message["kind"], "success")
        # A restart of the service and of Moonraker's connection repeat nothing.
        self.status["print_stats"] = {"state": "complete", "filename": "parts/cube.gcode", "message": ""}
        self.moonraker.disconnect()
        self.moonraker.wait_for("printer.objects.subscribe", 2)
        self.service.stop()
        self.start()
        self.moonraker.wait_for("printer.objects.subscribe", 3)
        time.sleep(0.5)
        self.assertEqual(len(self.messages()), 1)

    def test_only_the_events_a_destination_picked_reach_it(self) -> None:
        self.start()
        self.add(name="All", url="ntfys://all-of-them", events=["started", "cancelled"])
        self.add(name="End", url="ntfys://only-the-end", events=["cancelled"])
        self.moonraker.status_update({"print_stats": {"state": "printing", "filename": "cube.gcode"}})
        self.assertEqual([message["url"] for message in self.sent(1)], ["ntfys://all-of-them"])
        self.moonraker.status_update({"print_stats": {"state": "cancelled"}})
        self.assertEqual(sorted(message["url"] for message in self.sent(3)[1:]),
                         ["ntfys://all-of-them", "ntfys://only-the-end"])

    def test_a_print_lost_to_a_power_cut_is_told_when_klipper_is_back(self) -> None:
        self.start()
        self.add()
        self.moonraker.status_update({"print_stats": {"state": "printing", "filename": "cube.gcode"}})
        seen = self.printer.path(f"{CACHE}/seen.json")
        self.until(lambda: seen.exists() and "cube.gcode" in seen.read_text(), "the print being kept")
        self.service.stop()
        self.start()
        [message] = self.sent(1)
        self.assertEqual(message["title"], "Print failed")
        self.assertIn("restarted before it finished", message["body"])

    def test_a_klipper_stop_during_a_print_is_told_with_its_reason(self) -> None:
        self.start()
        self.add()
        self.moonraker.status_update({"print_stats": {"state": "printing", "filename": "cube.gcode"}})
        self.moonraker.status_update({"webhooks": {"state": "shutdown", "state_message": "Timer too close\nMore"}})
        self.moonraker.notify("notify_klippy_shutdown")
        [message] = self.sent(1)
        self.assertEqual((message["title"], message["body"], message["kind"]),
                         ("Klipper stopped", "cube\nTimer too close", "failure"))

    def test_a_failed_message_is_tried_again_without_its_photo(self) -> None:
        picture = b"\xff\xd8picture"

        class Camera(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                pass

            def do_GET(self) -> None:
                self.send_response(200 if self.path == "/snapshot" else 404)
                self.send_header("Content-Length", str(len(picture)))
                self.end_headers()
                self.wfile.write(picture)

        camera = ThreadingHTTPServer(("127.0.0.1", port(8080)), Camera)
        self.addCleanup(camera.server_close)
        self.addCleanup(camera.shutdown)
        threading.Thread(target=camera.serve_forever, daemon=True).start()
        (self.printer.fake_dir / "failing").write_text("1")
        self.start()
        self.add(photo=True)
        self.moonraker.status_update({"print_stats": {"state": "printing", "filename": "cube.gcode"}})
        self.moonraker.status_update({"print_stats": {"state": "complete"}})
        first, second = self.sent(2)
        self.assertEqual(first["photo"], picture.hex())
        self.assertIsNone(second["photo"])
        self.assertEqual(first["title"], second["title"])
        self.assertFalse(self.printer.path(f"{CACHE}/photo.jpg").exists())
        self.until(lambda: self.call("GET", "/api/destinations")[1]["destinations"][0]["last"]["error"] is None,
                   "the last message going out")

    def test_a_pause_message_is_dropped_once_the_print_goes_on(self) -> None:
        (self.printer.fake_dir / "failing").write_text("9")
        self.start()
        self.add()
        self.moonraker.status_update({"print_stats": {"state": "printing", "filename": "cube.gcode"}})
        self.moonraker.status_update({"print_stats": {"state": "paused"}, "vo_load_alert": {
            "pause": {"reason": "tangled", "step": "", "since": 100.0}}})
        self.assertEqual(self.sent(1)[0]["title"], "The spool is tangled")
        self.moonraker.status_update({"print_stats": {"state": "printing"}, "vo_load_alert": {"pause": None}})
        time.sleep(1.5)  # past the first retry, 15 s on the printer
        self.assertEqual(len(self.messages()), 1)


for_each_implementation("notify", globals(), NotifyCase)

if __name__ == "__main__":
    unittest.main()
