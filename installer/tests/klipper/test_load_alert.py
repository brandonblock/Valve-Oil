"""vo_load_alert: while QIDI's external spool load waits for filament at the toolhead, the beeper plays a tune's call
and the RGB light breathes amber; when the sensor sees filament, the answer plays and the light shows green, then goes
back. Beeper changes go through vo_beeper, in order, at least 100 ms apart, and never in the past."""
from __future__ import annotations

import unittest

from installer.tests.klipper_fakes import BeeperPin, CommandError, ConfigError, Reactor, load_extra

alert = load_extra("load_alert")
beeper_module = load_extra("beeper")


class Status:
    def __init__(self, status):
        self.status = status

    def get_status(self, eventtime):
        return self.status


class GCmd:
    def __init__(self, params, responses):
        self.params, self.responses = params, responses

    def get(self, name, default=None):
        return self.params.get(name, default)

    def respond_info(self, message):
        self.responses.append(message)

    error = CommandError


class Mutex:
    def __init__(self):
        self.locked = False

    def test(self):
        return self.locked


class GCode:
    def __init__(self, light=True):
        self.commands, self.scripts, self.responses = {}, [], []
        self.ready_gcode_handlers = {}
        self.mutex = Mutex()
        if light:
            for name in alert.LIGHT_COMMANDS:
                self.ready_gcode_handlers[name] = object()

    def register_command(self, name, handler, desc=None):
        if handler is None:
            self.ready_gcode_handlers.pop(name, None)
            return self.commands.pop(name, None)
        self.commands[name] = handler
        self.ready_gcode_handlers[name] = handler

    def get_mutex(self):
        return self.mutex

    def run_script(self, script):
        """A command this fake knows runs, as from a console; anything else, the light's, is recorded."""
        name = script.strip().upper()
        if name in self.commands:
            self.command(name)
        else:
            self.scripts.append(script)

    def command(self, name, **params):
        self.commands[name](GCmd({k: str(v) for k, v in params.items()}, self.responses))


class PauseResume:
    is_paused = False


class WebRequest:
    def __init__(self, script=None):
        self.script = script

    def get_str(self, name):
        if self.script is None:
            raise CommandError("missing " + name)
        return self.script


class Webhooks:
    """Klipper's endpoints for the operator's pause: Moonraker's Pause and a console's script."""

    def __init__(self, gcode):
        self._endpoints = {
            "pause_resume/pause": lambda web_request: gcode.run_script("PAUSE"),
            "gcode/script": lambda web_request: gcode.run_script(web_request.get_str("script")),
        }

    def call(self, path, script=None):
        self._endpoints[path](WebRequest(script))


class BeeperConfig:
    """[vo_beeper] with no pin, beside the beeper section the test's printer has."""

    def __init__(self, printer):
        self.printer = printer
        self.fileconfig = type("FileConfig", (), {"has_section": lambda _, name: name == printer.beeper.section})()

    def get_printer(self):
        return self.printer

    def get(self, name, default=None):
        return default


