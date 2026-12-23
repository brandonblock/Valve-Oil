"""The pauses QIDI's timelapse macros make with Klipper's own PAUSE: TIMELAPSE_RENDER, and TIMELAPSE_TAKE_FRAME with
Park Head on. Valve Oil's RESUME took them for QIDI's PAUSE and went to an earlier pause's position or to 0, a PAUSE
during one was lost, and a hyperlapse's frame or a cancelled print's render resumed a paused print with the nozzle
off."""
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

    def in_timelapse_pause(self, printer, line="TIMELAPSE_RENDER"):
        printer.command(PARK)
        printer.start_print(job(line), nozzle=220.)
        self.assertTrue(self.paused(printer))
        return len(printer.toolhead.moves)

    def assert_stays_paused(self, printer):
        """The picture and the video are done, and the print waits at the chute for the operator."""
        for _ in range(3):
            self.settle(printer, 10.)
            printer.gcode.run_script(FRAME_TAKEN + "\n" + RENDERED)
        self.settle(printer, 10.)
        self.assertTrue(self.paused(printer))
        self.assertEqual(printer.status("print_stats")["state"], "paused")
        self.assertEqual(printer.status("extruder")["target"], 0)

    def assert_resumes(self, printer, first):
        printer.command("RESUME")
        self.settle(printer, 60.)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.status("extruder")["target"], 220.)
        self.assertGreaterEqual(min(move.end[2] for move in printer.toolhead.moves[first:]), HEIGHT)
        checks.assert_no_errors(self, printer)

    def test_a_pause_during_a_timelapses_pause_keeps_the_print_paused(self):
        def test(printer):
            for line, off in itertools.product(("TIMELAPSE_TAKE_FRAME", "TIMELAPSE_RENDER"), (False, True)):
                first = self.in_timelapse_pause(printer, line)
                if off:
                    printer.command("M104 S0")
                printer.command("PAUSE")
                self.assert_stays_paused(printer)
                self.assert_resumes(printer, first)
        self.on_every_printer(test)

    def test_a_picture_whose_timer_waits_behind_the_pause_doesnt_resume_the_print(self):
        """The timer fires while PAUSE holds the G-code lock, after the picture is taken."""
        def test(printer):
            first = self.in_timelapse_pause(printer, "TIMELAPSE_TAKE_FRAME")
            printer.command(FRAME_TAKEN + "\nG4 P3000\nPAUSE")
            self.assert_stays_paused(printer)
            self.assert_resumes(printer, first)
        self.on_every_printer(test)

    def test_a_runout_during_a_timelapses_pause_keeps_the_print_paused(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id, {})
                first = self.in_timelapse_pause(printer, "TIMELAPSE_TAKE_FRAME")
                printer.set_filament_detected(False)
                printer.gcode.run_script("VO_FILAMENT_SENSOR_RUNOUT")
                self.assert_stays_paused(printer)
                printer.set_filament_detected(True)
                self.assert_resumes(printer, first)

    def test_resuming_with_no_filament_or_a_cold_nozzle_doesnt_print_like_that(self):
        for printer_id in PRINTERS:
            with self.subTest("no filament", printer=printer_id):
                printer = self.printer(printer_id, {})
                first = self.in_timelapse_pause(printer)
                printer.set_filament_detected(False)
                printer.command("RESUME")
                self.assertIn("load filament", "\n".join(printer.responses.lines))
                self.assert_stays_paused(printer)
                printer.set_filament_detected(True)
                self.assert_resumes(printer, first)
            with self.subTest("nozzle off", printer=printer_id):
                printer = self.printer(printer_id, {})
                first = self.in_timelapse_pause(printer)
                printer.command("M104 S0")
                self.settle(printer, 5.)
                self.assert_resumes(printer, first)

    def test_a_cancelled_prints_timelapse_doesnt_resume_the_next_print(self):
        def test(printer):
            for line in ("TIMELAPSE_TAKE_FRAME", "TIMELAPSE_RENDER"):
                self.in_timelapse_pause(printer, line)
                printer.command("CANCEL_PRINT")
                self.settle(printer, 5.)
                self.assertFalse(self.paused(printer))
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                self.assertEqual(printer.status("extruder")["target"], 0)
                checks.assert_no_errors(self, printer)
                printer.start_print(job("PAUSE"), nozzle=220.)
                first = len(printer.toolhead.moves)
                self.assert_stays_paused(printer)
                self.assert_resumes(printer, first)
        self.on_every_printer(test)

    def test_cancelling_in_the_first_pause_since_klipper_started(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup(), filament_detected=True)
                printer.idle()
                self.in_timelapse_pause(printer)
                printer.command("CANCEL_PRINT")
                self.settle(printer, 5.)
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                checks.assert_no_errors(self, printer)

    def test_a_pause_or_resume_sent_before_the_picture_macro_ends(self):
        """The macro waits for its park move with the G-code lock held, and the print loop still runs once it ends."""
        def test(printer):
            for command in ("PAUSE", "RESUME"):
                printer.command(PARK)
                sent, errors = [], []

                def send(eventtime):
                    try:
                        printer.gcode.run_script(command)
                    except printer.command_error as e:
                        errors.append(str(e))

                def queue_it(gcmd):
                    if not sent:
                        sent.append(command)
                        printer.reactor.register_callback(send)
                printer.gcode.register_command("TEST_QUEUE", None)
                printer.gcode.register_command("TEST_QUEUE", queue_it)
                first = len(printer.toolhead.moves)
                printer.start_print(job("TEST_QUEUE\nTIMELAPSE_TAKE_FRAME"), nozzle=220.)
                self.settle(printer, 30.)
                self.assertEqual(errors, [])
                if command == "PAUSE":
                    self.assert_stays_paused(printer)
                    self.assert_resumes(printer, first)
                else:
                    printer.gcode.run_script(FRAME_TAKEN)
                    self.settle(printer, 60.)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.on_every_printer(test)

    def test_the_video_made_after_print_end_moves_nothing(self):
        """The motors are off by then, and QIDI's PAUSE homes Z, onto the finished part. An end G-code of the
        operator's own can turn the motors off with the nozzle still on."""
        def test(printer):
            for end, command in itertools.product(("PRINT_END", "M84"), ("PAUSE", "RESUME")):
                printer.start_print(job("M400") + f"\n{end}\nTIMELAPSE_RENDER\nM104 S0\n", nozzle=220.)
                self.assertTrue(self.paused(printer))
                moves = len(printer.toolhead.moves)
                printer.command(command)
                self.settle(printer, 5.)
                self.assertEqual(self.paused(printer), command == "PAUSE")
                printer.gcode.run_script(RENDERED)
                self.settle(printer, 10.)
                self.assertFalse(self.paused(printer))
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual([move for move in printer.toolhead.moves[moves:] if move.start != move.end], [])
                self.assertEqual(printer.status("extruder")["target"], 0)
        self.on_every_printer(test)

    def test_the_operator_can_pause_and_resume_a_picture_before_the_nozzle_heats(self):
        """A hyperlapse takes its first picture as the print starts."""
        start = "SET_PRINT_MAIN_STATUS MAIN_STATUS=print_start\nTIMELAPSE_TAKE_FRAME\nM109 S220\n" + job("M400")

        def test(printer):
            printer.command(PARK)
            printer.start_print(start, nozzle=0.)
            self.assertTrue(self.paused(printer))
            printer.command("RESUME")
            self.assertFalse(self.paused(printer))
            self.settle(printer, 60.)
            self.assertEqual(printer.status("print_stats")["state"], "complete")
            checks.assert_no_errors(self, printer)
            printer.start_print(start, nozzle=0.)
            self.assertTrue(self.paused(printer))
            printer.command("PAUSE")
            self.assert_stays_paused(printer)
        self.on_every_printer(test)

    def test_a_print_file_line_that_takes_a_picture_and_pauses_goes_on(self):
        for printer_id, command in itertools.product(PRINTERS, ("PAUSE", "RESUME")):
            with self.subTest(printer=printer_id, command=command):
                printer = self.printer(printer_id, {})
                printer.command(PARK)
                printer.gcode.register_command("TEST_PICTURE", lambda gcmd: printer.gcode.run_script_from_command(
                    "TIMELAPSE_TAKE_FRAME\n" + command))
                printer.start_print(job("TEST_PICTURE"), nozzle=220.)
                self.settle(printer, 3.)
                printer.gcode.run_script(FRAME_TAKEN)
                self.settle(printer, 60.)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                checks.assert_no_errors(self, printer)

    def test_a_timelapse_that_cant_resume_leaves_the_print_where_it_is_and_cancels(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id, {})
                first = self.in_timelapse_pause(printer)
                sdcard = printer.lookup_object("virtual_sdcard")
                resume = sdcard.do_resume

                def busy():
                    raise printer.command_error("SD busy")
                sdcard.do_resume = busy
                with self.assertRaisesRegex(printer.command_error, "SD busy"):
                    printer.command("RESUME")
                sdcard.do_resume = resume
                self.assertTrue(self.paused(printer))
                self.assertEqual([move for move in printer.toolhead.moves[first:] if move.start != move.end], [])
                printer.command("CANCEL_PRINT")
                self.settle(printer, 5.)
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")

    def test_a_runout_during_a_picture_starts_the_pause_alert(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id, {})
                self.in_timelapse_pause(printer, "TIMELAPSE_TAKE_FRAME")
                printer.set_filament_detected(False)
                printer.gcode.run_script("VO_FILAMENT_SENSOR_RUNOUT")
                self.settle(printer, 30.)
                self.assertEqual(printer.status("vo_load_alert")["pause"]["reason"], "external_runout")
