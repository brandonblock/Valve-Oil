"""Timed QIDI Box heat (vo_box_heat) through whole prints, cancels, and the idle timeout, on every printer.

QIDI's timed drying turned every slot of the Box every 5 minutes with RUN_STEPPER and G4 P5000, and a turn during
print start's Z homing shut Klipper down (operator klippy.log, 2026-11-23). Valve Oil runs QIDI's drying commands as
Box heat that turns off after a time, so a print and a timed heat run together."""
from __future__ import annotations

import time
import unittest

from installer.runtime.locking import acquire
from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

HOUR = 3600.
# Box 2 heats with no time.
PLAIN_HEAT = "SET_HEATER_TEMPERATURE HEATER=heater_box2 TARGET=45"


class BoxHeatTests(checks.FlowTestCase):
    def printer(self, printer_id):
        box = BoxSetup(boxes=2, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)
        printer = FlowPrinter(printer_id, box=box)
        printer.set_filament_detected(True)
        printer.gcode.register_command("_TEST_CANCEL",
                                       lambda gcmd: printer.gcode.run_script_from_command("CANCEL_PRINT"))
        return printer

    def job(self, printer, *, middle=(), end=None):
        """The QIDI Studio pack's start G-code, a few moves with `middle` among them, then its end G-code (only the
        QIDI Studio pack's expands here) or `end`."""
        start = slicer.print_from_start("qidistudio", printer.printer_id, filaments=[slicer.Filament()], tool=0)
        if end is None:
            end = slicer.expand(slicer.pack_file("qidistudio", printer.printer_id, "end.gcode"),
                                {"max_print_height": 200, "max_layer_z": 10, "current_extruder": 0}).split("\n")
        lines = start.text.split("\n") + ["G1 X155 Y150 E0.5 F3000", *middle, "G1 X160 Y150 E0.5 F3000"]
        return "\n".join(lines + list(end)) + "\n"

    def target(self, printer, box):
        return printer.status("heater_generic heater_box%d" % box)["target"]

    def end_times(self, printer):
        return printer.status("vo_box_heat")["end_times"]

    def assert_timed_heat_kept(self, printer, end):
        """Box 1 still heats at 50 °C on its timer, Box 2's plain heat is off, and QIDI's drying never ran."""
        self.assertEqual((self.target(printer, 1), self.target(printer, 2)), (50., 0.))
        self.assertEqual(self.end_times(printer), [end, None])
        self.assertEqual(printer.vendor.qidi_drying, [])

    def test_the_installer_lock_still_refuses_a_drying_start_and_valve_oil_runs_it_otherwise(self):
        """vo_print_guard wraps whatever handles the drying commands at klippy:ready, so it has to come after
        vo_box_heat takes them from QIDI: vo-macros/*.cfg loads box_heat.cfg before print_guard.cfg."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                with acquire(printer.root / ".vo_installer.lock"), \
                        self.assertRaisesRegex(printer.command_error, "installer is running"):
                    printer.run("BOX_START_DRYING BOX=1 TEMP=50 TIME=8")
                self.assertEqual((self.target(printer, 1), self.end_times(printer)), (0., [None, None]))
                printer.run("BOX_START_DRYING BOX=1 TEMP=50 TIME=8")
                self.assertEqual(self.target(printer, 1), 50.)
                self.assertIsNotNone(self.end_times(printer)[0])
                self.assertEqual(printer.vendor.qidi_drying, [])

    def test_a_print_starts_and_ends_while_a_box_heats_on_a_timer(self):
        """The print runs whole, and its end leaves Box 1's timed heat alone and turns Box 2's plain heat off."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                printer.run(f"BOX_START_DRYING BOX=1 TEMP=50 TIME=8\n{PLAIN_HEAT}")
                end = self.end_times(printer)[0]
                self.assertAlmostEqual(end, time.time() + 8 * HOUR, delta=60)
                printer.print_file(self.job(printer))
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assert_timed_heat_kept(printer, end)

    def test_a_timed_heat_started_during_a_print_runs_its_time_after_the_print(self):
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                printer.print_file(self.job(printer, middle=[
                    "BOX_START_DRYING BOX=1 TEMP=50 TIME=8", PLAIN_HEAT]))
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                end = self.end_times(printer)[0]
                self.assertAlmostEqual(end, time.time() + 8 * HOUR, delta=60)
                self.assert_timed_heat_kept(printer, end)
                # The time runs out after the print.
                printer.reactor.advance(printer.reactor.monotonic() + 8 * HOUR)
                self.assertEqual((self.target(printer, 1), self.end_times(printer)), (0., [None, None]))

    def test_a_cancel_leaves_a_box_heating_on_its_timer(self):
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                printer.run(f"BOX_START_DRYING BOX=1 TEMP=50 TIME=8\n{PLAIN_HEAT}")
                end = self.end_times(printer)[0]
                printer.print_file(self.job(printer, end=["_TEST_CANCEL", "G1 X150 Y150 E0.5 F3000"]))
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                self.assert_timed_heat_kept(printer, end)

    def test_the_idle_timeout_leaves_a_box_heating_on_its_timer(self):
        """Klipper's 12-hour idle timeout runs _KM_IDLE_TIMEOUT, whose TURN_OFF_HEATERS turns every heater off."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                printer.run(f"BOX_START_DRYING BOX=1 TEMP=50 TIME=24\n{PLAIN_HEAT}")
                end = self.end_times(printer)[0]
                printer.command("_KM_IDLE_TIMEOUT")
                self.assert_timed_heat_kept(printer, end)
                # Turning the heaters off from a client still ends it.
                printer.command("TURN_OFF_HEATERS")
                printer.reactor.advance(printer.reactor.monotonic() + 2)
                self.assertEqual((self.target(printer, 1), self.end_times(printer)), (0., [None, None]))


if __name__ == "__main__":
    unittest.main()
