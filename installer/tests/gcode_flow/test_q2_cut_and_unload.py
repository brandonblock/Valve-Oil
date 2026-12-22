"""The Q2's cold cut between prints: every printer's cut with QIDI's Q2 positions at the front-left cutter, run through
Valve Oil's cold cut. M603 and M604 are every printer's, in test_box_flows."""
from __future__ import annotations

import unittest

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

CHUTE = (85., 287.5)
# The fastest X/Y travel in QIDI's Q2 macros, 500 mm/s in its PRINT_START, which Valve Oil holds the Q2's top speed to.
QIDI_TOP_SPEED = 500.


class Q2CutAndUnloadTests(checks.FlowTestCase):
    def printer(self, box, at, homed):
        printer = FlowPrinter("q2", box=box)
        printer.idle(at=at, homed=homed)
        printer.toolhead.extruder.heater.targets.clear()
        return printer

    def assert_z_never_homed(self, printer):
        self.assertEqual([c.line for c in printer.trace
                          if c.name.upper().startswith("G28") and "Z" in c.line.upper().split()[1:]], [])
        self.assertNotIn("_CG28", [c.name.upper() for c in printer.trace])
        self.assertNotIn("z", printer.toolhead.homed)

    def assert_x_moves_in_front_of_the_pocket(self, printer):
        """Behind Y270 the toolhead fits only in line with the chute, so the cut enters and leaves the pocket
        along Y."""
        for move in printer.toolhead.moves:
            if move.start[0] != move.end[0]:
                self.assertLessEqual(max(move.start[1], move.end[1]), 270., move)
        checks.assert_rear_moves_around_the_chute(self, printer)

    def test_the_cut_presses_once_cold_and_never_homes_z(self):
        """VO_CUT_FILAMENT with the nozzle cold and Z not homed, from the chute's pocket and from over the bed. One
        press to X-0.5, the 4 mm pull-back every printer's cut makes, no faster than QIDI's fastest Q2 travel, and
        back out of the cutter to X15."""
        for name, at in (("from the chute", (*CHUTE, 30.)), ("from the bed", (150., 150., 30.))):
            with self.subTest(start=name):
                printer = self.printer(BoxSetup(), at, homed=False)
                printer.toolhead.set_position([*at, 0.], homing_axes=(0, 1))
                printer.trace.clear()
                printer.toolhead.moves.clear()
                printer.command("VO_CUT_FILAMENT")
                checks.assert_no_errors(self, printer)
                self.assert_z_never_homed(printer)
                moves = printer.toolhead.moves
                self.assertEqual(checks.cuts(printer), 1)
                self.assertEqual([t for t in printer.toolhead.extruder.heater.targets if t > 0], [])
                self.assertEqual([move.extrude for move in moves if move.extrude], [-4.])
                self.assertEqual({move.end[2] for move in moves}, {at[2]})
                self.assertEqual(sum(1 for move in moves if move.end[:2] == (-.5, .5) != move.start[:2]), 1)
                self.assertEqual(moves[-1].end[:2], (15., .5))
                self.assertLessEqual(max(move.speed for move in moves), QIDI_TOP_SPEED + 1e-6)
                if at[:2] == CHUTE:
                    # Straight forward out of the pocket, then diagonally to the cutter.
                    self.assertEqual([move.end[:2] for move in moves[:2]], [(CHUTE[0], 270.), (15., .5)])
                self.assert_x_moves_in_front_of_the_pocket(printer)


if __name__ == "__main__":
    unittest.main()
