"""vo-status says which Klipper runs, QIDI's or Valve Oil's, and switches between them for Valve Oil UI and for Klipper's
own VO_KLIPPER command (installer/klipper/extras/klipper_switch.py), restarting Klipper through Moonraker a moment after
it answers. It reads the printer's state from Klipper's API socket when Moonraker doesn't answer (issue #489). These
run the service against a temporary printer, a fake Moonraker, a fake Klipper socket, and a fake Klipper Python that
answers the launcher's --check."""
from __future__ import annotations

import json
import os
import threading
import time

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.interface.harness import for_each_implementation, port
from installer.tests.interface.status_printer import (
    FIRMWARE_RECORD,
    HOME,
    KLIPPER_CHOICE,
    KLIPPER_LAUNCHER,
    KLIPPER_PYTHON,
    KLIPPER_READY,
    KLIPPER_STATUS,
    KLIPPY_SOCKET,
    PRINTER_DATA,
    FakeKlipper,
    StatusCase,
)

INSTALLED = {"available": True, "unavailable_reason": None, "selected": "qidi", "would_run": "qidi", "reason": None,
             "version": "v0.14.0-vo1"}
BAD_CHOICE = 'Expected {"use": "valve_oil"} or {"use": "qidi"}, with an optional "source" of "ui" or "console".'