class Printer:
    config_error = ConfigError

    def __init__(self, *, pin=BeeperPin.PWM, light=True, controller=True, variables=None):
        self.reactor = Reactor()
        self.gcode = GCode(light)
        self.beeper = BeeperPin(self.reactor, pin)
        self.sensor = Status({"filament_detected": True})
        self.task = {"current_step": "", "is_paused": False}
        self.print_stats = Status({"state": "standby"})
        self.status_manager = Status({"sub_status": ""})
        self.pause_resume = PauseResume()
        self.step_loss = type("StepLossMonitor", (), {"action": None})()
        self.spool_choice = type("Macro", (), {"variables": {"pending": 0}})()
        self.load_retry = type("Macro", (), {"variables": {"pending": 0}})()
        self.unmeasured = type("Macro", (), {"variables": {"pending": 0}})()
        self.webhooks = Webhooks(self.gcode)
        # What PAUSE does besides pausing, as the macro that paused would: a sub status, a Box step.
        self.on_pause = []
        self.objects = {
            "gcode": self.gcode,
            self.beeper.section: self.beeper,
            alert.SENSOR: self.sensor,
            "save_variables": type("SaveVariables", (), {"allVariables": dict(variables or {})})(),
            "print_stats": self.print_stats,
            "print_stats_manager": self.status_manager,
            "pause_resume": self.pause_resume,
            "webhooks": self.webhooks,
            alert.STEP_LOSS: self.step_loss,
            alert.SPOOL_CHOICE: self.spool_choice,
            alert.LOAD_RETRY: self.load_retry,
            alert.UNMEASURED: self.unmeasured,
        }
        if controller:
            self.objects["multi_color_controller"] = Status({"task": self.task})
        self.gcode.register_command("PAUSE", self.vendor_pause)
        # Klipper's M601 is its own PAUSE; a macro calling PAUSE is the same here.
        self.gcode.register_command("M601", lambda gcmd: self.gcode.command("PAUSE"))
        self.handlers = {}
        self.module = alert.load_config(type("Config", (), {"get_printer": lambda _: self})())
        self.objects[alert.BEEPER] = beeper_module.load_config(BeeperConfig(self))
        self.handlers["klippy:connect"]()
        self.handlers["klippy:ready"]()

    def vendor_pause(self, gcmd):
        if self.pause_resume.is_paused:
            return
        self.pause_resume.is_paused = True
        if self.print_stats.status["state"] == "printing":
            self.print_stats.status["state"] = "paused"
        for effect in self.on_pause:
            effect()

    def printing(self):
        self.print_stats.status["state"] = "printing"

    def resume(self):
        self.pause_resume.is_paused = False
        self.print_stats.status["state"] = "printing"
        self.status_manager.status["sub_status"] = ""

    def cancel(self):
        self.pause_resume.is_paused = False
        self.print_stats.status["state"] = "cancelled"

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def register_event_handler(self, event, handler):
        self.handlers[event] = handler

    def is_shutdown(self):
        return False

    def run(self, until):
        """Runs timers and callbacks in time order until the clock reaches until."""
        reactor = self.reactor
        while True:
            while reactor.callbacks:
                reactor.callbacks.pop(0)(reactor.now)
            due = [t for t in reactor.timers if t.waketime <= until]
            if not due:
                reactor.now = until
                return
            timer = min(due, key=lambda t: t.waketime)
            reactor.now = max(reactor.now, timer.waketime)
            timer.waketime = timer.callback(reactor.now)

    def wait_for_filament(self, step="EXT_BITE"):
        self.task["current_step"] = step
        self.sensor.status["filament_detected"] = False

    def push_filament(self):
        self.sensor.status["filament_detected"] = True

    def ons(self):
        return [pt for pt, value, _ in self.beeper.sent if value]


def notes_of(tune, part):
    return len(alert.TUNES[tune][part])


