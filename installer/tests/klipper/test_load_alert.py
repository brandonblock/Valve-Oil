"""vo_load_alert: while QIDI's external spool load waits for filament at the toolhead, the beeper plays a tune's call
and the RGB light breathes amber; when the sensor sees filament, the answer plays and the light shows green, then goes
back. Beeper changes go through output_pin's own scheduling, in order, at least 100 ms apart, and never in the past."""
from __future__ import annotations

import unittest

from installer.tests.klipper_fakes import CommandError, Reactor, load_extra

alert = load_extra("load_alert")


class Status:
    def __init__(self, status):
        self.status = status

    def get_status(self, eventtime):
        return self.status


class Mcu:
    """The beeper's MCU, its print time a fixed offset from the host's clock."""

    OFFSET = 1000.

    def __init__(self, reactor):
        self.reactor = reactor

    def estimated_print_time(self, eventtime):
        return eventtime + self.OFFSET


class McuPin:
    def __init__(self, mcu):
        self.mcu = mcu

    def get_mcu(self):
        return self.mcu


class Gcrq:
    def __init__(self, pin):
        self.pin = pin

    def send_async_request(self, value, print_time=None):
        self.pin.record(print_time, value)


class Beeper:
    """output_pin beeper as Klipper 0.14 has it (gcrq), or as QIDI's older Klipper does (_set_pin)."""

    def __init__(self, reactor, v014=True):
        self.reactor = reactor
        self.mcu_pin = McuPin(Mcu(reactor))
        self.sent = []  # (print time, value, print time the host was at)
        if v014:
            self.gcrq = Gcrq(self)

    def record(self, print_time, value):
        self.sent.append((print_time, value, self.mcu_pin.mcu.estimated_print_time(self.reactor.now)))

    def __getattr__(self, name):
        if name == "_set_pin" and "gcrq" not in self.__dict__:
            return lambda print_time, value: self.record(print_time, value)
        raise AttributeError(name)


class GCmd:
    def __init__(self, params, responses):
        self.params, self.responses = params, responses

    def get(self, name, default=None):
        return self.params.get(name, default)

    def respond_info(self, message):
        self.responses.append(message)

    error = CommandError


class GCode:
    def __init__(self, light=True):
        self.commands, self.scripts, self.responses = {}, [], []
        self.ready_gcode_handlers = {}
        if light:
            for name in alert.LIGHT_COMMANDS:
                self.ready_gcode_handlers[name] = object()

    def register_command(self, name, handler, desc=None):
        self.commands[name] = handler
        self.ready_gcode_handlers[name] = handler

    def run_script(self, script):
        self.scripts.append(script)

    def command(self, name, **params):
        self.commands[name](GCmd({k: str(v) for k, v in params.items()}, self.responses))


class Printer:
    def __init__(self, *, v014=True, light=True, controller=True, variables=None):
        self.reactor = Reactor()
        self.gcode = GCode(light)
        self.beeper = Beeper(self.reactor, v014)
        self.sensor = Status({"filament_detected": True})
        self.task = {"current_step": "", "is_paused": False}
        self.objects = {
            "gcode": self.gcode,
            alert.BEEPER: self.beeper,
            alert.SENSOR: self.sensor,
            "save_variables": type("SaveVariables", (), {"allVariables": dict(variables or {})})(),
        }
        if controller:
            self.objects["multi_color_controller"] = Status({"task": self.task})
        self.handlers = {}
        self.module = alert.load_config(type("Config", (), {"get_printer": lambda _: self})())
        self.handlers["klippy:ready"]()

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
                    self.assertEqual([value for _, value in events], [1, 0] * (len(events) // 2))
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
        self.assertEqual(len(printer.ons()), notes_of("knock", "call"))
        self.assertEqual(printer.gcode.scripts, [alert.WAIT_LIGHT])
        printer.run(125.)
        self.assertEqual(len(printer.ons()), 2 * notes_of("knock", "call"), "a reminder 20 s on")
        printer.run(170.)
        self.assertEqual(len(printer.ons()), 3 * notes_of("knock", "call"), "then every 45 s")
        printer.push_filament()
        printer.run(175.)
        self.assertEqual(len(printer.ons()), 3 * notes_of("knock", "call") + notes_of("knock", "answer"))
        self.assertEqual(printer.gcode.scripts, [alert.WAIT_LIGHT, alert.DONE_LIGHT, alert.RESTORE_LIGHT])
        self.assertFalse(printer.module.get_status(175.)["waiting"])
        self.assert_safe(printer)

    def test_reminders_stop_after_remind_for(self):
        printer = Printer()
        printer.wait_for_filament()
        printer.run(1000.)
        calls = 1 + 1 + int((alert.REMIND_FOR - alert.FIRST_REMINDER) // alert.REMINDER)
        self.assertEqual(len(printer.ons()), calls * notes_of("knock", "call"))
        self.assertTrue(printer.module.get_status(1000.)["waiting"])

    def test_filament_mid_call_cuts_the_call_short_and_answers(self):
        printer = Printer(variables={"vo_load_alert_tune": "morse"})
        printer.wait_for_filament()
        printer.run(101.5)
        printer.push_filament()
        played = len(printer.ons())
        self.assertLess(played, notes_of("morse", "call"))
        printer.run(110.)
        self.assertEqual(len(printer.ons()), played + notes_of("morse", "answer"))
        self.assert_safe(printer)

    def test_a_wait_that_ends_without_filament_ends_quietly(self):
        printer = Printer()
        printer.wait_for_filament()
        printer.run(105.)
        printer.task["current_step"] = ""
        printer.run(130.)
        self.assertEqual(len(printer.ons()), notes_of("knock", "call"))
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
        self.assertEqual(len(printer.ons()), before + notes_of("knock", "call"))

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
        self.assertEqual(len(printer.ons()), notes_of("knock", "call"))

    def test_qidis_older_output_pin(self):
        printer = Printer(v014=False, variables={"vo_load_alert_tune": "heartbeat"})
        printer.wait_for_filament()
        printer.run(105.)
        self.assertEqual(len(printer.ons()), notes_of("heartbeat", "call"))
        self.assert_safe(printer)

    def test_a_host_stall_moves_the_rest_of_the_tune_later(self):
        printer = Printer(variables={"vo_load_alert_tune": "bounce"})
        printer.wait_for_filament()
        printer.run(101.1)
        printer.reactor.now += 1.5  # the host was held up
        printer.run(110.)
        self.assertEqual(len(printer.ons()), notes_of("bounce", "call"))
        self.assert_safe(printer)

    def test_test_command(self):
        printer = Printer(controller=False)
        printer.gcode.command("VO_LOAD_ALERT_TEST", TUNE="clave")
        printer.run(110.)
        self.assertEqual(len(printer.ons()), notes_of("clave", "call") + notes_of("clave", "answer"))
        self.assert_safe(printer)
        printer.gcode.command("VO_LOAD_ALERT_TEST", TUNE="sonar", PART="answer")
        printer.run(120.)
        self.assertEqual(len(printer.ons()), notes_of("clave", "call") + notes_of("clave", "answer") + notes_of("sonar", "answer"))
        with self.assertRaises(CommandError):
            printer.gcode.command("VO_LOAD_ALERT_TEST", TUNE="kazoo")
        with self.assertRaises(CommandError):
            printer.gcode.command("VO_LOAD_ALERT_TEST", PART="chorus")

    def test_no_controller_no_watching(self):
        printer = Printer(controller=False)
        printer.wait_for_filament()
        printer.run(200.)
        self.assertEqual(printer.beeper.sent, [])


if __name__ == "__main__":
    unittest.main()
