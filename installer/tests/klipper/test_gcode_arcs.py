"""G2 and G3 follow the arc to MAX_ARC_ERROR whatever its radius. QIDI's gcode_arcs split every arc into 1 mm lines,
0.1 mm off a 1 mm radius, and divided by zero on an arc that turned by nothing, which shut Klipper down. These send
G-code through Klipper's own dispatcher, gcode_move, and gcode_arcs, and measure the moves the toolhead gets."""
from __future__ import annotations

import contextlib
import math
import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source

KLIPPY = REPO_ROOT / "klipper/klippy"
gcode = load_source("vo_test_arcs_gcode", KLIPPY / "gcode.py")
gcode_move = load_source("vo_test_arcs_gcode_move", KLIPPY / "extras/gcode_move.py")
gcode_arcs = load_source("vo_test_arcs_gcode_arcs", KLIPPY / "extras/gcode_arcs.py")

LIMIT = gcode_arcs.MAX_ARC_ERROR


class Printer:
    command_error = gcode.CommandError

    def __init__(self, resolution=1.):
        self.moves = []
        self.shutdowns = []
        self.objects = {}
        self.resolution = resolution
        self.commanded_pos = [0., 0., 0., 0.]
        self.get_start_args = dict
        self.get_reactor = lambda: types.SimpleNamespace(mutex=lambda: contextlib.nullcontext())
        self.register_event_handler = lambda event, callback: None
        self.send_event = lambda event, *params: None
        self.gcode = self.objects["gcode"] = gcode.GCodeDispatch(self)
        self.objects["gcode_move"] = self.gcode_move = gcode_move.GCodeMove(self)
        self.objects["toolhead"] = self
        gcode_arcs.load_config(self)
        self.gcode._handle_ready()
        self.gcode_move._handle_ready()

    # The config
    def get_printer(self):
        return self

    def load_object(self, config, name):
        return self.objects[name]

    def getfloat(self, option, default, above=None):
        return {"resolution": self.resolution}.get(option, default)

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    # The printer and toolhead
    def invoke_shutdown(self, msg):
        self.shutdowns.append(msg)

    def get_position(self):
        return list(self.commanded_pos)

    def move(self, position, speed):
        self.commanded_pos = list(position)
        self.moves.append((tuple(position), speed))

    def run(self, script):
        """The positions the toolhead is sent to by the script's last line, after the one it started from."""
        lines = script.strip().splitlines()
        self.gcode.run_script("\n".join(lines[:-1]))
        start = tuple(self.commanded_pos)
        self.moves = []
        self.gcode.run_script(lines[-1])
        return [start] + [position for position, _ in self.moves]


def arc(radius, sweep, clockwise, start_angle=.3, center=(150., 140.), extra=""):
    """G-code to an arc's start, then the arc, with the 5 decimals a slicer writes at most."""
    end_angle = start_angle + (-sweep if clockwise else sweep)
    x, y = (center[0] + radius * math.cos(start_angle), center[1] + radius * math.sin(start_angle))
    end = ("" if sweep == 2. * math.pi else
           "X%.5f Y%.5f " % (center[0] + radius * math.cos(end_angle), center[1] + radius * math.sin(end_angle)))
    return "G1 X%.5f Y%.5f Z1 F6000\n%s %sI%.5f J%.5f %s" % (
        x, y, "G2" if clockwise else "G3", end, center[0] - x, center[1] - y, extra)


def deviation(points, radius, center=(150., 140.)):
    """How far the lines between the points get from the circle."""
    furthest = 0.
    for a, b in zip(points, points[1:]):
        for step in range(21):
            t = step / 20.
            x, y = (a[i] + (b[i] - a[i]) * t for i in (0, 1))
            furthest = max(furthest, abs(math.hypot(x - center[0], y - center[1]) - radius))
    return furthest


def turned(points, center=(150., 140.)):
    """The angle the lines turn around the center, positive counterclockwise."""
    total = 0.
    for a, b in zip(points, points[1:]):
        ax, ay, bx, by = a[0] - center[0], a[1] - center[1], b[0] - center[0], b[1] - center[1]
        total += math.atan2(ax * by - ay * bx, ax * bx + ay * by)
    return total


