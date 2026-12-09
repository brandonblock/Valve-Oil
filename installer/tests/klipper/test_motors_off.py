"""vo_motors_off: 5 minutes after the last move or command, with no print running or paused, the motors turn off with
M84 and nothing else changes. On the Max 4 the mainboard fan runs at 60% while the Z motors are on, and after a
calibration or a manual move it ran for QIDI's 12-hour idle timeout. The motors-off waits while anything may still
need them: a command, a manual Z calibration, QIDI's Box code, or a Box slot motor still turning."""
from __future__ import annotations

import types
import unittest

from installer.tests.klipper_fakes import Reactor, load_extra

motors_off = load_extra("motors_off")

TIMEOUT = 300.


class Status:
    def __init__(self, **status):
        self.status = status

    def get_status(self, eventtime):
        return self.status


class Mutex:
    locked = False

    def test(self):
        return self.locked


class Gcode:
    def __init__(self, printer):
        self.printer = printer
        self.mutex = Mutex()
        self.ran = []
        self.messages = []

    def get_mutex(self):
        return self.mutex

    def run_script(self, script):
        self.ran.append(script)
        if script == "M84":
            # As Klipper: motors off, and the dwell around it makes idle_timeout report Printing.
            self.printer.steppers.update(dict.fromkeys(self.printer.steppers, False))
            self.printer.handlers["idle_timeout:printing"](0.)

    def respond_info(self, message):
        self.messages.append(message)


class Sdcard:
    active = False

    def is_active(self):
        return self.active


class BoxStepper:
    def __init__(self, reactor):
        self.next_cmd_time = 0.
        mcu = types.SimpleNamespace(estimated_print_time=lambda eventtime: eventtime)
        self.stepper = types.SimpleNamespace(get_mcu=lambda: mcu)


class Printer:
    def __init__(self):
        self.reactor = Reactor()
        self.handlers = {}
        self.steppers = {"stepper_x": False, "stepper_y": False, "stepper_z": False, "stepper_z1": False}
        self.idle = Status(state="Idle")
        self.print_stats = Status(state="standby")
        self.pause_resume = types.SimpleNamespace(is_paused=False)
        self.sdcard = Sdcard()
        self.manual_probe = Status(is_active=False)
        self.task = {"flow_id": 0, "is_paused": False, "current_queue": [], "current_step": None}
        self.box_extras = Status(is_tool_change=False)
        self.spool_roll = Status(rolling=None)
        self.box_stepper = BoxStepper(self.reactor)
        self.gcode = Gcode(self)
        self.variables = {}
        self.objects = {
            "gcode": self.gcode,
            "save_variables": types.SimpleNamespace(allVariables=self.variables),
            "idle_timeout": self.idle,
            "print_stats": self.print_stats,
            "pause_resume": self.pause_resume,
            "virtual_sdcard": self.sdcard,
            "manual_probe": self.manual_probe,
            "multi_color_controller": Status(task=self.task),
            "box_extras": self.box_extras,
            "vo_box_spool_roll": self.spool_roll,
            "stepper_enable": types.SimpleNamespace(get_status=lambda eventtime: {"steppers": dict(self.steppers)}),
        }
        config = types.SimpleNamespace(get_printer=lambda: self)
        self.module = motors_off.load_config(config)
        self.handlers["klippy:ready"]()
        self.timer = self.reactor.timers[0]

    # Klipper's printer
    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def lookup_objects(self, module=None):
        return [("box_stepper slot0", self.box_stepper)] if module == "box_stepper" else []

    def register_event_handler(self, event, handler):
        self.handlers[event] = handler

    def is_shutdown(self):
        return False

    # What the test does
    def move(self):
        """A home, a jog, or a calibration: the motors come on and idle_timeout reports Printing, then Ready."""
        self.steppers.update(dict.fromkeys(self.steppers, True))
        self.idle.status["state"] = "Printing"
        self.handlers["idle_timeout:printing"](0.)
        self.idle.status["state"] = "Ready"
        self.handlers["idle_timeout:ready"](0.)

    def advance(self, seconds):
        """Moves the clock, running the timer each time it comes due."""
        end = self.reactor.now + seconds
        while self.timer.waketime <= end:
            self.reactor.now = self.timer.waketime
            self.timer.waketime = self.timer.callback(self.reactor.now)
        self.reactor.now = end


