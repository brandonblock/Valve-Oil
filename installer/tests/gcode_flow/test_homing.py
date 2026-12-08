"""Homing through Valve Oil's homing_override, on every printer."""
from __future__ import annotations

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup


class HomingTests(checks.FlowTestCase):
    def test_an_xy_home_keeps_the_bed_mesh_and_a_z_home_clears_it(self):
        """Homing X and Y on a paused print, as the step-loss monitor asks after a slip, cleared the print's mesh, and
        the resumed print ran flat over a bed that isn't (a Max 4 on 2026-11-28). The mesh is measured from Z's zero,
        so only a home that includes Z clears it."""
        for printer_id in FIRMWARE:
            for axes, kept in (("X Y", True), ("X", True), ("Y", True), ("Z", False), ("", False)):
                with self.subTest(printer=printer_id, axes=axes or "all"):
                    printer = FlowPrinter(printer_id, box=BoxSetup())
                    printer.idle()
                    printer.command("BED_MESH_PROFILE LOAD=kamp")
                    printer.command(("G28 " + axes).strip())
                    self.assertEqual(printer.status("bed_mesh")["profile_name"], "kamp" if kept else "")
                    checks.assert_no_errors(self, printer)

    def test_a_home_counts_as_homed_only_the_axes_it_homed(self):
        """The Max 4's X/Y home sets X and Y to a made-up position with SET_KINEMATIC_POSITION before homing them,
        which counts Z as homed too. After the motors were off, an X/Y home left Z counted as homed where Klipper last
        had it, and an unload then took that as where the nozzle was. A home leaves an axis it didn't home homed
        only if it was homed before."""
        cases = (("X Y", "", "xy"), ("X", "", "x"), ("Y", "", "y"), ("X", "z", "xz"), ("X Y", "xyz", "xyz"),
                 ("Z", "", "xyz"), ("", "", "xyz"))
        for printer_id in FIRMWARE:
            for axes, before, after in cases:
                with self.subTest(printer=printer_id, axes=axes or "all", before=before):
                    printer = FlowPrinter(printer_id, box=BoxSetup())
                    printer.idle()
                    printer.toolhead.homed.intersection_update(before)
                    printer.command(("G28 " + axes).strip())
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("toolhead")["homed_axes"], after)

    def test_motors_off_clears_qidis_homed_flag_and_says_nothing(self):
        """QIDI's M84 on the Plus 5 and Smart 5 printed "执行 M84：正在重置归零状态标志位..." at every motors-off,
        including each move without homing from the VO screen and Valve Oil UI. Valve Oil's clears the same flag
        quietly, and on the Max 4, which has no flag, only turns the motors off."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                printer.idle()
                has_flag = printer.lookup_object("gcode_macro _HOME_STATE", None) is not None
                if has_flag:
                    printer.command("SET_GCODE_VARIABLE MACRO=_HOME_STATE VARIABLE=is_homed VALUE=1")
                printer.responses.lines.clear()
                printer.command("M84")
                self.assertEqual(printer.status("toolhead")["homed_axes"], "")
                if has_flag:
                    self.assertEqual(printer.status("gcode_macro _HOME_STATE")["is_homed"], 0)
                self.assertEqual([line for line in printer.responses.lines if "M84" in line], [])
                checks.assert_no_errors(self, printer)
