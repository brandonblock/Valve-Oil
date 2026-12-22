"""Valve Oil UI and the VO screen show how far off the bed was on each pass of a Z tilt adjust, from Klipper's `z_tilt`
status (klipper/klippy/extras/z_tilt.py). A pass has to be there while the run goes on, after it fails, and after the
motors turn off, and the leveling itself has to stay Klipper's. quad_gantry_level shares the class."""
from __future__ import annotations

import json
import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.klipper_fakes import CommandError

KLIPPY = REPO_ROOT / "klipper/klippy"
Coord = load_source("vo_test_z_tilt_gcode", KLIPPY / "gcode.py").Coord


class ProbePointsHelper:
    """Klipper's, probing at the heights the test gives, one set a pass, for as long as the finalizer says to retry."""

    def __init__(self, config, finalize):
        self.printer, self.finalize = config.get_printer(), finalize
        self.probe_points = config.options["points"]

    def minimum_points(self, count):
        assert len(self.probe_points) >= count

    def get_lift_speed(self):
        return 5.

    def start_probe(self, gcmd):
        while True:
            heights = self.printer.passes.pop(0)
            result = self.finalize([Position(x, y, z) for (x, y), z in zip(self.probe_points, heights)])
            self.printer.after_pass()
            if result != "retry":
                return


class Position(tuple):
    """manual_probe's ProbeResult, as far as the leveling reads it."""

    def __new__(cls, x, y, z):
        return super().__new__(cls, (x, y, z))

    bed_x, bed_y, bed_z = (property(lambda self, i=i: self[i]) for i in range(3))


def load_modules():
    package = types.ModuleType("vo_test_z_tilt_extras")
    package.__path__ = []
    package.probe = types.ModuleType("vo_test_z_tilt_extras.probe")
    package.probe.ProbePointsHelper = ProbePointsHelper
    stand_ins = {"vo_test_z_tilt_extras": package, "vo_test_z_tilt_extras.probe": package.probe,
                 "mathutil": types.SimpleNamespace(solve_linear_equations=solve_two_sides)}
    package.z_tilt = load_source("vo_test_z_tilt_extras.z_tilt", KLIPPY / "extras/z_tilt.py", stand_ins=stand_ins)
    stand_ins["vo_test_z_tilt_extras.z_tilt"] = package.z_tilt
    gantry = load_source("vo_test_z_tilt_extras.quad_gantry_level", KLIPPY / "extras/quad_gantry_level.py",
                         stand_ins=stand_ins)
    return package.z_tilt, gantry


def solve_two_sides(eqs, ans, allow_underdetermined):
    """The plane through two points at one Y, as Klipper's solver gives it for QIDI's Z tilt points."""
    (_, x0, _), (_, x1, _) = eqs
    slope = (ans[1][0] - ans[0][0]) / (x1 - x0)
    return [[ans[0][0] - slope * x0], [slope], [0.]]


z_tilt, quad_gantry_level = load_modules()


class Printer:
    def __init__(self, passes, steppers):
        self.passes = [list(heights) for heights in passes]
        self.after_pass = lambda: None
        self.handlers, self.commands, self.moves = {}, {}, []
        steppers = [types.SimpleNamespace(get_name=lambda name=name: name, is_active_axis=lambda axis: axis == "z",
                                          set_trapq=lambda trapq: None) for name in steppers]
        self.objects = {
            "gcode": types.SimpleNamespace(
                Coord=Coord, error=CommandError, respond_info=lambda text: None,
                register_command=lambda name, call, desc=None: self.commands.update({name: call})),
            "toolhead": types.SimpleNamespace(
                get_kinematics=lambda: types.SimpleNamespace(get_steppers=lambda: steppers),
                get_position=lambda: [195., 195., 10., 0.], get_trapq=lambda: None,
                flush_step_generation=lambda: None, set_position=lambda position: None,
                move=lambda position, speed: self.moves.append(position[2])),
        }

    def lookup_object(self, name):
        return self.objects[name]

    def register_event_handler(self, event, call):
        self.handlers.setdefault(event, []).append(call)

    def send(self, event):
        for call in self.handlers.get(event, []):
            call()