class ArcTest(unittest.TestCase):
    def test_every_radius_keeps_to_the_error_with_no_more_moves_than_it_needs(self):
        for radius in (.05, .2, .5, 1., 2., 5., 10., 25., 50., 100., 1000.):
            for sweep in (.02, .5 * math.pi, 1.5 * math.pi, 2. * math.pi):
                for clockwise in (True, False):
                    with self.subTest(radius=radius, sweep=sweep, clockwise=clockwise):
                        points = Printer().run(arc(radius, sweep, clockwise))
                        self.assertLess(deviation(points, radius), LIMIT + 2e-5)
                        self.assertAlmostEqual(turned(points), -sweep if clockwise else sweep, delta=3e-4)
                        needed = sweep / (2. * math.acos(1. - LIMIT / radius))
                        self.assertLessEqual(len(points) - 1, max(math.ceil(needed + 1e-2), 4))

    def test_moves_in_a_full_circle(self):
        counts = [len(Printer().run(arc(radius, 2. * math.pi, True))) - 1
                  for radius in (.001, LIMIT, 1., 2., 5., 10., 25., 50., 100., 200.)]
        self.assertEqual(counts, [4, 4, 20, 29, 45, 63, 100, 141, 199, 281])

    def test_the_stock_resolution_option_changes_nothing(self):
        script = arc(20., 2., False)
        self.assertEqual(Printer(.1).run(script), Printer(1.).run(script))

    def test_a_full_circle_is_drawn_from_anywhere(self):
        # Rounding made the end miss the start by 1e-14 mm, and about one circle in five became no move at all.
        for number in range(400):
            x, y = 3. + number * .937, 5. + number * .773
            for command, turn in (("G2", -2. * math.pi), ("G3", 2. * math.pi)):
                points = Printer().run("G92 X0.1 Y0.7\nG1 X%.3f Y%.3f F6000\n%s I0.86 J0.86" % (x, y, command))
                center = points[0][0] + .86, points[0][1] + .86
                self.assertAlmostEqual(turned(points, center), turn, places=6)
                self.assertAlmostEqual(math.dist(points[0], points[-1]), 0., places=9)

    def test_an_arc_that_turns_by_nothing_is_one_straight_move(self):
        for command in ("G2", "G3"):
            for x, y, end, offset in ((10, 0, "X10.001 Y0", "I-10 J0"), (10, 0, "X9.999 Y0", "I-10 J0"),
                                      (100.1, 100.1, "X100.2 Y100.2", "I0.86 J0.86"),
                                      (100.3, 100.3, "X100.2 Y100.2", "I0.86 J0.86")):
                with self.subTest(command=command, end=end):
                    printer = Printer()
                    points = printer.run(f"G1 X{x} Y{y} F6000\n{command} {end} {offset} E0.5")
                    self.assertEqual(printer.shutdowns, [])
                    self.assertEqual(len(points), 2)
                    self.assertEqual("X%g Y%g" % points[1][:2], end)
                    self.assertAlmostEqual(points[1][3], .5)

    def test_extrusion_adds_up_and_is_even(self):
        for mode, already in (("M82", 7.), ("M83", 0.)):
            for radius in (.2, 2., 60.):
                for sweep in (1., 2. * math.pi):
                    with self.subTest(mode=mode, radius=radius, sweep=sweep):
                        points = Printer().run(
                            f"{mode}\nG1 E7\n" + arc(radius, sweep, False, extra="E%.5f" % (already + 1.234)))
                        self.assertAlmostEqual(points[-1][3] - points[0][3], 1.234, places=9)
                        steps = [b[3] - a[3] for a, b in zip(points, points[1:])]
                        self.assertAlmostEqual(min(steps), max(steps), places=9)

    def test_a_helix_climbs_evenly_and_ends_at_its_height(self):
        # Valve Oil's slicer G-code lifts this way, on the first layer up to the print's full height.
        for height in (1.4, 340.):
            points = Printer().run(arc(1.216, 2. * math.pi, True, extra="Z%s" % height))
            self.assertEqual(len(points) - 1, 22)
            self.assertAlmostEqual(points[-1][2], height)
            steps = [b[2] - a[2] for a, b in zip(points, points[1:])]
            self.assertAlmostEqual(min(steps), max(steps), places=9)

    def test_other_planes(self):
        printer = Printer()
        points = printer.run("G18\nG1 X10 Y20 Z30 F6000\nG3 X8 Z32 I-2 K0")
        self.assertLess(max(abs(math.hypot(x - 8., z - 30.) - 2.) for x, _, z, _ in points), 1e-9)
        self.assertEqual({y for _, y, _, _ in points}, {20.})
        self.assertEqual(len(points) - 1, 8)


if __name__ == "__main__":
    unittest.main()
