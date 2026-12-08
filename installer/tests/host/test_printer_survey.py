"""The printer survey (scripts/printer_survey/survey_printer.py) run with an owner: what it collects, the tracer it
adds to Klipper and always takes out again, the steps it walks the owner through, and going on after it stops."""
from __future__ import annotations

import io
import json
import subprocess
import tarfile
import unittest
from pathlib import Path
from unittest.mock import patch

from installer.runtime import board_firmware
from installer.tests.helpers import temp_path
from scripts.printer_survey import survey_printer as survey

GLOB_PRINTER_CFG = "[include klipper-macros-qd/*.cfg]\n[include box.cfg]\n[printer]\nkinematics: corexy\n"
PLAIN_PRINTER_CFG = "[include box.cfg]\n[printer]\nkinematics: corexy\n"
BOX_CFG = "[mcu mcu_box1]\nserial: /dev/serial/by-id/usb-Klipper_stm32f401xc_box1-if00\n"


class FakeMoonraker:
    """Klipper behind Moonraker. The tracer loads when its module and config file are in place. For a while after a
    restart Moonraker still answers for the old process, ready and without the tracer, as on a Smart 5."""

    def __init__(self, home: Path, *, tracer_loads=True, klipper_path=None):
        self.home = home
        self.klipper_path = klipper_path or home / "klipper"
        self.tracer_loads = tracer_loads
        self.klipper = "ready"
        self.print_state = "standby"
        self.filename = ""
        self.restarts = 0
        self.targets = {"extruder": 0., "heater_bed": 0.}
        self.pid = 100
        self.stale = 0
        self.loaded = False

    def tracer_in_place(self):
        module = self.klipper_path / "klippy/extras/vo_survey_trace.py"
        return module.is_file() and any((self.home / "printer_data/config").rglob(survey.TRACE_CFG))

    def objects(self):
        names = ["print_stats", "extruder", "heater_bed", "webhooks", "save_variables"]
        if self.loaded:
            names.append(survey.TRACE_NAME)
        return names

    def status(self, name):
        if name == "print_stats":
            return {"state": self.print_state, "filename": self.filename}
        if name in self.targets:
            return {"target": self.targets[name], "temperature": 25.}
        if name == survey.TRACE_NAME and self.loaded:
            return {"ready": True, "log_bytes": 100, "log_full": False}
        return {}

    def get(self, path):
        if path == "/printer/objects/list":
            return {"objects": self.objects()}
        if path == "/printer/info":
            pid = self.pid
            if self.stale:
                self.stale -= 1
                pid -= 1
                if not self.stale:
                    self.loaded = self.tracer_loads and self.tracer_in_place()
            return {"state": self.klipper, "klipper_path": str(self.klipper_path), "process_id": pid}
        return {"path": path}

    def post(self, path, body=None):
        if path == "/printer/objects/query":
            return {"status": {name: self.status(name) for name in body["objects"]}}
        if path.startswith("/machine/services/restart"):
            self.restarts += 1
            self.pid += 1
            self.stale = 3
            if self.tracer_in_place():
                log = self.home / "printer_data/logs" / survey.TRACE_LOG
                with log.open("a") as handle:
                    handle.write("---- klippy start\n")
        return {}

    def state(self):
        return self.klipper

    def query(self, names):
        return self.post("/printer/objects/query", {"objects": {name: None for name in names}})["status"]


class FakeConsole:
    """The owner: each wait takes the next scripted answer, "next" or "skip", or an action on the printer, after
    which the step's watch decides."""

    def __init__(self, script):
        self.script = list(script)
        self.said = []
        self.out = io.StringIO()
        self.stream = io.StringIO()

    def say(self, text=""):
        self.said.append(text)

    def wait(self, watch=None):
        action = self.script.pop(0)
        if callable(action):
            action()
            if watch is not None:
                result = watch()
                if result:
                    return result
            return "next"
        if watch is not None:
            result = watch()
            if result:
                return result
        return action


