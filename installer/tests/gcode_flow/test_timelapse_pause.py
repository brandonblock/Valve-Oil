"""The pauses QIDI's timelapse macros make with Klipper's own PAUSE: TIMELAPSE_RENDER, and TIMELAPSE_TAKE_FRAME with
Park Head on. Valve Oil's RESUME took them for QIDI's PAUSE and went to an earlier pause's position or to 0, and a
hyperlapse's frame resumed a paused print with the nozzle off."""
from __future__ import annotations

import itertools

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.gcode_flow.test_box_flows import LOADED

PRINTERS = (*FIRMWARE, "q2")
SETUPS = (("no Box", {}), ("Box", LOADED))
PARK = "_SET_TIMELAPSE_SETUP ENABLE=True PARK_ENABLE=True PARK_POS=center"
# Moonraker's timelapse component sends these when the picture is taken and the video is made.
FRAME_TAKEN = "SET_GCODE_VARIABLE MACRO=TIMELAPSE_TAKE_FRAME VARIABLE=takingframe VALUE=False"
RENDERED = "SET_GCODE_VARIABLE MACRO=TIMELAPSE_RENDER VARIABLE=render VALUE=False"
HEIGHT = 40.


def job(line):
    return "\n".join(["G1 X140 Y150 F12000", f"G1 Z{HEIGHT:g} F600", "G1 X141 Y150 E0.5 F3000", line]
                     + [f"G1 X{150 + i % 10} Y150 E0.1 F3000" for i in range(40)])


class TimelapsePauseTests(checks.FlowTestCase):
    def printer(self, printer_id, box):
        """A printer whose last print was paused and resumed at Z2, which leaves that height saved."""
        printer = FlowPrinter(printer_id, box=BoxSetup(**box), filament_detected=True)
        printer.idle()
        printer.start_print("G1 X100 Y100 Z2 F6000\nPAUSE\nG1 X110 Y100\nG1 X100 Y100", nozzle=220.)
        printer.command("RESUME")
        self.settle(printer, 5.)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        return printer

    def settle(self, printer, seconds):
        printer.reactor.advance(printer.reactor.monotonic() + seconds)
        self.assertFalse(printer.is_shutdown(), printer.shutdown_message)

    def paused(self, printer):
        return printer.status("pause_resume")["is_paused"]

    def on_every_printer(self, test):
        for printer_id, (name, box) in itertools.product(PRINTERS, SETUPS):
            with self.subTest(printer=printer_id, box=name):
                test(self.printer(printer_id, box))

    def assert_goes_straight_on(self, printer, first):
        """RESUME goes back to the print's height and finishes it, without a wipe, a purge, or a move below it."""
        printer.command("RESUME")
        self.settle(printer, 60.)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.status("extruder")["target"], 220.)
        moves = printer.toolhead.moves[first:]
        self.assertGreaterEqual(min(move.end[2] for move in moves), HEIGHT)
        self.assertLess(max(move.end[1] for move in moves), 175.)
        checks.assert_no_errors(self, printer)

    def test_resuming_before_the_video_is_made_goes_straight_on(self):
        def test(printer):
            printer.start_print(job("TIMELAPSE_RENDER"), nozzle=220.)
            self.assertTrue(self.paused(printer))
            self.assert_goes_straight_on(printer, len(printer.toolhead.moves))
            # The video is made later, and changes nothing.
            moves = len(printer.toolhead.moves)
            printer.gcode.run_script(RENDERED)
            self.settle(printer, 10.)
            self.assertEqual(len(printer.toolhead.moves), moves)
        self.on_every_printer(test)

    def test_resuming_during_a_parked_picture_goes_straight_on(self):
        def test(printer):
            printer.command(PARK)
            printer.start_print(job("TIMELAPSE_TAKE_FRAME"), nozzle=220.)
            self.assertTrue(self.paused(printer))
            self.assert_goes_straight_on(printer, len(printer.toolhead.moves))
        self.on_every_printer(test)

    def test_the_timelapse_still_resumes_the_print_by_itself(self):
        def test(printer):
            printer.command(PARK)
            for line, done in (("TIMELAPSE_TAKE_FRAME", FRAME_TAKEN), ("TIMELAPSE_RENDER", RENDERED)):
                printer.start_print(job(line), nozzle=220.)
                self.settle(printer, 5.)
                self.assertTrue(self.paused(printer))
                printer.gcode.run_script(done)
                self.settle(printer, 60.)
                self.assertEqual(printer.status("print_stats")["state"], "complete", line)
        self.on_every_printer(test)

    def test_a_hyperlapse_leaves_a_paused_print_paused(self):
        """Its timer goes on through the pause, and RESUME then resumes as after any PAUSE."""
        def test(printer):
            printer.command(PARK)
            printer.start_print("HYPERLAPSE ACTION=START CYCLE=30\n" + job("PAUSE"), nozzle=220.)
            printer.gcode.run_script(FRAME_TAKEN)
            self.settle(printer, 2.)
            self.assertTrue(self.paused(printer))
            moves = len(printer.toolhead.moves)
            for _ in range(10):
                self.settle(printer, 10.)
                printer.gcode.run_script(FRAME_TAKEN)
            self.assertTrue(self.paused(printer))
            self.assertEqual(len(printer.toolhead.moves), moves, "a picture moved the paused print's toolhead")
            self.assertEqual(printer.status("extruder")["target"], 0)
            printer.command("HYPERLAPSE ACTION=STOP")
            printer.command("RESUME")
            self.settle(printer, 60.)
            self.assertEqual(printer.status("print_stats")["state"], "complete")
            self.assertEqual(printer.status("extruder")["target"], 220.)
            checks.assert_no_errors(self, printer)
        self.on_every_printer(test)
