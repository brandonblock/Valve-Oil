"""The Z offset a print saves at its end, on every printer and from both slicer packs, when the print file and the
operator have both adjusted it during the print (Valve Oil's print_offset module)."""
from __future__ import annotations

import unittest

from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

SAVED = -.1
# A filament profile's start G-code adjustment, taken back by its end G-code.
FILAMENT = .05
# The operator's adjustment from the touchscreen during the print.
OPERATOR = -.02


class PrintOffsetTests(checks.FlowTestCase):
    def printer(self, printer_id):
        printer = FlowPrinter(printer_id, box=BoxSetup(), variables={"z_offset": SAVED})
        printer.set_filament_detected(True)
        sdcard = printer.lookup_object("virtual_sdcard")
        printer.offsets = []

        def console(script):
            """A client's command, run as Moonraker runs it, between two of the file's lines."""
            def run(gcmd):
                sdcard.cmd_from_sd = False
                try:
                    printer.gcode.run_script_from_command(script)
                finally:
                    sdcard.cmd_from_sd = True
            return run

        def offset(gcmd):
            printer.offsets.append(printer.status("gcode_move")["homing_origin"].z)

        printer.gcode.register_command("_TEST_OPERATOR_ADJUST", console(f"SET_GCODE_OFFSET Z_ADJUST={OPERATOR} MOVE=1"))
        # As test_cancel's _TEST_STOP: the cancel stops the print where the file has it.
        printer.gcode.register_command("_TEST_CANCEL", lambda gcmd: printer.gcode.run_script_from_command("CANCEL_PRINT"))
        printer.gcode.register_command("_TEST_OFFSET", offset)
        return printer

    def job(self, slicer_name, printer, *, end):
        """The slicer's start G-code, the filament profile's start G-code adjusting Z, a layer with the operator's
        adjustment, then `end`."""
        start = slicer.print_from_start(slicer_name, printer.printer_id, filaments=[slicer.Filament()], tool=0)
        lines = start.text.split("\n")
        lines.insert(start.change_lines, f"SET_GCODE_OFFSET Z_ADJUST={FILAMENT}")
        lines += ["G1 X155 Y150 E0.5 F3000", "_TEST_OPERATOR_ADJUST",
                  "G1 X160 Y150 E0.5 F3000", "_TEST_OFFSET"]
        return "\n".join(lines + end) + "\n"

    def test_a_cancel_doesnt_save_the_filament_profiles_adjustment(self):
        """Operator report, 2026-12-08: a filament profile adjusts Z in its start G-code and takes it back in its end
        G-code. A cancelled print never ran the end G-code, and its end saved the adjusted offset, so the saved
        offset grew by the profile's adjustment with each cancel. The operator's own adjustment is still saved."""
        for printer_id in FIRMWARE:
            for slicer_name in slicer.PACKS:
                with self.subTest(printer=printer_id, slicer=slicer_name):
                    printer = self.printer(printer_id)
                    printer.print_file(self.job(slicer_name, printer, end=["_TEST_CANCEL"]))
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                    self.assertAlmostEqual(printer.offsets[0], SAVED + FILAMENT + OPERATOR)
                    self.assertAlmostEqual(printer.variables()["z_offset"], SAVED + OPERATOR)

    def test_a_finished_print_saves_the_operators_adjustment(self):
        """A print that finishes runs the profile's end G-code before the slicer's, and saves what it saved before:
        the operator's adjustment on top of the saved offset."""
        for printer_id in FIRMWARE:
            for slicer_name in slicer.PACKS:
                with self.subTest(printer=printer_id, slicer=slicer_name):
                    printer = self.printer(printer_id)
                    # The slicer's end G-code ends with PRINT_END, which saves the offset.
                    printer.print_file(self.job(slicer_name, printer, end=[
                        f"SET_GCODE_OFFSET Z_ADJUST={-FILAMENT}", "PRINT_END"]))
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertAlmostEqual(printer.variables()["z_offset"], SAVED + OPERATOR)


if __name__ == "__main__":
    unittest.main()
