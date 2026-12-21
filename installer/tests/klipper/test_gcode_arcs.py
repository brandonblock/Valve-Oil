"""G2 and G3 follow the arc to MAX_ARC_ERROR whatever its radius, in lines no longer than [gcode_arcs] resolution.
QIDI's gcode_arcs split every arc by that length alone, 0.1 mm off a 1 mm radius at the stock 1 mm, and divided by zero
on an arc that turned by nothing, which shut Klipper down. These send G-code through Klipper's own dispatcher,
gcode_move, and gcode_arcs, and measure the moves the toolhead gets."""
from __future__ import annotations

import contextlib
import math
import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.klipper.test_step_underrun import toolhead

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


def old_points(points, radius, clockwise, center=(150., 140.)):
    """Where QIDI's code sent the toolhead for the same arc, as many equal turns as its length has mm, rounded up."""
    sweep = turned(points)
    count = math.ceil(math.hypot(radius * sweep, points[-1][2] - points[0][2]))
    start = math.atan2(points[0][1] - center[1], points[0][0] - center[0])
    return [points[0]] + [(center[0] + radius * math.cos(start + sweep * i / count),
                           center[1] + radius * math.sin(start + sweep * i / count), points[0][2], 0.)
                          for i in range(1, count)] + [points[-1]]


def corner_speed(points, accel, clockwise, center=(150., 140.)):
    """The lowest speed Klipper's cornering allows from a straight line into the arc to one out of it, with the stock
    square_corner_velocity of 8."""
    def tangent(point, way):
        x, y = point[0] - center[0], point[1] - center[1]
        scale = (way if clockwise else -way) * 10. / math.hypot(x, y)
        return (point[0] + y * scale, point[1] - x * scale, point[2], 0.)
    path = [tangent(points[0], -1)] + [tuple(p[:3]) + (0.,) for p in points] + [tangent(points[-1], 1)]
    fake = types.SimpleNamespace(max_accel=accel, junction_deviation=8.**2 * (math.sqrt(2.) - 1.) / accel,
                                 max_velocity=1e6, mcr_pseudo_accel=accel, extra_axes=[])
    lowest = math.inf
    moves = [toolhead.Move(fake, a, b, 1e6) for a, b in zip(path, path[1:])]
    for before, move in zip(moves, moves[1:]):
        before.max_start_v2 = 1e12
        move.calc_junction(before)
        lowest = min(lowest, move.max_start_v2)
    return math.sqrt(lowest)


class ArcTest(unittest.TestCase):
    def test_every_radius_keeps_to_the_error_with_no_more_moves_than_it_needs(self):
        for radius in (.05, .2, .5, 1., 2., 5., 10., 25., 50., 100., 1000.):
            for sweep in (.02, .5 * math.pi, 1.5 * math.pi, 2. * math.pi):
                for clockwise in (True, False):
                    with self.subTest(radius=radius, sweep=sweep, clockwise=clockwise):
                        points = Printer().run(arc(radius, sweep, clockwise))
                        self.assertLess(deviation(points, radius), LIMIT + 2e-5)
                        self.assertAlmostEqual(turned(points), -sweep if clockwise else sweep, delta=3e-4)
                        needed = max(sweep / (2. * math.acos(1. - LIMIT / radius)), sweep * radius)
                        self.assertLessEqual(len(points) - 1, max(math.ceil(needed + 1e-2), 4))

    def test_moves_in_a_full_circle(self):
        counts = [len(Printer().run(arc(radius, 2. * math.pi, True))) - 1
                  for radius in (.001, LIMIT, 1., 2., 5., 10., 20., 25., 50., 100.)]
        self.assertEqual(counts, [4, 4, 20, 29, 45, 63, 126, 158, 315, 629])

    def test_never_longer_lines_a_larger_error_or_a_slower_corner_than_before(self):
        for radius in (.5, 1., 2., 5., 9.9, 10., 10.1, 20., 50., 100.):
            # Lengths on both sides of a whole mm, where the old code's count went up by one
            lengths = [mm + edge for mm in (1, 2, 3, 7, 20) for edge in (-.002, .002, .5)]
            sweeps = [length / radius for length in lengths if length / radius < 6.] + [2. * math.pi]
            for sweep in sweeps:
                for clockwise in (True, False):
                    points = Printer().run(arc(radius, sweep, clockwise))
                    old = old_points(points, radius, clockwise)
                    with self.subTest(radius=radius, length=radius * sweep, clockwise=clockwise):
                        longest, old_longest = (max(math.dist(a[:3], b[:3]) for a, b in zip(line, line[1:]))
                                                for line in (points, old))
                        self.assertLessEqual(longest, old_longest + 2e-5)
                        self.assertGreaterEqual(len(points), len(old))
                        self.assertLess(deviation(points, radius), min(deviation(old, radius), LIMIT) + 2e-5)
                        if radius > 10.:
                            self.assertEqual(len(points), len(old))
                        if len(points) == len(old):
                            # The same lines, so the same speed
                            for new_point, old_point in zip(points, old):
                                self.assertLess(math.dist(new_point[:3], old_point[:3]), 2e-5)
                        elif len(old) > 2:
                            for accel in (500., 5000., 10000., 20000.):
                                self.assertGreater(corner_speed(points, accel, clockwise),
                                                   corner_speed(old, accel, clockwise))

    def test_resolution_is_the_longest_line(self):
        for resolution, moves in ((.5, 252), (1., 126), (2., 89), (10., 89)):
            self.assertEqual(len(Printer(resolution).run(arc(20., 2. * math.pi, True))) - 1, moves)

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
                    points = Printer().run(f"G1 X{x} Y{y} F6000\n{command} {end} {offset} Z30")
                    self.assertEqual([point[2] for point in points], [0., 30.])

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
        for height, moves in ((1.4, 22), (340., 340)):
            points = Printer().run(arc(1.216, 2. * math.pi, True, extra="Z%s" % height))
            self.assertEqual(len(points) - 1, moves)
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
