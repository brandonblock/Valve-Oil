"""The external spool's load, LOAD_FILAMENT_CONTROL SLOT=16 or M604. While it waits for filament, QIDI's step sends
FLOW_RETRY from a timer that doesn't take Klipper's G-code lock. It ran in the middle of a resumed print's moves, and
any error in it shut Klipper down. Nothing sent while it waits may do either."""
from __future__ import annotations

import itertools

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

PRINTERS = (*FIRMWARE, "q2")
LOADS = ("M604", "LOAD_FILAMENT_CONTROL SLOT=16")
RESUMES = ("RESUME", "RESUME_PRINT", "TRY_RESUME_PRINT")
JOB = "G1 X100 Y100 F6000\nPAUSE\n" + "G1 X110 Y100\nG1 X100 Y100\n" * 5


def no_box():
    return BoxSetup()


def with_box(enable_box=0):
    """1A ran out past the hub, so nothing is at the hub or the toolhead. Use QIDI Box is off for the external spool."""
    return BoxSetup(boxes=1, enable_box=enable_box, loaded_slot="slot0", current_tool=0,
                    tools={tool: "slot%d" % (tool,) for tool in range(4)}, inlets=frozenset({"slot1", "slot2"}))


class ExternalLoadTests(checks.FlowTestCase):
    def paused(self, printer_id, setup=no_box, load="M604"):
        """A paused print with an empty toolhead whose external spool's load waits for filament."""
        printer = FlowPrinter(printer_id, box=setup(), filament_detected=True)
        printer.start_print(JOB)
        self.empty(printer)
        printer.command(load)
        self.assert_waiting(printer)
        return printer

    def empty(self, printer):
        printer.vendor.hub_slot = None
        printer.set_filament_detected(False)

    def settle(self, printer, seconds):
        printer.reactor.advance(printer.reactor.monotonic() + seconds)
        self.assertFalse(printer.is_shutdown(), printer.shutdown_message)

    def task(self, printer):
        return printer.status("multi_color_controller")["task"]

    def assert_waiting(self, printer):
        self.assertFalse(printer.is_shutdown(), printer.shutdown_message)
        self.assertTrue(self.task(printer)["is_paused"])
        self.assertIn("EXT_LOAD", self.task(printer)["current_queue"])

    def pushed(self, printer, first):
        return sum(max(0., out) for _, out in list(checks.pushed_out(printer.toolhead.moves))[first:])

    def test_a_paused_print_resumes_only_once_the_load_is_done(self):
        for printer_id, setup, load in itertools.product(PRINTERS, (no_box, with_box), LOADS):
            with self.subTest(printer=printer_id, setup=setup.__name__, load=load):
                printer = self.paused(printer_id, setup, load)
                self.settle(printer, 12.)
                printer.set_filament_detected(True)
                moves = len(printer.toolhead.moves)
                for resume in RESUMES:
                    with self.assertRaisesRegex(printer.command_error, "still loading"):
                        printer.command(resume)
                self.assertEqual(len(printer.toolhead.moves), moves)
                self.assertTrue(printer.status("pause_resume")["is_paused"])
                self.settle(printer, 120.)
                self.assertEqual(self.task(printer)["current_queue"], [])
                self.assertEqual(printer.status("extruder")["target"], 0)
                self.assertTrue(printer.status("pause_resume")["is_paused"])
                self.assertEqual(printer.variables()["last_load_slot"], "slot16")
                checks.assert_purges_only_at_the_chute(self, printer, moves, len(printer.toolhead.moves))
                printer.command("RESUME")
                self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_a_stopped_or_failed_load_doesnt_hold_the_resume(self):
        for printer_id in PRINTERS:
            with self.subTest("stopped", printer=printer_id):
                printer = self.paused(printer_id)
                printer.command("FLOW_STOP")
                printer.set_filament_detected(True)
                printer.command("RESUME")
                self.settle(printer, 30.)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
            with self.subTest("failed", printer=printer_id):
                printer = self.paused(printer_id)
                self.fail_the_wipe(printer)
                self.assertTrue(printer.status("pause_resume")["is_paused"])
                printer.command("RESUME")
                self.settle(printer, 30.)
                self.assertEqual(printer.status("print_stats")["state"], "complete")

    def fail_the_wipe(self, printer):
        """The load's own G-code fails in QIDI's timer, which shut Klipper down."""
        self.expect_errors("vo_box_flow_recovery: ", "the load's failure is logged")
        failures = []

        def fail(gcmd):
            failures.append(gcmd)
            raise gcmd.error("Extrude below minimum temp")
        heat = printer.gcode.register_command("MOVE_TO_TRASH", None)
        printer.gcode.register_command("MOVE_TO_TRASH", fail)
        printer.set_filament_detected(True)
        self.settle(printer, 30.)
        printer.gcode.register_command("MOVE_TO_TRASH", None)
        printer.gcode.register_command("MOVE_TO_TRASH", heat)
        self.assertEqual(len(failures), 1, "a load that failed was retried")

    def retried(self, printer, first):
        return [move for move in printer.toolhead.moves[first:] if "FLOW_RETRY" in move.stack]

    def fail_unexpectedly(self, printer):
        """QIDI's step raises an error of its own, not a command error, in the timer."""
        self.expect_errors("vo_box_flow_recovery: ", "the load's failure is logged")
        steps = printer.vendor.controller.task_queue_manager.method_map
        step = self.task(printer)["current_step"]
        load = steps[step]

        def fail(*args, **kwargs):
            raise KeyError("slot16")
        steps[step] = fail
        printer.set_filament_detected(True)
        self.settle(printer, 30.)
        steps[step] = load

    def test_an_unexpected_error_in_a_load_between_prints_doesnt_shut_klipper_down(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=no_box(), filament_detected=False)
                printer.idle()
                printer.command("M604")
                self.fail_unexpectedly(printer)
                printer.command("FLOW_RETRY")
                self.settle(printer, 30.)
                self.assertEqual(self.task(printer)["current_queue"], [])

    def test_a_failed_load_isnt_retried_in_the_resumed_print(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.paused(printer_id)
                self.fail_the_wipe(printer)
                moves = len(printer.toolhead.moves)
                error = self.during_the_print(printer, "FLOW_RETRY", lambda: printer.command("RESUME"))
                self.assertIn("Pause the print first", error or "it ran")
                self.assertEqual(self.retried(printer, moves), [])
                self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_a_timer_left_from_a_stopped_load_runs_nothing_by_itself(self):
        """Stop, then Load again within the 5 s, leaves two of QIDI's timers, and the second finds the load failed."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.paused(printer_id)
                printer.command("FLOW_STOP")
                printer.command("M604")
                self.assert_waiting(printer)
                self.fail_the_wipe(printer)
                moves = len(printer.toolhead.moves)
                printer.command("RESUME")
                self.settle(printer, 30.)
                self.assertEqual(self.retried(printer, moves), [])
                self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_qidis_retry_waits_for_the_command_that_is_running(self):
        """The Q2's M109 is a macro, and the retry's M109 inside another one shut Klipper down."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=no_box(), filament_detected=False)
                printer.idle()
                printer.command("LOAD_FILAMENT_CONTROL SLOT=16")
                self.assert_waiting(printer)
                printer.set_filament_detected(True)
                moves = len(printer.toolhead.moves)
                during = []
                printer.gcode.register_command("TEST_MOVES", lambda gcmd: during.append(self.pushed(printer, moves)))
                printer.command("G4 P20000\nM400\nM109 S250\nG4 P20000\nM400\nTEST_MOVES")
                self.assertEqual(during, [0], "the load ran inside another command")
                self.settle(printer, 120.)
                self.assertEqual(self.task(printer)["current_queue"], [])
                self.assertGreater(self.pushed(printer, moves), 100)

    def test_a_print_started_while_the_load_waits_stops_it(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=no_box(), filament_detected=False)
                printer.idle()
                printer.command("M604")
                self.assert_waiting(printer)
                printer.set_filament_detected(True)
                moves = len(printer.toolhead.moves)
                printer.start_print("G1 X100 Y100 F6000\n" + "G4 P2000\nG1 X101 Y100\nG1 X100 Y100\n" * 10)
                self.settle(printer, 30.)
                self.assertEqual(self.task(printer)["current_queue"], [])
                self.assertEqual(self.pushed(printer, moves), 0)
                self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_cancelling_the_print_stops_the_load_and_turns_the_nozzle_off(self):
        for printer_id, setup in itertools.product(PRINTERS, (no_box, with_box)):
            with self.subTest(printer=printer_id, setup=setup.__name__):
                printer = self.paused(printer_id, setup)
                printer.command("CANCEL_PRINT")
                self.settle(printer, 20.)
                self.assertEqual(self.task(printer)["current_queue"], [])
                self.assertEqual(printer.status("extruder")["target"], 0)

    def during_the_print(self, printer, script, start):
        """The error of the operator's SCRIPT, sent once between two of the file's lines after START."""
        sent = []

        def at_point(point):
            if point.kind == "line" and not sent:
                # The operator's script gets the G-code lock between two of the file's lines.
                sdcard = printer.lookup_object("virtual_sdcard")
                sent.append(None)
                sdcard.cmd_from_sd = False
                try:
                    printer.lookup_object("webhooks").call("gcode/script", script=script)
                except printer.command_error as e:
                    sent[0] = str(e)
                finally:
                    sdcard.cmd_from_sd = True
        printer.reactor.scheduler = at_point
        try:
            start()
        finally:
            printer.reactor.scheduler = None
        self.assertTrue(sent, "the script wasn't sent")
        return sent[0]

    def test_no_load_starts_while_a_print_runs(self):
        for printer_id, load in itertools.product(PRINTERS, (*LOADS, "LOAD_FILAMENT_CONTROL SLOT=1")):
            with self.subTest(printer=printer_id, load=load):
                printer = FlowPrinter(printer_id, box=with_box(), filament_detected=True)
                error = self.during_the_print(
                    printer, load, lambda: printer.start_print("G1 X100 Y100 F6000\nG1 X110 Y100\nG1 X100 Y100"))
                self.assertIn("Pause the print first", error or "it ran")
                self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_a_paused_print_with_the_box_on_refuses_the_load(self):
        """The resume would load the tool's Box slot onto the external spool's filament."""
        for printer_id, load in itertools.product(PRINTERS, LOADS):
            with self.subTest(printer=printer_id, load=load):
                printer = FlowPrinter(printer_id, box=with_box(enable_box=1), filament_detected=True)
                printer.start_print(JOB)
                self.empty(printer)
                moves = len(printer.toolhead.moves)
                with self.assertRaisesRegex(printer.command_error, "Use QIDI Box is on"):
                    printer.command(load)
                self.assertEqual(len(printer.toolhead.moves), moves)
                self.assertEqual(self.task(printer)["current_queue"], [])
                self.assertEqual(printer.variables()["last_load_slot"], "slot0")
