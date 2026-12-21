"""Klipper starting up with Valve Oil installed: QIDI's startup G-code against the order QIDI's modules get ready
in."""
from __future__ import annotations

import gc
import threading
import unittest
import weakref

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter, close_printers
from installer.tests.gcode_flow.qidi import BoxSetup
from extras.gcode_macro import TemplateWrapper  # Klipper's, on the path printer.py sets up


class StartupTests(checks.FlowTestCase):
    def test_a_slow_start_reads_spool_tags_once_qidis_box_code_is_ready(self):
        """QIDI's INIT_GLOBALS runs INIT_RFID_READ 5 s into Klipper's ready callbacks, and QIDI's Box controller
        takes its saved variables and adapter only in its own ready callback, one of the last. When an earlier
        callback waited past those 5 s the command raised and Klipper shut down until a firmware restart, with or
        without a Box (issue 265). Valve Oil holds the read until the controller is ready."""
        for printer_id in FIRMWARE:
            for name, box in (("no Box", BoxSetup()), ("one Box", BoxSetup(boxes=1, enable_box=1))):
                with self.subTest(printer=printer_id, box=name):
                    printer = FlowPrinter(printer_id, box=box, slow_ready=6.)
                    printer.reactor.advance(printer.reactor.monotonic() + 10.)
                    self.assertFalse(printer.is_shutdown(), printer.shutdown_message)
                    self.assertEqual(printer.responses.errors, [])
                    self.assertEqual(printer.lookup_object("multi_color_controller").rfid_reads, 1)

    def test_startup_gcode_shows_no_errors_on_any_printer(self):
        """A template error in QIDI's or Valve Oil's startup [delayed_gcode] sections shows in the console, so none may
        have one."""
        for printer_id in (*FIRMWARE, "q2"):
            for name, box in (("no Box", BoxSetup()), ("one Box", BoxSetup(boxes=1, enable_box=1))):
                with self.subTest(printer=printer_id, box=name):
                    printer = FlowPrinter(printer_id, box=box)
                    printer.reactor.advance(printer.reactor.monotonic() + 60.)
                    self.assertEqual(printer.responses.errors, [])

    def test_a_closed_printer_stops_its_threads_and_is_collected(self):
        """The harness disconnects a printer as Klipper does when it exits. The USB tag reader's thread, left running,
        kept every printer and its open filament library for the rest of the test process, until one ran out of file
        descriptors."""
        before = set(threading.enumerate())
        first = weakref.ref(FlowPrinter("max4", box=BoxSetup()))
        self.assertTrue(set(threading.enumerate()) - before, "the printer runs a module thread")
        FlowPrinter("max4", box=BoxSetup())  # Klipper's C helper keeps the printer built last
        close_printers()
        self.assertEqual(set(threading.enumerate()) - before, set())
        gc.collect()
        self.assertIsNone(first())


class DelayedGcodeErrorTests(checks.FlowTestCase):
    """A [delayed_gcode] that fails says so in the console once, whether its template or one of its commands failed.
    A template error only reached klippy.log, so an operator's own start-up check failed without a word."""

    SECTION = "_vo_end_fan_cooldown_off"

    def setUp(self):
        super().setUp()
        self.printer = FlowPrinter("max4", box=BoxSetup())
        self.printer.responses.lines.clear()

    def fire(self, script):
        self.expect_errors("delayed_gcode TEST:gcode", "the section's template fails on purpose")
        delayed = self.printer.lookup_object("delayed_gcode " + self.SECTION)
        env = self.printer.lookup_object("gcode_macro").env
        delayed.timer_gcode = TemplateWrapper(self.printer, env, "delayed_gcode TEST:gcode", script)
        self.printer.command(f"UPDATE_DELAYED_GCODE ID={self.SECTION} DURATION=1")
        self.advance(1.5)

    def advance(self, seconds):
        self.printer.reactor.advance(self.printer.reactor.monotonic() + seconds)

    def test_a_template_error_shows_once(self):
        self.fire('{action_raise_error("park position missing")}')
        errors = self.printer.responses.errors
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("delayed_gcode TEST:gcode", errors[0])
        self.assertIn("park position missing", errors[0])
        self.assertFalse(self.printer.is_shutdown())

    def test_a_command_error_shows_once(self):
        self.expect_errors("Unknown gcode_macro variable 'missing'", "the section's command fails on purpose")
        self.fire("SET_GCODE_VARIABLE MACRO=_vo_globals VARIABLE=missing VALUE=1")
        self.assertEqual(self.printer.responses.errors, ["!! Unknown gcode_macro variable 'missing'"])

    def test_a_section_that_repeats_keeps_its_time_until_its_template_fails(self):
        self.fire(f"UPDATE_DELAYED_GCODE ID={self.SECTION} DURATION=5\nRESPOND MSG=tick\n"
                  "{% if printer['gcode_macro _vo_globals'].package_version == 'stop' %}"
                  "{action_raise_error('stopped')}{% endif %}")
        self.advance(10.)
        self.assertEqual(sum("tick" in line for line in self.printer.responses.lines), 3)
        self.printer.command("SET_GCODE_VARIABLE MACRO=_vo_globals VARIABLE=package_version VALUE=\"'stop'\"")
        self.advance(30.)
        self.assertEqual(sum("tick" in line for line in self.printer.responses.lines), 3)
        self.assertEqual(len(self.printer.responses.errors), 1)


if __name__ == "__main__":
    unittest.main()