def make_home(*, printer_cfg=GLOB_PRINTER_CFG, box=True) -> Path:
    home = temp_path("vo-survey-")
    config = home / "printer_data/config"
    (config / "klipper-macros-qd").mkdir(parents=True)
    (config / "printer.cfg").write_text(printer_cfg, encoding="utf-8")
    (config / "box.cfg").write_text(BOX_CFG if box else "# No Box Config\n", encoding="utf-8")
    (config / "klipper-macros-qd/gcode_macro.cfg").write_text("[gcode_macro PRINT_START]\ngcode:\n", encoding="utf-8")
    extras = home / "klipper/klippy/extras"
    extras.mkdir(parents=True)
    (extras / "box_extras.py").write_text("# QIDI\n", encoding="utf-8")
    (home / "printer_data/logs").mkdir(parents=True)
    (home / "printer_data/logs/klippy.log").write_text("Start printer\n", encoding="utf-8")
    (home / "printer_data/gcodes").mkdir(parents=True)
    (home / "update").mkdir()
    (home / "update/firmware_manifest.json").write_text('{"SOC": {"version": "01.01.03.04"}}', encoding="utf-8")
    return home


def run(argv, **kwargs):
    return subprocess.CompletedProcess(argv, 0, "output of %s\n" % argv[0], "")


class Owner:
    """What the owner does on the touchscreen, as actions on the fake printer."""

    def __init__(self, moonraker, home):
        self.moonraker, self.home = moonraker, home

    def start(self, name="two.gcode"):
        def action():
            (self.home / "printer_data/gcodes" / name).write_text("G1 X1\n", encoding="utf-8")
            self.moonraker.print_state, self.moonraker.filename = "printing", name
        return action

    def end(self, state):
        def action():
            self.moonraker.print_state = state
        return action

    def interrupt(self, exception, *, printing=False):
        def action():
            if printing:
                self.moonraker.print_state = "printing"
            raise exception
        return action

    def save_config(self):
        """A SAVE_CONFIG during the survey, which rewrites printer.cfg."""
        def action():
            printer_cfg = self.home / "printer_data/config/printer.cfg"
            printer_cfg.write_text(printer_cfg.read_text() + "#*# <---- SAVE_CONFIG ---->\n#*# [probe]\n#*# z = 1\n")
        return action


def box_script(owner):
    return ["next",  # start
            "next", "next", "next", "next", "skip",  # home, load, jog, unload, eject
            owner.start(), "next", "next", owner.end("complete"),  # print: start, pause, runout, end
            owner.start(), owner.end("cancelled")]  # cancelled print