class Klipper(StatusCase):
    def klipper(self) -> dict:
        return self.status()["klipper"]

    def switch(self, body: dict) -> tuple[int, dict]:
        return self.post("/api/klipper", body)

    def checks(self) -> list[list[str]]:
        return self.printer.calls("klippy_python")

    def restarts(self) -> list[str]:
        return [body for method, path, body in self.moonraker.requests if path == "/machine/services/restart"]

    def test_the_klipper_block_and_the_switch(self) -> None:
        self.start()
        # Not installed: QIDI's runs, and Valve Oil's can't be chosen.
        state = self.klipper()
        self.assertEqual(state, {"available": False, "unavailable_reason": "not installed", "selected": "qidi",
                                 "running": "qidi", "fallback_reason": None, "version": None, "restart_error": None,
                                 "switch": {"to": "valve_oil", "allowed": False, "blocked_by": [
                                     {"code": "valve_oil_unavailable",
                                      "message": "Valve Oil's Klipper isn't available: not installed"}]}})
        self.assertEqual(self.switch({"use": "valve_oil"}), (409, {
            "error": "Klipper can't be switched now: Valve Oil's Klipper isn't available: not installed.",
            "blocked_by": state["switch"]["blocked_by"]}))
        self.assertEqual(self.checks(), [])
        for body in ({"use": "VALVE_OIL"}, {"use": "qidi", "now": True}, {"use": "qidi", "source": "web"}, {}):
            with self.subTest(body=body):
                self.assertEqual(self.switch(body), (400, {"error": BAD_CHOICE}))
        self.assertEqual(self.call("GET", "/api/klipper")[0], 405)
        self.assertFalse(self.exists(KLIPPER_CHOICE))

        # Installed. The launcher's check runs Klipper's Python, and is kept until a file it reads changes.
        self.printer.write(KLIPPER_LAUNCHER, "")
        self.printer.set_fake_state("klippy_python", {"check": INSTALLED})
        state = self.klipper()
        self.assertEqual((state["available"], state["version"], state["switch"]["allowed"]), (True, "v0.14.0-vo1", True))
        root = str(self.printer.root)
        self.assertEqual(self.checks(), [["klippy_python", "-I", "-S", f"{root}{KLIPPER_LAUNCHER}", "--check"]])
        self.klipper()
        self.assertEqual(len(self.checks()), 1)
        self.printer.path(f"{HOME}/vo-klipper").mkdir()
        self.klipper()
        self.assertEqual(len(self.checks()), 2)
        # The tree's marker lists its files; QIDI's compiled modules sit in its klippy folder.
        tree_file = self.printer.write(f"{HOME}/vo-klipper/klippy/extras/box_stepper.py", "")
        self.write_json(f"{HOME}/vo-klipper/.vo-klipper.json", {"schema": 1, "files": {
            "klippy/extras/box_stepper.py": {"size": 0, "mtime_ns": 0, "sha256": ""}}})
        module = self.printer.write(f"{HOME}/klipper/klippy/extras/box_detect.so", "")
        self.klipper()
        self.assertEqual(len(self.checks()), 3)
        # Once its 60 s run out, the check runs again only when something it reads has changed since its answer.
        time.sleep(3.2)
        self.klipper()
        self.assertEqual(len(self.checks()), 3)
        for changed in (tree_file, module):
            with self.subTest(changed=changed.name):
                count = len(self.checks())
                os.utime(changed, ns=(1, 1))
                self.wait_until(lambda: self.klipper() and len(self.checks()) == count + 1, "the check run again",
                                timeout=6)
        # A print, a kept firmware update, or a board's rescue waiting refuse the switch to Valve Oil's.
        self.moonraker.objects["print_stats"]["state"] = "printing"
        self.assertEqual(self.switch({"use": "valve_oil"}), (409, {
            "error": "Klipper can't be switched now: a print is running or paused.",
            "blocked_by": [{"code": "printing", "message": "a print is running or paused"}]}))
        self.moonraker.objects["print_stats"]["state"] = "standby"
        self.write_json(FIRMWARE_RECORD, {"schema": 1, "id": "kept", "state": "failed"})
        rescue = self.printer.write(f"{PRINTER_DATA}/.vo_mainboard_firmware_pending.json", "")
        self.assertEqual(self.codes(self.switch({"use": "valve_oil"})[1]["blocked_by"]),
                         ["firmware_update_pending", "recovery_required"])
        self.printer.path(FIRMWARE_RECORD).unlink()
        rescue.unlink()
        self.assertFalse(self.exists(KLIPPER_CHOICE))
        self.assertEqual(self.restarts(), [])

        # Chosen: the choice is written, the launcher's records of the last start go, and Klipper restarts a moment
        # after the answer. Until it has, which Klipper runs isn't known.
        self.write_json(KLIPPER_STATUS, {"selected": "qidi", "running": "qidi", "reason": None, "launch_id": "a"})
        self.printer.write(KLIPPER_READY, '{"launch_id": "a"}')
        restarted = threading.Event()

        def restart(body):
            restarted.wait(10)
            return {"result": "ok"}

        self.moonraker.routes["POST /machine/services/restart"] = restart
        status, body = self.switch({"use": "valve_oil"})
        self.assertEqual((status, list(body)), (202, ["klipper"]))
        self.assertEqual((body["klipper"]["selected"], body["klipper"]["running"], body["klipper"]["switch"]["to"]),
                         ("valve_oil", None, "qidi"))
        self.wait_until(self.restarts, "the restart")
        self.assertEqual(self.restarts(), ['{"service": "klipper"}'])
        self.assertIsNone(self.klipper()["running"])
        restarted.set()
        self.wait_until(lambda: self.klipper()["running"] == "qidi", "the restart answered")
        saved = self.read_json(KLIPPER_CHOICE)
        self.assertEqual(list(saved), ["changed_at", "source", "use"])
        self.assertEqual((saved["use"], saved["source"]), ("valve_oil", "ui"))
        self.assertEqual(self.printer.read(KLIPPER_CHOICE), json.dumps(saved, sort_keys=True) + "\n")
        self.assertEqual(oct(self.printer.path(KLIPPER_CHOICE).stat().st_mode & 0o777), "0o644")
        self.assertFalse(self.exists(KLIPPER_STATUS) or self.exists(KLIPPER_READY))
        self.assertEqual([name for name in os.listdir(self.printer.path(PRINTER_DATA)) if name.endswith(".tmp")], [])
        # The new Klipper came up ready, so no firmware restart.
        time.sleep(0.4)
        self.assertNotIn("/printer/firmware_restart", [path for _, path, _ in self.moonraker.requests])

        # It fell back: QIDI's runs, and the launcher's record says why.
        self.write_json(KLIPPER_STATUS, {"selected": "valve_oil", "running": "qidi", "launch_id": "b", "attempts": 2,
                                         "reason": "Valve Oil's Klipper didn't become ready", "version": "v0.14.0-vo0"})
        state = self.klipper()
        self.assertEqual((state["running"], state["fallback_reason"], state["switch"]["to"], state["version"]),
                         ("qidi", "Valve Oil's Klipper didn't become ready", "qidi", "v0.14.0-vo1"))
        self.assertIn("Klipper%3A%20QIDI%27s%20running%2C%20Valve%20Oil%27s%20selected%3B%20Valve%20Oil%27s%20Klipper%20"
                      "v0.14.0-vo1", self.status()["support"]["issue_url"])
        # Moonraker's Klipper path is the printer's, as the service's own paths are (moved under the test root).
        self.klippy["klipper_path"] = f"{root}{HOME}/vo-klipper"
        self.assertEqual((self.klipper()["running"], self.klipper()["fallback_reason"]), ("valve_oil", None))
        # With Klipper not connected to Moonraker, the launcher's record says which runs.
        del self.klippy["klipper_path"]
        self.assertEqual(self.klipper()["running"], "qidi")

        # Back to QIDI's from the console, with Klipper halted on an error, Valve Oil's gone, and an update waiting:
        # only a print or a running installer would stop it.
        self.klippy.update(state="error", state_message="mcu 'mcu': Unable to connect")
        self.moonraker.routes["GET /printer/objects/query"] = (503, {"error": {"code": 503, "message": "Klippy Error"}})
        self.printer.path(KLIPPER_LAUNCHER).unlink()
        self.write_json(FIRMWARE_RECORD, {"schema": 1, "id": "kept", "state": "failed"})
        self.moonraker.routes["POST /machine/services/restart"] = (500, {"error": {"message": "failed"}})
        status, body = self.switch({"use": "qidi", "source": "console"})
        self.assertEqual((status, body["klipper"]["selected"], body["klipper"]["restart_error"]), (202, "qidi", None))
        self.assertEqual(self.read_json(KLIPPER_CHOICE)["source"], "console")
        error = self.wait_until(lambda: self.klipper()["restart_error"], "the failed restart")
        self.assertEqual(error, "Moonraker didn't restart Klipper; restart Klipper to finish switching")
        # Moonraker doesn't answer: whether a print runs isn't known, so nothing switches.
        self.moonraker.drop = True
        self.assertEqual(self.switch({"use": "qidi"}), (409, {
            "error": "Klipper can't be switched now: Moonraker didn't answer, so whether a print is running isn't known.",
            "blocked_by": [{"code": "printer_state_unknown",
                            "message": "Moonraker didn't answer, so whether a print is running isn't known"}]}))

    def test_a_board_left_shut_down_gets_a_firmware_restart(self) -> None:
        self.start()
        for message, restarts in (("Can not update MCU 'mcu' config as it is shutdown\n...", 1),
                                  ("Option 'x' is not valid in section 'y'", 0)):
            with self.subTest(message=message):
                self.moonraker.requests.clear()
                self.klippy.update(state="error", state_message=message)
                self.assertEqual(self.switch({"use": "qidi"})[0], 202)
                self.wait_until(self.restarts, "the restart")
                time.sleep(0.6)
                self.assertEqual([path for _, path, _ in self.moonraker.requests].count("/printer/firmware_restart"),
                                 restarts)

    def test_klippers_vo_klipper_command_is_answered(self) -> None:
        # klipper_switch.py posts from Klipper's own thread, without a browser's Origin, and shows the answer's error.
        switch = load_source("klipper_switch_under_test", REPO_ROOT / "installer/klipper/extras/klipper_switch.py")
        switch.SWITCH_URL = switch.SWITCH_URL.replace(":7133/", f":{port(7133)}/")
        said = []

        class Reactor:
            def register_async_callback(self, callback):
                callback(0.0)

        class Gcode:
            def respond_info(self, message):
                said.append(message)

            def respond_raw(self, message):
                said.append(message)

        command = object.__new__(switch.KlipperSwitch)
        command.reactor, command.gcode, command.asking = Reactor(), Gcode(), "qidi"
        self.start()
        command._ask("valve_oil")
        self.assertEqual(said, ["!! Klipper wasn't switched: Klipper can't be switched now: Valve Oil's Klipper isn't "
                                "available: not installed."])
        command._ask("qidi")
        self.assertEqual(said[-1], "QIDI's Klipper chosen. Klipper restarts now.")
        self.assertEqual(self.read_json(KLIPPER_CHOICE)["source"], "console")
        self.wait_until(self.restarts, "the restart")

    # ---- Klipper's API socket, when Moonraker doesn't answer ----

    def test_klipper_answers_for_a_moonraker_that_does_not(self) -> None:
        self.start()
        self.moonraker.drop = True
        idle = {"print_stats": {"state": "standby"}, "virtual_sdcard": {"is_active": False},
                "webhooks": {"state": "ready"}, "heaters": {"available_heaters": ["extruder", "heater_bed"]},
                "extruder": {"target": 0.0}, "heater_bed": {"target": 0.0}}
        # No socket either: unknown.
        self.assertEqual(self.codes(self.status()["update_now"]["blocked_by"]), ["printer_state_unknown"])
        klipper_heaters = False
        for status, state, expected in (
            (idle, "ready", []),
            ({**idle, "print_stats": {"state": "paused"}}, "ready", ["printing"]),
            ({**idle, "heater_bed": {"target": 60.0}}, "ready", ["heaters_on"]),
            ({}, "error", ["klipper_not_ready"]),
        ):
            with self.subTest(status=status, state=state):
                klipper = FakeKlipper(self.printer.path(KLIPPY_SOCKET), status, state)
                try:
                    body = self.status()
                    self.assertEqual(self.codes(body["update_now"]["blocked_by"]), expected)
                    self.assertEqual(body["uninstall"]["allowed"], expected in ([], ["klipper_not_ready"]))
                    self.assertTrue(klipper.requests)
                    # The print state, with the heaters an earlier answer listed.
                    query = next(request for request in klipper.requests if request["method"] == "objects/query")
                    heaters = {"extruder": None, "heater_bed": None} if klipper_heaters else {}
                    self.assertEqual(query, {"id": 1, "method": "objects/query", "params": {"objects": {
                        "print_stats": None, "virtual_sdcard": None, "webhooks": None, "heaters": None, **heaters}}})
                    klipper_heaters = klipper_heaters or bool(status)
                finally:
                    klipper.close()
        # What Moonraker answers, even an error, stands.
        klipper = FakeKlipper(self.printer.path(KLIPPY_SOCKET), idle)
        self.addCleanup(klipper.close)
        self.moonraker.drop = False
        self.moonraker.routes["GET /printer/objects/query"] = (503, {"error": {"code": 503, "message": "Klippy Disconnected"}})
        self.assertEqual(self.codes(self.status()["update_now"]["blocked_by"]), ["printer_state_unknown"])
        self.assertEqual(klipper.requests, [])


