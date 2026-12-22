"""vo_measure_z_offset's calculation. A wrong result drives the nozzle into the plate or prints in the air, so a line
it can't trust must be refused. The measurement on each printer is in gcode_flow/test_measure_z_offset.py."""
from __future__ import annotations

import tempfile
import unittest

from installer.tests.klipper_fakes import load_extra

measure = load_extra("measure_z_offset")
FRACTIONS = (.06, .19, .32, .45, .58, .71, .84, .95)
DOWN = [.38 - .26 * f for f in FRACTIONS]
FLAT = [.25] * 8
# Touches on a Plus 5 with a 0.4 mm nozzle, 2026-12-22, um: each line's plate before drawing, the line after, and the
# two bare points beside it before and after. PLA was drawn at 220 C and PETG at 245 C.
PLA = (
    ((119, 99, 103, 83, 93, 77, 64, 49), (424, 373, 342, 293, 259, 209, 178, 130), (94, 79), (74, 73)),
    ((90, 102, 95, 71, 59, 81, 90, 66), (400, 375, 340, 288, 245, 238, 199, 158), (88, 64), (85, 62)),
    ((102, 95, 81, 56, 42, 45, 64, 28), (401, 374, 327, 282, 240, 206, 186, 130), (76, 57), (66, 48)),
    ((87, 72, 66, 61, 35, 62, 41, 44), (381, 355, 320, 277, 225, 220, 175, 141), (43, 52), (45, 45)),
)
PETG = (
    ((93, 71, 100, 73, 78, 77, 66, 72), (380, 346, 331, 292, 258, 221, 185, 161), (87, 74), (83, 68)),
    ((113, 105, 92, 98, 92, 99, 94, 61), (400, 370, 336, 302, 265, 241, 202, 177), (90, 88), (90, 84)),
    ((104, 115, 98, 107, 100, 98, 94, 115), (407, 381, 335, 318, 280, 243, 220, 204), (119, 117), (115, 113)),
    ((125, 119, 125, 109, 98, 112, 128, 121), (419, 386, 362, 323, 279, 256, 239, 203), (125, 126), (128, 120)),
)
# The module's own lines on the same printer in the same PETG, from VO_MEASURE_Z_OFFSET and from a print's start.
ASKED = [measure.height_at(measure.RECIPES[.4], p) for p in measure.POINTS]
MODULE = (
    ((78, 85, 64, 65, 66, 64, 58, 65), (328, 314, 265, 248, 213, 182, 155, 138), (83, 75), (64, 55)),
    ((102, 98, 83, 84, 78, 100, 81, 92), (346, 335, 290, 260, 234, 217, 181, 163), (117, 103), (82, 85)),
)


def gap(line, asked=DOWN):
    return measure.gap_error(asked, *([v / 1000. for v in values] for values in line))


def drawn(error=.04, plate=.05, change=lambda i, top: top, moved=0.):
    """A line drawn over a flat plate, with `change` applied to each touch of it."""
    tops = [change(i, plate + a - error + moved) for i, a in enumerate(DOWN)]
    return measure.gap_error(DOWN, [plate] * 8, tops, [plate] * 2, [plate + moved] * 2)


class GapErrorTests(unittest.TestCase):
    def test_the_recorded_lines_agree_with_the_offset_the_operator_prints_with(self):
        """The operator's first layers look right at 0.039 mm for the PLA and 0.057 mm for the PETG, the saved offset
        plus QIDI's temperature compensation. Every line has to land near it."""
        for name, lines, printed in (("PLA", PLA, .039), ("PETG", PETG, .057)):
            for i, line in enumerate(lines):
                with self.subTest(filament=name, line=i + 1):
                    self.assertAlmostEqual(gap(line), printed, delta=.015)

    def test_the_printers_own_measurements_are_used_and_repeat(self):
        """The plate beside the second line read 0.035 mm lower afterwards, and the line was still a good one."""
        first, second = (gap(line, ASKED) for line in MODULE)
        self.assertAlmostEqual(first, .046, delta=.002)
        self.assertAlmostEqual(second, .036, delta=.002)

    def test_the_plate_moving_evenly_doesnt_change_the_result(self):
        self.assertAlmostEqual(drawn(), .04)
        self.assertAlmostEqual(drawn(moved=-.03), .04)

    def test_two_bad_touches_dont_change_the_result(self):
        """On the printer a few touches were off by up to 0.22 mm, and one line's end curled up."""
        self.assertAlmostEqual(drawn(change=lambda i, top: top + (.2 if i > 5 else 0.)), .04, delta=.001)

    def test_a_line_that_cant_be_trusted_is_refused(self):
        lines = {
            "missing": dict(change=lambda i, top: .05),
            "a blob dragged along at one height": dict(change=lambda i, top: .35),
            "a clog partway": dict(change=lambda i, top: top if i < 3 else .05),
            "lifted along half its length": dict(change=lambda i, top: top + (.15 if i % 2 else 0.)),
            "squashed by the touch": dict(change=lambda i, top: .05 + (top - .05) * .5),
            "the plate moved": dict(moved=.08),
        }
        for name, line in lines.items():
            with self.subTest(name), self.assertRaises(measure.NotMeasured):
                drawn(**line)