class PrinterSurveyTests(unittest.TestCase):
    def setUp(self):
        self.reads = []

        def read_session(paths, reporter, boards, **kwargs):
            self.reads.append([name for name, _, _ in boards])
            reads = {}
            for name, kind, _ in boards:
                root = paths.printer_data_root / {"thr": ".vo_thr_firmware_backups",
                                                  "mcu": ".vo_mainboard_firmware_backups"}.get(
                    kind, ".vo_box_firmware_backups")
                session = root / ("%s-new" % name) / "before"
                session.mkdir(parents=True)
                (session / "bootloader.bin").write_bytes(b"\x00" * 16)
                report = {"bootloader_sha256": "ab" * 32, "version": "1", "serial": "not shareable"}
                reads[name] = (session / "report.json", report, None)
            return reads

        for patcher in (patch.object(board_firmware, "read_session", read_session),
                        patch.object(board_firmware, "usb_path_for_serial", return_value=None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def survey(self, home, moonraker, script, argv=()):
        console = FakeConsole(script)
        status = survey.main(list(argv), home=home, moonraker=moonraker, console=console, run=run,
                             sleep=lambda seconds: None)
        return status, console

    def archive(self, home):
        (archive,) = home.glob("vo-survey-*.tar.gz")
        with tarfile.open(archive) as tar:
            names = {name.split("/", 1)[1] for name in tar.getnames() if "/" in name}
            prefix = tar.getnames()[0].split("/")[0]
            summary = json.load(tar.extractfile(prefix + "/summary.json"))
        return names, summary

    def assert_tracer_gone(self, home, printer_cfg):
        self.assertFalse((home / "klipper/klippy/extras/vo_survey_trace.py").exists())
        self.assertEqual([], list((home / "printer_data/config").rglob(survey.TRACE_CFG)))
        self.assertEqual(printer_cfg, (home / "printer_data/config/printer.cfg").read_text())

    def test_a_whole_survey_with_a_box_records_every_step_and_leaves_klipper_as_it_was(self):
        home = make_home()
        moonraker = FakeMoonraker(home)
        status, console = self.survey(home, moonraker, box_script(Owner(moonraker, home)))
        self.assertEqual(0, status, console.said)
        self.assertEqual([], console.script)
        self.assert_tracer_gone(home, GLOB_PRINTER_CFG)
        self.assertEqual(2, moonraker.restarts)  # in, and out again
        self.assertEqual([["thr", "mcu", "box1"]], self.reads)
        self.assertFalse(list(home.glob("printer_data/.vo_*_firmware_backups/*")))

        names, summary = self.archive(home)
        for name in ("summary.json", "steps.jsonl", "state.json", survey.TRACE_LOG, "collect/config/printer.cfg",
                     "collect/config/box.cfg", "collect/vendor/update/firmware_manifest.json",
                     "collect/klippy/extras/box_extras.py", "collect/hashes/klipper.txt", "collect/commands/lsusb.txt",
                     "collect/api/objects.json", "collect/logs/klippy.log", "boards/summary.json",
                     "boards/.vo_thr_firmware_backups/thr-new/before/bootloader.bin", "steps/print-before.json",
                     "steps/print_cancel-after.json", "printed/two.gcode", "end/logs/klippy.log"):
            self.assertIn(name, names)
        steps = {name: step["outcome"] for name, step in summary["steps"].items()}
        self.assertEqual({"collect": "done", "boards": "done", "home": "done", "box_load": "done",
                          "filament_load": "not applicable", "extruder_jog": "done", "box_unload": "done",
                          "filament_unload": "not applicable", "box_eject": "skipped", "print": "done",
                          "print_cancel": "done"}, steps)
        self.assertIn("print complete", summary["steps"]["print"]["note"])
        self.assertIn("print cancelled", summary["steps"]["print_cancel"]["note"])
        self.assertEqual(["two.gcode"], summary["printed"])
        self.assertNotIn("serial", summary["boards"]["thr"])
        self.assertIsNone(summary["stopped"])

    def test_without_a_glob_include_one_line_goes_in_and_comes_out_keeping_later_changes(self):
        home = make_home(printer_cfg=PLAIN_PRINTER_CFG, box=False)
        moonraker = FakeMoonraker(home)
        owner = Owner(moonraker, home)
        script = ["next", "next", "next", owner.save_config(), "next",  # start, home, load, jog (SAVE_CONFIG), unload
                  owner.start(), "next", "next", owner.end("complete"), owner.start(), owner.end("cancelled")]
        status, console = self.survey(home, moonraker, script)
        self.assertEqual(0, status, console.said)
        printer_cfg = (home / "printer_data/config/printer.cfg").read_text()
        self.assertNotIn(survey.INCLUDE_LINE, printer_cfg)
        self.assertTrue(printer_cfg.startswith(PLAIN_PRINTER_CFG))
        self.assertIn("#*# z = 1", printer_cfg)
        steps = [text.split(":")[0] for text in console.said if text.startswith("\n== Step")]
        self.assertEqual(["\n== Step %d of 6" % n for n in range(1, 7)], steps)
        _, summary = self.archive(home)
        self.assertEqual("not applicable", summary["steps"]["box_load"]["outcome"])
        self.assertEqual("done", summary["steps"]["filament_load"]["outcome"])

    def test_the_tracer_goes_into_the_klipper_that_runs(self):
        """Valve Oil's own Klipper, or another the owner installed, runs from its own folder."""
        home = make_home()
        other = home / "vo-klipper"
        (other / "klippy/extras").mkdir(parents=True)
        (other / "klippy/toolhead.py").write_text("# running\n")
        moonraker = FakeMoonraker(home, klipper_path=other)
        status, console = self.survey(home, moonraker, box_script(Owner(moonraker, home)))
        self.assertEqual(0, status, console.said)
        self.assertFalse((other / "klippy/extras/vo_survey_trace.py").exists())
        names, summary = self.archive(home)
        self.assertEqual("done", summary["steps"]["print"]["outcome"])
        self.assertIn("collect/klippy/toolhead.py", names)
        self.assertIn("collect/hashes/running-klipper.txt", names)

    def test_trace_config_target_prefers_an_included_folder(self):
        home = make_home()
        config = home / "printer_data/config"
        self.assertEqual((config / "klipper-macros-qd" / survey.TRACE_CFG, False), survey.trace_config_target(config))
        (config / "printer.cfg").write_text("[include macros/*.conf]\n" + PLAIN_PRINTER_CFG)
        self.assertEqual((config / survey.TRACE_CFG, True), survey.trace_config_target(config))

    def test_ctrl_c_while_idle_takes_the_tracer_out_and_the_next_run_goes_on(self):
        home = make_home()
        moonraker = FakeMoonraker(home)
        owner = Owner(moonraker, home)
        status, console = self.survey(home, moonraker, ["next", "next", "next", owner.interrupt(KeyboardInterrupt)])
        self.assertEqual(130, status)
        self.assert_tracer_gone(home, GLOB_PRINTER_CFG)
        self.assertFalse(list(home.glob("vo-survey-*.tar.gz")))

        status, console = self.survey(home, moonraker, ["next", "next", "skip", owner.start(), "next", "next",
                                                        owner.end("complete"), owner.start(), owner.end("cancelled")])
        self.assertEqual(0, status, console.said)
        self.assertEqual(1, len(self.reads))  # the boards were read once
        self.assertEqual(4, moonraker.restarts)
        self.assert_tracer_gone(home, GLOB_PRINTER_CFG)
        _, summary = self.archive(home)
        self.assertEqual("done", summary["steps"]["extruder_jog"]["outcome"])
        self.assertEqual("done", summary["steps"]["print_cancel"]["outcome"])

    def test_ctrl_c_during_a_print_leaves_the_tracer_until_cleanup(self):
        home = make_home()
        moonraker = FakeMoonraker(home)
        owner = Owner(moonraker, home)
        status, console = self.survey(home, moonraker, ["next"] * 6 + [owner.interrupt(KeyboardInterrupt,
                                                                                     printing=True)])
        self.assertEqual(130, status)
        self.assertTrue((home / "klipper/klippy/extras/vo_survey_trace.py").exists())
        self.assertTrue(any("tracer stays" in text for text in console.said))
        moonraker.print_state = "complete"
        status, console = self.survey(home, moonraker, [], argv=["--cleanup"])
        self.assertEqual(0, status)
        self.assert_tracer_gone(home, GLOB_PRINTER_CFG)

    def test_a_dropped_connection_leaves_the_printer_as_it_is(self):
        home = make_home()
        moonraker = FakeMoonraker(home)
        owner = Owner(moonraker, home)
        status, _ = self.survey(home, moonraker, ["next", "next", owner.interrupt(survey.Hangup("SIGHUP"))])
        self.assertEqual(129, status)
        self.assertTrue((home / "klipper/klippy/extras/vo_survey_trace.py").exists())
        self.assertEqual(1, moonraker.restarts)

    def test_a_tracer_that_does_not_load_is_taken_out_and_the_rest_is_packed(self):
        home = make_home()
        moonraker = FakeMoonraker(home, tracer_loads=False)
        status, console = self.survey(home, moonraker, ["next"])
        self.assertEqual(0, status)
        self.assert_tracer_gone(home, GLOB_PRINTER_CFG)
        names, summary = self.archive(home)
        self.assertIn("didn't load", summary["stopped"])
        self.assertIn("boards/summary.json", names)
        self.assertNotIn("home", summary["steps"])

    def test_enter_before_a_print_starts_asks_again(self):
        home = make_home()
        moonraker = FakeMoonraker(home)
        owner = Owner(moonraker, home)
        script = ["next"] * 6 + ["next", "skip"]  # Enter with no print, then leave the prints out
        status, console = self.survey(home, moonraker, script)
        self.assertEqual(0, status, console.said)
        self.assertTrue(any("No print has started yet" in text for text in console.said))
        _, summary = self.archive(home)
        self.assertEqual("skipped", summary["steps"]["print"]["outcome"])
        self.assertEqual("skipped", summary["steps"]["print_cancel"]["outcome"])

    def test_the_board_read_waits_for_the_heaters_to_be_off(self):
        home = make_home()
        moonraker = FakeMoonraker(home)
        moonraker.targets["extruder"] = 220.
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            moonraker.targets["extruder"] = 0.

        console = FakeConsole(box_script(Owner(moonraker, home)))
        status = survey.main([], home=home, moonraker=moonraker, console=console, run=run, sleep=sleep)
        self.assertEqual(0, status)
        self.assertTrue(any("heaters to be turned off: extruder" in text for text in console.said))


if __name__ == "__main__":
    unittest.main()
