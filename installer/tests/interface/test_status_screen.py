"""vo-status says which app owns the touchscreen, QIDI's or the VO screen, and switches it by running the installed
bundle's touchscreen switch as a job, one at a time and never during a print, so Valve Oil UI and the VO screen can
offer the switch and say why it can't happen now."""
from __future__ import annotations

import json
import os
import signal

from installer.runtime import touchscreen, vo_screen_service, vo_services
from installer.tests.interface.harness import for_each_implementation
from installer.tests.interface.status_printer import BOOTSTRAP, PRINTER_DATA, STATE_DIR, SYSTEMD_RUN, StatusCase

CHOICE = f"{PRINTER_DATA}/{touchscreen.CHOICE_FILE}"
JOB = f"{STATE_DIR}/job.json"
UNITS = {"valve_oil": "vo-screen.service", "qidi": "qidi-client.service"}


class Screen(StatusCase):
    def run_app(self, app: str | None, state: str = "active") -> None:
        """The touchscreen app systemd says runs, through systemctl as the service asks it."""
        self.printer.set_fake_state("systemctl", {"units": {
            unit: state if name == app else "inactive" for name, unit in UNITS.items()}})

    def screen(self) -> dict:
        return self.wait_until(lambda: self.status()["screen"], "the status")

    def settle(self, running: str | None) -> dict:
        """The screen block once the service has read the app running again (it keeps it a moment)."""
        return self.wait_until(lambda: (screen := self.status()["screen"])["running"] == running and screen,
                               f"{running} running")

    def test_the_switch_runs_as_a_job_once_nothing_needs_the_screen_as_it_is(self) -> None:
        # Kept QIDI's app at install; the VO screen's unit isn't in place yet.
        self.write_json(CHOICE, {"use": "qidi", "source": "install"})
        self.run_app("qidi")
        self.start()
        state = self.settle("qidi")
        self.assertEqual((state["selected"], state["installed"], state["fallback"]), ("qidi", False, None))
        self.assertEqual((state["switch"]["to"], self.codes(state["switch"]["blocked_by"])),
                         ("valve_oil", ["vo_screen_unavailable"]))
        self.printer.write(vo_screen_service.UNIT_FILE, vo_screen_service.UNIT_CONTENT)
        self.assertFalse(self.status()["screen"]["installed"], "not without the program it runs")
        self.printer.write(vo_services.PROGRAM_FILE, "program\n")
        self.assertTrue(self.status()["screen"]["installed"])
        # A print running, paused, or starting refuses it; a heater that is on doesn't.
        self.moonraker.objects["print_stats"]["state"] = "printing"
        status, body = self.post("/api/screen", {"use": "valve_oil"})
        self.assertEqual((status, self.codes(body["blocked_by"])), (409, ["printing"]))
        self.assertTrue(body["error"].startswith("The touchscreen app can't be switched now: "))
        self.moonraker.objects["print_stats"]["state"] = "standby"
        self.moonraker.objects["extruder"]["target"] = 200.0
        self.assertTrue(self.status()["screen"]["switch"]["allowed"])
        for bad in ({"use": "fluidd"}, {"use": "qidi", "source": "fluidd"}, {"use": "qidi", "now": True}, {}):
            self.assertEqual(self.post("/api/screen", bad)[0], 400, bad)
        self.assertEqual(self.post("/api/screen", {"use": "qidi"}, headers={"X-Valve-Oil": "x"})[0], 403)
        self.assertEqual(self.printer.calls("systemd-run"), [])
        # Through systemd-run as root, the installed bundle's switch, with the app and who asked for it.
        self.printer.set_fake_state("bootstrap", {"hold": True, "output": ["Switching to the VO screen..."]})
        status, body = self.post("/api/screen", {"use": "valve_oil", "source": "screen"})
        self.assertEqual((status, body["job"]["kind"], body["job"]["state"]), (202, "screen", "running"))
        [call] = self.wait_until(lambda: self.printer.calls("systemd-run"), "the job's systemd-run")
        self.assertEqual(self.python_command(call[len(SYSTEMD_RUN) + 3:]),
                         ["/usr/bin/python3", "-I", "-S", BOOTSTRAP, "screen", "--plain", "--use", "valve_oil",
                          "--source", "screen"])
        # One run at a time.
        self.wait_until(self.runs, "the run")
        self.assertEqual(self.codes(self.status()["screen"]["switch"]["blocked_by"]), ["run_in_progress"])
        self.assertEqual(self.post("/api/update-now")[0], 409)
        os.killpg(self.read_json(JOB)["pid"], signal.SIGKILL)
        job = self.wait_until(lambda: (job := self.status()["job"])["state"] != "running" and job, "the job ending")
        self.assertEqual((job["kind"], job["state"], job["message"]),
                         ("screen", "failed", "The touchscreen switch stopped before it finished."))

    def test_a_vo_screen_that_fell_back_is_offered_again(self) -> None:
        # The VO screen chosen kept failing: QIDI's app has the screen, and the switch offers the VO screen again.
        self.printer.write(vo_screen_service.UNIT_FILE, vo_screen_service.UNIT_CONTENT)
        self.printer.write(vo_services.PROGRAM_FILE, "program\n")
        self.write_json(touchscreen.FALLBACK_FILE, {"reason": "unsupported_panel", "result": "exit-code",
                                                    "error": "the panel is 480x272", "at": "2026-12-06T01:00:00Z"})
        self.run_app("qidi")
        self.start()
        state = self.settle("qidi")
        self.assertEqual((state["selected"], state["fallback"], state["switch"]["to"], state["switch"]["allowed"]),
                         ("valve_oil", {"reason": "unsupported_panel", "error": "the panel is 480x272",
                                        "at": "2026-12-06T01:00:00Z"}, "valve_oil", True))
        # On the VO screen, the switch offers QIDI's app, and the fallback of an earlier choice isn't reported.
        self.printer.path(touchscreen.FALLBACK_FILE).unlink()
        self.run_app("valve_oil")
        state = self.settle("valve_oil")
        self.assertEqual((state["fallback"], state["switch"]["to"]), (None, "qidi"))
        # A unit waiting to restart counts as running.
        self.run_app("qidi", "activating")
        self.assertEqual(self.settle("qidi")["switch"]["to"], "valve_oil")
        # Nothing running and a choice that can't be read: the VO screen is the choice, QIDI's app is offered.
        self.printer.write(CHOICE, "{not json")
        self.run_app(None)
        state = self.settle(None)
        self.assertEqual((state["selected"], state["switch"]["to"]), ("valve_oil", "qidi"))
        self.assertEqual(json.loads(json.dumps(state))["running"], None)


class ScreenUnits(StatusCase):
    # At full time, so the states read once are still kept when the status reaches the screen's block.
    time_scale = 1.0

    def test_one_systemctl_answers_for_every_unit_a_status_reports(self) -> None:
        # The update check's service and both touchscreen apps, read together, and kept a few seconds.
        self.printer.write(vo_screen_service.UNIT_FILE, vo_screen_service.UNIT_CONTENT)
        self.printer.write("/etc/systemd/system/vo-auto-update.timer", "")
        self.printer.set_fake_state("systemctl", {"units": {"vo-auto-update.service": "activating",
                                                            "vo-screen.service": "active"}})
        self.start()
        body = self.status()
        self.assertEqual((body["check"]["running"], body["screen"]["running"]), (True, "valve_oil"))
        self.assertEqual(self.printer.calls("systemctl"), [[
            "systemctl", "show", "--property=ActiveState", "--value", "vo-auto-update.service", "vo-screen.service",
            "qidi-client.service"]])
        self.assertFalse([call for call in self.printer.calls("busctl") if "ActiveState" in call])


for_each_implementation("status", globals(), Screen)
for_each_implementation("status", globals(), ScreenUnits)