START = """G90
G1 Z10 F600
M1006 Z9.97
_VO_PRIME_LINE_START X=100 Y=90 MIN_X=0 MAX_X=320 LENGTH=45 F=20000
M83
G92 E0
G1 Z0.2
G1 X60 E20
M82
SET_PRINT_MAIN_STATUS MAIN_STATUS=printing
"""


class PrintFileTests(unittest.TestCase):
    """The test line goes where the print isn't, so a first layer read too small puts it under the part."""

    def read(self, text, **options):
        with tempfile.TemporaryFile() as file:
            file.write(text.encode())
            file.flush()
            return measure.read_first_layer(file.fileno(), 0, lambda: None, **options)

    def assert_reads(self, body, low, high, raised=.03):
        got = self.read(START + body)
        self.assertIsNotNone(got)
        self.assertAlmostEqual(got[0], raised)
        self.assertEqual(got[1], 90.)
        for want, value in zip((*low, *high), (*got[2], *got[3])):
            self.assertAlmostEqual(value, want, places=3)

    def test_it_reads_the_first_layer_only(self):
        """Not the prime line, travels, wipes, or the second layer, whose overhangs can be larger."""
        self.assert_reads("M83\nG1 Z.6\nG1 X100 Y100\nG1 Z.2\nG1 X120 E1\nG1 Y130 E1\nG1 X200 Y200\nG1 X10 E-.5\n"
                          "G1 E.5\nG1 Z.4\nG1 X100 Y100\nG1 X300 Y300 E9\n", (100, 100), (120, 130))

    def test_it_follows_absolute_extrusion_and_relative_moves(self):
        self.assert_reads("G92 E0\nG1 X100 Y100 Z.2\nG1 X120 E1\nG1 X150 E.5\nG92 E0\nG91\nG1 X10 Y20\nM83\nG1 X5 E1\n",
                          (100, 100), (165, 120))

    def test_an_arc_counts_as_far_as_it_bulges(self):
        """Arc fitting writes a round part's edge as a few arcs, whose ends alone miss most of it."""
        half = "G1 X100 Y100 Z.2\nM83\n%s X120 Y100 I10 J0 E1\n"
        self.assert_reads(half % "G2", (100, 100), (120, 110))
        self.assert_reads(half % "G3", (100, 90), (120, 100))
        self.assert_reads("G1 X100 Y100 Z.2\nM83\nG3 X100 Y100 I10 J0 E1\n", (100, 90), (120, 110))

    def test_a_file_that_doesnt_show_its_first_layer_gives_none(self):
        self.assertIsNone(self.read("G1 X10 Y10 Z.2\nG1 X20 E1\n"))
        self.assertIsNone(self.read(START))
        self.assertIsNone(self.read(START + "M83\nG1 X1 Y1 Z.2\n" + "G1 X2 E1\nG1 X1 E1\n" * 9000, limit=65536))

    def test_the_settings_come_from_the_slicers_own_list(self):
        """The start G-code's text is in that list too."""
        with tempfile.TemporaryFile() as file:
            file.write(b"G1 X1\n" * 60000 + b"; machine_start_gcode = ; nozzle_diameter = 0.8\\n\n"
                       b"; nozzle_diameter = 0.6\n; print_sequence = by layer\n")
            file.flush()
            self.assertEqual(measure.read_settings(file.fileno(), ("nozzle_diameter", "print_sequence", "brim_width")),
                             {"nozzle_diameter": "0.6", "print_sequence": "by layer"})


if __name__ == "__main__":
    unittest.main()