class MotorsOffTest(unittest.TestCase):
    def test_motors_turn_off_five_minutes_after_the_last_move_and_nothing_else_changes(self) -> None:
        printer = Printer()
        printer.move()
        printer.advance(TIMEOUT - 1)
        self.assertEqual(printer.gcode.ran, [])
        printer.advance(1)
        self.assertEqual(printer.gcode.ran, ["M84"])
        self.assertFalse(any(printer.steppers.values()))
        self.assertEqual(len(printer.gcode.messages), 1)
        self.assertIn("5 minutes", printer.gcode.messages[0])
        # Once off, a later Ready doesn't send M84 again.
        printer.handlers["idle_timeout:ready"](0.)
        printer.advance(TIMEOUT * 2)
        self.assertEqual(printer.gcode.ran, ["M84"])

    def test_klipper_lists_the_module_so_the_settings_show_it(self) -> None:
        # Klipper's objects/list names only objects with a status; Valve Oil UI and the VO screen look for it there.
        self.assertTrue(callable(getattr(Printer().module, "get_status", None)))

    def test_any_move_starts_the_count_again(self) -> None:
        printer = Printer()
        printer.move()
        printer.advance(TIMEOUT - 10)
        printer.move()
        printer.advance(TIMEOUT - 10)
        self.assertEqual(printer.gcode.ran, [])
        printer.advance(10)
        self.assertEqual(printer.gcode.ran, ["M84"])

    def test_a_running_or_paused_print_keeps_its_motors(self) -> None:
        # A paused print's motors hold the toolhead and bed where RESUME expects them.
        for setup in (lambda p: p.print_stats.status.update(state="paused"),
                      lambda p: setattr(p.pause_resume, "is_paused", True),
                      lambda p: p.print_stats.status.update(state="printing"),
                      lambda p: setattr(p.sdcard, "active", True)):
            printer = Printer()
            setup(printer)
            printer.move()
            printer.advance(TIMEOUT * 3)
            self.assertEqual(printer.gcode.ran, [])
            self.assertTrue(all(printer.steppers.values()))

    def test_a_finished_or_cancelled_print_is_not_a_print_in_progress(self) -> None:
        for state in ("complete", "cancelled", "error", "standby"):
            printer = Printer()
            printer.print_stats.status["state"] = state
            printer.move()
            printer.advance(TIMEOUT)
            self.assertEqual(printer.gcode.ran, ["M84"], state)

    def test_motors_wait_while_something_may_still_need_them(self) -> None:
        # Turning a Box slot motor off mid-turn, or the Z motors during TESTZ, would lose its position.
        cases = {
            "a command running": (lambda p: setattr(p.gcode.mutex, "locked", True),
                                  lambda p: setattr(p.gcode.mutex, "locked", False)),
            "manual Z calibration": (lambda p: p.manual_probe.status.update(is_active=True),
                                     lambda p: p.manual_probe.status.update(is_active=False)),
            "a Box flow": (lambda p: p.task.update(flow_id=6), lambda p: p.task.update(flow_id=0)),
            "a paused Box flow": (lambda p: p.task.update(is_paused=True), lambda p: p.task.update(is_paused=False)),
            "a tool change": (lambda p: p.box_extras.status.update(is_tool_change=True),
                              lambda p: p.box_extras.status.update(is_tool_change=False)),
            "a spool roll": (lambda p: p.spool_roll.status.update(rolling="1A"),
                             lambda p: p.spool_roll.status.update(rolling=None)),
            "a Box slot move": (lambda p: setattr(p.box_stepper, "next_cmd_time", 1e9),
                                lambda p: setattr(p.box_stepper, "next_cmd_time", 0.)),
        }
        for name, (start, stop) in cases.items():
            printer = Printer()
            printer.move()
            start(printer)
            printer.advance(TIMEOUT + 60)
            self.assertEqual(printer.gcode.ran, [], name)
            stop(printer)
            printer.advance(5)
            self.assertEqual(printer.gcode.ran, ["M84"], name)

    def test_motors_already_off_send_nothing(self) -> None:
        printer = Printer()
        printer.move()
        printer.steppers.update(dict.fromkeys(printer.steppers, False))
        printer.advance(TIMEOUT * 2)
        self.assertEqual((printer.gcode.ran, printer.gcode.messages), ([], []))

    def test_the_saved_minutes_set_the_wait_from_the_next_move(self) -> None:
        printer = Printer()
        printer.variables["vo_motors_off_minutes"] = 30
        printer.move()
        printer.advance(30 * 60 - 1)
        self.assertEqual(printer.gcode.ran, [])
        printer.advance(1)
        self.assertEqual(printer.gcode.ran, ["M84"])
        self.assertIn("30 minutes", printer.gcode.messages[0])

    def test_never_leaves_the_motors_on(self) -> None:
        printer = Printer()
        printer.variables["vo_motors_off_minutes"] = 0
        printer.move()
        printer.advance(24 * 3600)
        self.assertEqual(printer.gcode.ran, [])
        self.assertTrue(all(printer.steppers.values()))

    def test_a_saved_value_the_settings_do_not_offer_uses_five(self) -> None:
        # Valve Oil UI and the VO screen show such a value as 5, so the printer waits 5.
        for value in ("soon", -1, 15, float("inf")):
            printer = Printer()
            printer.variables["vo_motors_off_minutes"] = value
            printer.move()
            with self.assertLogs(level="INFO"):
                printer.handlers["idle_timeout:ready"](0.)
            printer.advance(TIMEOUT)
            self.assertEqual(printer.gcode.ran, ["M84"], value)

    def test_a_failed_m84_is_tried_again(self) -> None:
        printer = Printer()
        printer.move()
        calls = []

        def run_script(script):
            calls.append(script)
            if len(calls) == 1:
                raise RuntimeError("Timer too close")
            printer.steppers.update(dict.fromkeys(printer.steppers, False))

        printer.gcode.run_script = run_script
        with self.assertLogs(level="ERROR"):
            printer.advance(TIMEOUT + 5)
        self.assertEqual(calls, ["M84", "M84"])
        self.assertFalse(any(printer.steppers.values()))


if __name__ == "__main__":
    unittest.main()