class KlipperRestart(StatusCase):
    """The switch restarts Klipper a moment after it was allowed, without the installer lock that stops print starts;
    Klipper is asked again right before the restart, and a print or an unreadable state skips it. At full time, so the
    printer's state can change in the second before the restart."""

    time_scale = 1.0

    def test_a_print_started_after_the_switch_was_allowed_isnt_ended_by_its_restart(self) -> None:
        self.start()
        objects = self.moonraker.objects
        for name, change, reason in (
            ("starting", lambda: objects["virtual_sdcard"].update(is_active=True), "a print is running or paused"),
            ("paused", lambda: objects["pause_resume"].update(is_paused=True), "a print is running or paused"),
            ("unreadable", lambda: self.moonraker.routes.update({"GET /printer/objects/query": (503, {})}),
             "the print state can't be read"),
            ("idle", lambda: None, None),
            ("halted", lambda: self.klippy.update(state="error"), None),
        ):
            with self.subTest(case=name):
                self.moonraker.requests.clear()
                objects["virtual_sdcard"]["is_active"], objects["pause_resume"]["is_paused"] = False, False
                self.moonraker.routes.pop("GET /printer/objects/query", None)
                self.klippy["state"] = "ready"
                self.assertEqual(self.switch_now(), 202)
                change()
                time.sleep(1.6)
                posts = [path for method, path, _ in self.moonraker.requests if path == "/machine/services/restart"]
                self.assertEqual(bool(posts), reason is None)
                self.assertEqual(self.status()["klipper"]["restart_error"], reason and (
                    f"Klipper wasn't restarted because {reason}; restart Klipper once no print is running to finish "
                    "switching"))

    def switch_now(self) -> int:
        return self.post("/api/klipper", {"use": "qidi"})[0]


for_each_implementation("status", globals(), Klipper)
for_each_implementation("status", globals(), KlipperRestart)