class TuneTableTest(unittest.TestCase):
    def test_every_note_and_gap_is_at_least_the_beepers_minimum(self):
        for name, tune in alert.TUNES.items():
            for part in ("call", "answer"):
                events = alert.tune_events(name, part)
                with self.subTest(tune=name, part=part):
                    self.assertEqual([bool(value) for _, value in events], [True, False] * (len(events) // 2))
                    for _, hz in events[::2]:
                        self.assertGreaterEqual(hz, beeper_module.MIN_HZ)
                        self.assertLessEqual(hz, beeper_module.MAX_HZ)
                    gaps = [b[0] - a[0] for a, b in zip(events, events[1:])]
                    self.assertGreaterEqual(min(gaps), alert.MIN_GAP - 1e-9)


class LoadAlertTest(unittest.TestCase):
    def assert_safe(self, printer):
        """Every change is in order, 100 ms after the last, and at least LEAD ahead when it was sent."""
        sent = printer.beeper.sent
        for (a, _, _), (b, _, _) in zip(sent, sent[1:]):
            self.assertGreaterEqual(b - a, alert.MIN_GAP - 1e-9)
        for print_time, _, host_print_time in sent:
            self.assertGreaterEqual(print_time - host_print_time, alert.LEAD - 1e-9)
            self.assertLessEqual(print_time - host_print_time, alert.HORIZON + 1e-9)
        if sent:
            self.assertEqual(sent[-1][1], 0, "the beeper ends off")

    def test_no_alert_with_filament_at_the_toolhead_or_outside_the_wait(self):
        printer = Printer()
        printer.task["current_step"] = "EXT_LOAD"
        printer.run(130.)
        printer.task["current_step"] = "BOX_LOAD"
        printer.sensor.status["filament_detected"] = False
        printer.run(160.)
        self.assertEqual(printer.beeper.sent, [])
        self.assertEqual(printer.gcode.scripts, [])

    def test_a_wait_calls_reminds_and_the_filament_gets_the_answer(self):
        printer = Printer()
        printer.wait_for_filament()
        printer.run(100.5)
        self.assertEqual(printer.beeper.sent, [], "filament pushed in as heating ends gets no call")
        printer.run(105.)
        self.assertEqual(len(printer.ons()), notes_of("fanfare", "call"))
        self.assertEqual(printer.gcode.scripts, [alert.WAIT_LIGHT])
        printer.run(125.)
        self.assertEqual(len(printer.ons()), 2 * notes_of("fanfare", "call"), "a reminder 20 s on")
        printer.run(170.)
        self.assertEqual(len(printer.ons()), 3 * notes_of("fanfare", "call"), "then every 45 s")
        printer.push_filament()
        printer.run(175.)
        self.assertEqual(len(printer.ons()), 3 * notes_of("fanfare", "call") + notes_of("fanfare", "answer"))
        self.assertEqual(printer.gcode.scripts, [alert.WAIT_LIGHT, alert.DONE_LIGHT, alert.RESTORE_LIGHT])
        self.assertFalse(printer.module.get_status(175.)["waiting"])
        self.assert_safe(printer)

    def test_reminders_stop_after_remind_for(self):
        printer = Printer()
        printer.wait_for_filament()
        printer.run(1000.)
        calls = 1 + 1 + int((alert.REMIND_FOR - alert.FIRST_REMINDER) // alert.REMINDER)
        self.assertEqual(len(printer.ons()), calls * notes_of("fanfare", "call"))
        self.assertTrue(printer.module.get_status(1000.)["waiting"])

    def test_filament_mid_call_cuts_the_call_short_and_answers(self):
        printer = Printer(variables={"vo_load_alert_tune": "chime"})
        printer.wait_for_filament()
        printer.run(101.5)
        printer.push_filament()
        played = len(printer.ons())
        self.assertLess(played, notes_of("chime", "call"))
        printer.run(110.)
        self.assertEqual(len(printer.ons()), played + notes_of("chime", "answer"))
        self.assert_safe(printer)

    def test_a_wait_that_ends_without_filament_ends_quietly(self):
        printer = Printer()
        printer.wait_for_filament()
        printer.run(105.)
        printer.task["current_step"] = ""
        printer.run(130.)
        self.assertEqual(len(printer.ons()), notes_of("fanfare", "call"))
        self.assertEqual(printer.gcode.scripts, [alert.WAIT_LIGHT, alert.RESTORE_LIGHT])
        self.assert_safe(printer)

    def test_filament_that_comes_back_out_gets_no_call_straight_away(self):
        printer = Printer()
        printer.wait_for_filament()
        printer.run(105.)
        printer.push_filament()
        printer.run(108.)
        before = len(printer.ons())
        printer.wait_for_filament("EXT_LOAD")
        printer.run(120.)
        self.assertEqual(len(printer.ons()), before)
        printer.run(130.)
        self.assertEqual(len(printer.ons()), before + notes_of("fanfare", "call"))

    def test_off_and_no_light(self):
        printer = Printer(variables={"vo_load_alert_tune": "off", "vo_load_alert_light": 0})
        printer.wait_for_filament()
        printer.run(150.)
        printer.push_filament()
        printer.run(160.)
        self.assertEqual(printer.beeper.sent, [])
        self.assertEqual(printer.gcode.scripts, [])

    def test_light_alone_and_a_printer_without_the_rgb_light(self):
        printer = Printer(variables={"vo_load_alert_tune": "off"})
        printer.wait_for_filament()
        printer.run(105.)
        printer.push_filament()
        printer.run(110.)
        self.assertEqual(printer.beeper.sent, [])
        self.assertEqual(printer.gcode.scripts, [alert.WAIT_LIGHT, alert.DONE_LIGHT, alert.RESTORE_LIGHT])
        printer = Printer(light=False)
        printer.wait_for_filament()
        printer.run(105.)
        self.assertEqual(printer.gcode.scripts, [])
        self.assertEqual(len(printer.ons()), notes_of("fanfare", "call"))

    def test_the_tune_plays_its_notes(self):
        printer = Printer(variables={"vo_load_alert_tune": "arcade"})
        printer.wait_for_filament()
        printer.run(105.)
        played = [1. / cycle for (_, value, _), cycle in zip(printer.beeper.sent, printer.beeper.cycles) if value]
        self.assertEqual([round(hz) for hz in played], [hz for _, _, hz in alert.TUNES["arcade"]["call"]])
        self.assertTrue(all(value == beeper_module.DUTY for _, value, _ in printer.beeper.sent if value))
        self.assert_safe(printer)

    def test_an_on_off_beeper_plays_the_rhythm(self):
        for pin in (BeeperPin.V014, BeeperPin.OLD):
            with self.subTest(pin=pin):
                printer = Printer(pin=pin, variables={"vo_load_alert_tune": "waltz"})
                printer.wait_for_filament()
                printer.run(105.)
                self.assertEqual(len(printer.ons()), notes_of("waltz", "call"))
                self.assertEqual({value for _, value, _ in printer.beeper.sent}, {0., 1.})
                self.assert_safe(printer)

    def test_a_host_stall_moves_the_rest_of_the_tune_later(self):
        printer = Printer(variables={"vo_load_alert_tune": "arcade"})
        printer.wait_for_filament()
        printer.run(101.1)
        printer.reactor.now += 1.5  # the host was held up
        printer.run(110.)
        self.assertEqual(len(printer.ons()), notes_of("arcade", "call"))
        self.assert_safe(printer)

    def test_test_command(self):
        printer = Printer(controller=False)
        printer.gcode.command("VO_LOAD_ALERT_TEST", TUNE="cuckoo")
        printer.run(110.)
        self.assertEqual(len(printer.ons()), notes_of("cuckoo", "call") + notes_of("cuckoo", "answer"))
        self.assert_safe(printer)
        printer.gcode.command("VO_LOAD_ALERT_TEST", TUNE="robot", PART="answer")
        printer.run(120.)
        self.assertEqual(len(printer.ons()), notes_of("cuckoo", "call") + notes_of("cuckoo", "answer") + notes_of("robot", "answer"))
        with self.assertRaises(CommandError):
            printer.gcode.command("VO_LOAD_ALERT_TEST", TUNE="kazoo")
        with self.assertRaises(CommandError):
            printer.gcode.command("VO_LOAD_ALERT_TEST", PART="chorus")

    def test_no_controller_no_watching(self):
        printer = Printer(controller=False)
        printer.wait_for_filament()
        printer.run(200.)
        self.assertEqual(printer.beeper.sent, [])


class PauseAlertTest(unittest.TestCase):
    def paused(self, *effects, variables=None, controller=True):
        """A print paused by a macro, PAUSE then each effect(printer), as a runout's VO_FILAMENT_SENSOR_RUNOUT pauses
        and then sets the sub status."""
        printer = Printer(variables=variables, controller=controller)
        printer.printing()
        printer.on_pause = [lambda effect=effect: effect(printer) for effect in effects]
        printer.gcode.command("PAUSE")
        return printer

    def sub_status(self, printer, value):
        return lambda: printer.status_manager.status.update(sub_status=value)

    def test_a_runout_calls_once_the_pause_settles_and_reminds(self):
        printer = Printer()
        printer.printing()
        printer.on_pause = [self.sub_status(printer, "ext_filament_exhausted")]
        printer.gcode.command("PAUSE")
        self.assertIsNone(printer.module.get_status(100.)["pause"], "no reason before the pause settles")
        printer.run(100.5)
        self.assertEqual(printer.beeper.sent, [])
        printer.run(103.)
        self.assertEqual(len(printer.ons()), notes_of("fanfare", "call"))
        self.assertEqual(printer.gcode.scripts, [alert.WAIT_LIGHT])
        pause = printer.module.get_status(103.)["pause"]
        self.assertEqual((pause["reason"], pause["step"]), ("external_runout", ""))
        self.assertIsInstance(pause["since"], float)
        printer.run(1000.)
        calls = 1 + 1 + int((alert.REMIND_FOR - alert.FIRST_REMINDER) // alert.REMINDER)
        self.assertEqual(len(printer.ons()), calls * notes_of("fanfare", "call"))
        self.assertEqual(printer.module.get_status(1000.)["pause"]["reason"], "external_runout", "kept while paused")
        # Print start's load retry runs with the print paused, and counts on a PAUSE then showing too.
        pauses = printer.module.get_status(1000.)["pauses"]
        printer.gcode.command("PAUSE")
        self.assertEqual(printer.module.get_status(1000.)["pauses"], pauses + 1)
        printer.resume()
        printer.run(1001.)
        self.assertIsNone(printer.module.get_status(1001.)["pause"])
        self.assertEqual(printer.gcode.scripts, [alert.WAIT_LIGHT, alert.RESTORE_LIGHT])

    def test_each_reason(self):
        def spool_choice(printer):
            return lambda: printer.spool_choice.variables.update(pending=1)

        def box_step(printer):
            return lambda: printer.task.update(current_step="EXT_CUT", is_paused=True)

        cases = {
            "spool_choice": (spool_choice, ""),
            "z_offset": (lambda p: (lambda: p.unmeasured.variables.update(pending=1)), ""),
            "external_runout": (lambda p: self.sub_status(p, "ext_filament_exhausted"), ""),
            "box_runout": (lambda p: self.sub_status(p, "box_filament_exhausted"), ""),
            "reload_failed": (lambda p: self.sub_status(p, "auto_reloading_failed"), ""),
            "box_step": (box_step, "EXT_CUT"),
            "paused_by_print": (lambda p: (lambda: None), ""),
        }
        for reason, (effect, step) in cases.items():
            with self.subTest(reason):
                printer = Printer()
                printer.printing()
                printer.on_pause = [effect(printer)]
                printer.gcode.command("PAUSE")
                printer.run(103.)
                pause = printer.module.get_status(103.)["pause"]
                self.assertEqual((pause["reason"], pause["step"]), (reason, step))
                self.assertEqual(len(printer.ons()), notes_of("fanfare", "call"))

        with self.subTest("step_loss"):
            printer = Printer()
            printer.printing()
            printer.step_loss.action = "pause"
            printer.gcode.command("PAUSE")
            printer.step_loss.action = None
            printer.run(103.)
            self.assertEqual(printer.module.get_status(103.)["pause"]["reason"], "step_loss")

    def test_the_reason_is_kept_while_the_operator_fixes_things(self):
        printer = self.paused(lambda p: p.status_manager.status.update(sub_status="box_filament_exhausted"))
        printer.run(103.)
        printer.status_manager.status["sub_status"] = ""
        printer.run(110.)
        self.assertEqual(printer.module.get_status(110.)["pause"]["reason"], "box_runout")

    def test_the_operators_pause_is_quiet(self):
        cases = {
            "Pause in a UI": ("pause_resume/pause", None),
            "PAUSE in a console": ("gcode/script", " pause\n"),
            "M601 in a console": ("gcode/script", "M601"),
        }
        for case, (path, script) in cases.items():
            with self.subTest(case):
                printer = Printer()
                printer.printing()
                printer.webhooks.call(path, script)
                self.assertTrue(printer.pause_resume.is_paused)
                printer.run(200.)
                self.assertEqual(printer.beeper.sent, [])
                self.assertEqual(printer.gcode.scripts, [])
                self.assertIsNone(printer.module.get_status(200.)["pause"])

    def test_a_macro_the_operator_runs_that_pauses_alerts(self):
        printer = Printer()
        printer.printing()
        printer.gcode.register_command("VO_TEST_LOAD", lambda gcmd: printer.gcode.command("PAUSE"))
        printer.webhooks.call("gcode/script", "VO_TEST_LOAD")
        printer.run(103.)
        self.assertEqual(len(printer.ons()), notes_of("fanfare", "call"))
        self.assertEqual(printer.module.get_status(103.)["pause"]["reason"], "paused_by_print")

    def test_a_pause_resumed_by_the_command_that_paused_gets_no_call(self):
        """QIDI's automatic reload pauses, reloads, and resumes inside the runout macro, holding Klipper's G-code
        lock throughout."""
        printer = Printer()
        printer.printing()
        printer.gcode.mutex.locked = True
        printer.gcode.command("PAUSE")
        printer.run(160.)
        self.assertEqual(printer.beeper.sent, [])
        printer.resume()
        printer.gcode.mutex.locked = False
        printer.run(200.)
        self.assertEqual(printer.beeper.sent, [])
        self.assertEqual(printer.gcode.scripts, [])
        self.assertIsNone(printer.module.get_status(200.)["pause"])

    def test_resume_or_cancel_during_the_reminders_ends_quietly(self):
        for end in ("resume", "cancel"):
            with self.subTest(end):
                printer = self.paused()
                printer.run(110.)
                getattr(printer, end)()
                printer.run(400.)
                self.assertEqual(len(printer.ons()), notes_of("fanfare", "call"))
                self.assertEqual(printer.gcode.scripts, [alert.WAIT_LIGHT, alert.RESTORE_LIGHT])
                self.assertIsNone(printer.module.get_status(400.)["pause"])

    def test_a_load_wait_during_the_pause_takes_over(self):
        printer = self.paused(lambda p: p.status_manager.status.update(sub_status="ext_filament_exhausted"))
        printer.run(103.)
        self.assertEqual(len(printer.ons()), notes_of("fanfare", "call"))
        printer.wait_for_filament()
        printer.run(110.)
        self.assertEqual(len(printer.ons()), 2 * notes_of("fanfare", "call"), "the load's call")
        printer.run(126.)
        self.assertEqual(len(printer.ons()), 3 * notes_of("fanfare", "call"), "the load's reminder, not the pause's too")
        printer.push_filament()
        printer.task["current_step"] = ""
        printer.run(400.)
        self.assertEqual(len(printer.ons()), 3 * notes_of("fanfare", "call") + notes_of("fanfare", "answer"))
        self.assertEqual(printer.module.get_status(400.)["pause"]["reason"], "external_runout")
        printer.resume()
        printer.run(401.)
        self.assertEqual(printer.gcode.scripts, [alert.WAIT_LIGHT, alert.WAIT_LIGHT, alert.DONE_LIGHT,
                                                 alert.RESTORE_LIGHT])

    def test_tune_off_keeps_the_light(self):
        printer = self.paused(variables={"vo_load_alert_tune": "off"})
        printer.run(200.)
        self.assertEqual(printer.beeper.sent, [])
        self.assertEqual(printer.gcode.scripts, [alert.WAIT_LIGHT])
        printer.resume()
        printer.run(201.)
        self.assertEqual(printer.gcode.scripts, [alert.WAIT_LIGHT, alert.RESTORE_LIGHT])

    def test_no_print_no_alert_and_no_controller_still_alerts(self):
        printer = Printer()
        printer.gcode.command("PAUSE")
        printer.run(200.)
        self.assertEqual(printer.beeper.sent, [])
        printer = self.paused(controller=False)
        printer.run(103.)
        self.assertEqual(len(printer.ons()), notes_of("fanfare", "call"))

    def test_a_second_pause_while_paused_changes_nothing(self):
        printer = self.paused(lambda p: p.status_manager.status.update(sub_status="box_filament_exhausted"))
        printer.run(103.)
        printer.webhooks.call("pause_resume/pause")
        printer.run(110.)
        self.assertEqual(printer.module.get_status(110.)["pause"]["reason"], "box_runout")


if __name__ == "__main__":
    unittest.main()