class Config:
    error = CommandError

    def __init__(self, printer, options):
        self.printer, self.options = printer, options

    def get_printer(self):
        return self.printer

    def get_name(self):
        return "z_tilt"

    def getint(self, name, default, minval=None):
        return self.options.get(name, default)

    def getfloat(self, name, default, above=None):
        return self.options.get(name, default)

    def getlists(self, name, seps, parser, count):
        return self.options[name]


class Command:
    error = CommandError

    def __init__(self, **params):
        self.params = params

    def get_int(self, name, default, minval, maxval):
        return self.params.get(name, default)

    get_float = get_int


# QIDI's Max 4 [z_tilt], firmware 01.01.07.02.
MAX4 = {"z_positions": [(-16.5, 202.5), (406.5, 202.5)], "points": [(15., 202.5), (375., 202.5)],
        "retries": 4, "retry_tolerance": .05}


class ZTiltStatusTests(unittest.TestCase):
    def tilt(self, *passes):
        printer = Printer(passes, ("stepper_z", "stepper_z1"))
        tilt = z_tilt.load_config(Config(printer, MAX4))
        printer.send("klippy:connect")
        return printer, tilt, printer.commands["Z_TILT_ADJUST"]

    def test_each_pass_is_reported_as_it_happens(self):
        printer, tilt, adjust = self.tilt((.4, .1), (.06, .0), (.01, .0))
        self.assertEqual({"applied": False, "retry_tolerance": .05, "iterations": []}, tilt.get_status(0.))
        seen = []
        printer.after_pass = lambda: seen.append(tilt.get_status(0.))
        adjust(Command())
        # Klipper sends a field on when it differs from the one sent before, so a pass must not change that one.
        self.assertEqual([1, 2, 3], [len(status["iterations"]) for status in seen])
        self.assertEqual([False, False, True], [status["applied"] for status in seen])
        first = json.loads(json.dumps(seen[0]))["iterations"][0]
        self.assertEqual([[15., 202.5, .4, 0], [375., 202.5, .1, 0]], first["probed_points"])
        self.assertEqual(["stepper_z", "stepper_z1"], list(first["adjustments"]))
        # Each motor moves by the height of the bed's plane at its own place.
        self.assertAlmostEqual(.42625, first["adjustments"]["stepper_z"])
        self.assertAlmostEqual(.07375, first["adjustments"]["stepper_z1"])

    def test_a_failed_run_keeps_the_passes_it_measured(self):
        printer, tilt, adjust = self.tilt((.4, .1), (.5, .1), (.6, .1))
        with self.assertRaisesRegex(CommandError, "is increasing"):
            adjust(Command())
        status = tilt.get_status(0.)
        self.assertFalse(status["applied"])
        self.assertEqual(3, len(status["iterations"]))

    def test_the_motors_turning_off_keeps_the_passes_and_a_new_run_clears_them(self):
        printer, tilt, adjust = self.tilt((.01, .0), (.02, .0))
        adjust(Command())
        printer.send("stepper_enable:motor_off")
        status = tilt.get_status(0.)
        self.assertFalse(status["applied"])
        self.assertEqual(1, len(status["iterations"]))
        adjust(Command(RETRY_TOLERANCE=.1))
        status = tilt.get_status(0.)
        self.assertEqual([[15., 202.5, .02, 0], [375., 202.5, .0, 0]],
                         [list(point) for point in status["iterations"][0]["probed_points"]])
        self.assertEqual((1, .1), (len(status["iterations"]), status["retry_tolerance"]))

    def test_quad_gantry_level_reports_its_passes_too(self):
        corners = [(0., 0.), (0., 300.), (300., 300.), (300., 0.)]
        printer = Printer([(.1, .1, .1, .1)], ("stepper_z", "stepper_z1", "stepper_z2", "stepper_z3"))
        level = quad_gantry_level.load_config(Config(printer, {
            "points": corners, "gantry_corners": [(-60., -10.), (360., 370.)], "retries": 4, "retry_tolerance": .05}))
        printer.send("klippy:connect")
        printer.commands["QUAD_GANTRY_LEVEL"](Command())
        status = level.get_status(0.)
        self.assertTrue(status["applied"])
        self.assertEqual(4, len(status["iterations"][0]["probed_points"]))
        self.assertEqual({"stepper_z", "stepper_z1", "stepper_z2", "stepper_z3"},
                         set(status["iterations"][0]["adjustments"]))


if __name__ == "__main__":
    unittest.main()
