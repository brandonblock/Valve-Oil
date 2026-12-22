"""The Z offset measured with a test line at print start (vo_measure_z_offset), with both slicer packs' start G-code on
every printer: the height the first layer gets, what a failed measurement and a cancel leave, and what the print's end
saves. The plate and the line the probe touches are simulated from the moves the printer made."""
from __future__ import annotations

import re
import unittest

from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.gcode_flow.test_power_loss_resume import saved_state
from installer.tests.klipper_fakes import load_extra

measure = load_extra("measure_z_offset")
PRINTERS = (*FIRMWARE, "q2")
SAVED = .025
# How much too low the hot nozzle prints, and the plate's own height at the line.
ERROR = .045
PLATE = .06
ON = {"vo_measure_z_offset": 1, "z_offset": SAVED}
MEASURED = re.compile(r"Z offset measured: (-?[\d.]+) mm \(saved: (-?[\d.]+) mm\)")
REASON = re.compile(r"Z offset not measured: (.*)\. (Printing with the saved 0\.025 mm\.|The print is paused\. Resume to "
                    r"print with the saved 0\.025 mm, or cancel the print\.)")
UNMEASURED = "gcode_macro _VO_START_UNMEASURED"


def lay_line(printer, thickness=lambda z: z - ERROR):
    """The probe touches a plate PLATE high, or the filament drawn over it: its top is the toolhead's Z there, less
    how much too low the hot nozzle is. `thickness` changes what the line leaves for a height drawn at."""
    def surface(x, y):
        for move in printer.toolhead.moves:
            (x0, y0, z0, _), (x1, y1, z1, _) = move.start, move.end
            if move.extrude <= 0 or not move.xy_moved or z0 > 1.:
                continue
            length = (x1 - x0) ** 2 + (y1 - y0) ** 2
            along = ((x - x0) * (x1 - x0) + (y - y0) * (y1 - y0)) / length
            if 0. <= along <= 1. and abs((x - x0) * (y1 - y0) - (y - y0) * (x1 - x0)) < .01:
                return PLATE + thickness(z0 + (z1 - z0) * along - PLATE)
        return PLATE
    printer.lookup_object("probe").surface = surface


def compensation(printer_id, temperature=220):
    """What the start G-code's G92 raises the nozzle by; the slicer writes it to 0.001 mm."""
    return 0. if printer_id == "q2" else round(((temperature - 130) / 14 - 5) / 100, 3)


class MeasuredPrint(checks.FlowTestCase):
    def printer(self, printer_id, box=None, **variables):
        printer = FlowPrinter(printer_id, box=BoxSetup(**(box or {})), variables={**ON, **variables})
        printer.set_filament_detected(True)
        lay_line(printer)
        return printer

    def job(self, slicer_name, printer, *, end=(), nozzle="0.4", sequence="by layer", area=((140., 140.), (160., 160.)),
            **context):
        """A print as the slicers write it: the start G-code, a first layer that covers `area`, a bit of the second
        one, and the slicer's settings at the end."""
        job = slicer.print_from_start(slicer_name, printer.printer_id, filaments=[slicer.Filament()] * 4, tool=0,
                                      area=area, **context)
        (x0, y0), (x1, y1) = area
        layer = ["M83", f"G1 X{x0:g} Y{y0:g}", f"G1 X{x1:g} Y{y0:g} E0.5", f"G1 X{x1:g} Y{y1:g} E0.5",
                 "G1 Z0.4", f"G1 X{x0:g} Y{y1:g} E0.5", "G1 Z0.2", f"G1 X{x0:g} Y{y1 - 1:g} E0.1"]
        settings = [f"; print_sequence = {sequence}", *([f"; nozzle_diameter = {nozzle}"] if nozzle else [])]
        return "\n".join([job.text, *layer, *end, *settings]) + "\n"

    def line_moves(self, printer):
        return [m for m in printer.toolhead.moves if m.extrude > 0 and m.xy_moved
                and m.stack and any("_VO_MEASURE" in name for name in m.stack)]

    def offset(self, printer):
        return printer.status("gcode_move")["homing_origin"].z

    def assert_paused_unmeasured(self, printer, reason=""):
        """Print start stopped before the prime line, with the nozzle off and the bed still hot, and says why."""
        self.assertEqual(printer.status("print_stats")["state"], "paused")
        self.assertFalse(printer.is_shutdown())
        self.assertEqual(printer.status(UNMEASURED)["pending"], 1)
        self.assertEqual(printer.status("extruder")["target"], 0.)
        self.assertGreater(printer.status("heater_bed")["target"], 0.)
        self.assertNotIn("_VO_PRIME_RETRACT", [command.name for command in printer.trace])
        self.assertAlmostEqual(self.offset(printer), SAVED)
        shown = REASON.search("\n".join(printer.responses.lines))
        self.assertIsNotNone(shown, printer.responses.lines[-20:])
        self.assertIn(reason, shown.group(1))
        self.assertTrue(shown.group(2).startswith("The print is paused"))
        printer.reactor.advance(printer.reactor.monotonic() + 2.)
        self.assertEqual(printer.status("vo_load_alert")["pause"]["reason"], "z_offset")


class SpotTests(checks.FlowTestCase):
    def find(self, printer, low, high):
        module = printer.lookup_object("vo_measure_z_offset")
        return module._find_spot(low, high, low[1] - 10)

    def test_the_line_stays_on_the_plate_and_clear_of_the_print(self):
        for printer_id in PRINTERS:
            printer = FlowPrinter(printer_id, box=BoxSetup())
            mesh = printer.lookup_object("bed_mesh")
            profile = printer.lookup_object("gcode_macro _vo_printer").variables
            (x0, y0), (x1, y1) = mesh.mesh_min, mesh.mesh_max
            mid_x, mid_y = (x0 + x1) / 2, (y0 + y1) / 2
            prints = {
                "small in the middle": ((mid_x - 10, mid_y - 10), (mid_x + 10, mid_y + 10)),
                "small in the front left": ((x0, y0), (x0 + 30, y0 + 30)),
                "small in the rear right": ((x1 - 30, y1 - 30), (x1, y1)),
                "full width": ((x0, mid_y - 20), (x1, mid_y + 20)),
                "full depth": ((mid_x - 20, y0), (mid_x + 20, y1)),
            }
            for name, (low, high) in prints.items():
                with self.subTest(printer=printer_id, print=name):
                    spot = self.find(printer, low, high)
                    points = [measure.spot_point(spot, along, beside)
                              for along in (-measure.LEAD, measure.LENGTH) for beside in (0., measure.BESIDE)]
                    for x, y in points:
                        self.assertTrue(x0 <= x <= x1 and y0 <= y <= y1, (x, y))
                        # The cutter is at the bed's side at the front.
                        if profile["cutter_side"] == 1:
                            self.assertGreaterEqual(x, profile["cutter_exit_x"])
                        else:
                            self.assertLessEqual(x, profile["cutter_exit_x"])
                    left, right = min(p[0] for p in points), max(p[0] for p in points)
                    front, rear = min(p[1] for p in points), max(p[1] for p in points)
                    self.assertTrue(right < low[0] - 5 or left > high[0] + 5 or rear < low[1] - 5
                                    or front > high[1] + 5, "over the print")
                    # The prime line runs 10 mm in front of the print, anywhere along X, and is up to 6 mm wide. It's
                    # drawn after the plate beside the test line was touched, so only the line has to be clear of it.
                    drawn = [measure.spot_point(spot, along)[1] for along in (-measure.LEAD, measure.LENGTH)]
                    self.assertTrue(max(drawn) <= low[1] - 15 or min(drawn) >= low[1] - 5, "over the prime line")
                    # The toolhead comes and goes over the bed's rear edge in front of the chute.
                    self.assertTrue(rear < y1 - 40 or right < profile["chute_window_min_x"]
                                    or left > profile["chute_window_max_x"], "in front of the chute")

    def test_the_line_is_right_in_front_of_the_prime_line_when_it_fits(self):
        """There both lines come off the plate together. The first layer here is a 50 mm square's."""
        for printer_id in PRINTERS:
            printer = FlowPrinter(printer_id, box=BoxSetup())
            mesh = printer.lookup_object("bed_mesh")
            (x0, y0), (x1, y1) = mesh.mesh_min, mesh.mesh_max
            left, middle = (x0 + x1) / 2 - 25, (y0 + y1) / 2 - 25
            for name, front, in_front in (("middle", middle, True), ("just enough room", y0 + 15, True),
                                          ("too little room", y0 + 14, False)):
                with self.subTest(printer=printer_id, print=name):
                    spot = self.find(printer, (left, front), (left + 50, front + 50))
                    self.assertEqual((spot.dx, spot.dy) == (1, 0) and spot.y == front - 15, in_front)
                    if in_front:
                        middle_x = spot.x + (measure.LENGTH - measure.LEAD) / 2
                        self.assertAlmostEqual(middle_x, left + 25)

    def test_a_print_over_the_whole_plate_leaves_no_spot(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                mesh = printer.lookup_object("bed_mesh")
                with self.assertRaises(Exception) as caught:
                    self.find(printer, mesh.mesh_min, mesh.mesh_max)
                self.assertEqual(type(caught.exception).__name__, "NotMeasured")


class StartTests(MeasuredPrint):
    def test_the_first_layer_prints_at_the_height_the_slicer_asked_for(self):
        """The nozzle's real height over the plate at the first layer is what the slicer asked for plus the operator's
        adjustment, with QIDI's temperature compensation counted once, and on the Q2, which has none, not at all."""
        for printer_id in PRINTERS:
            for slicer_name in slicer.PACKS:
                for adjustment in (0., .02):
                    with self.subTest(printer=printer_id, slicer=slicer_name, adjustment=adjustment):
                        printer = self.printer(printer_id, vo_measured_z_offset_adjustment=adjustment)
                        printer.print_file(self.job(slicer_name, printer))
                        checks.assert_no_errors(self, printer)
                        self.assertEqual(printer.status("print_stats")["state"], "complete")
                        # The mesh here is flat at the plate's height, which the toolhead's moves don't follow.
                        first_layer = printer.toolhead.moves[-1].end[2] - ERROR
                        self.assertAlmostEqual(first_layer, .2 + adjustment, places=3)
                        self.assertAlmostEqual(self.offset(printer),
                                               ERROR + adjustment - compensation(printer_id), places=4)
                        shown = MEASURED.search("\n".join(printer.responses.lines))
                        self.assertAlmostEqual(float(shown.group(1)), self.offset(printer), places=3)

    def test_every_way_the_filament_gets_ready_measures(self):
        """The filament prep ends in three places: after a Box load, with filament kept loaded, and otherwise."""
        one_slot = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)
        kept = {"vo_keep_loaded_between_prints": 1, "retained_tool_ready": 1, "retained_slot": "slot0",
                "slot_sync": "slot0", "filament_slot0": "QFA94", "retained_filament_id": "QFA94",
                "vendor_slot0": 1, "retained_vendor_id": 1}
        for printer_id in PRINTERS:
            for name, box, variables, preps in (
                    ("Box load", one_slot, {}, "_VO_START_AFTER_BOX_LOAD"), ("kept loaded", one_slot, kept, None),
                    ("external spool", {}, {}, None)):
                with self.subTest(printer=printer_id, case=name):
                    printer = self.printer(printer_id, box=box, **variables)
                    printer.print_file(self.job("orca", printer))
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertAlmostEqual(self.offset(printer), ERROR - compensation(printer_id), places=4)
                    names = [command.name for command in printer.trace]
                    self.assertEqual("_VO_START_AFTER_BOX_LOAD" in names, preps is not None)
                    self.assertEqual(names.count("_VO_MEASURE_START_Z_OFFSET"), 1)

    def test_stock_slicer_g_code_prints_as_before(self):
        """QIDI's own start G-code has none of Valve Oil's filament prep, and the setting leaves it alone."""
        printer = self.printer("plus5")
        printer.print_file("G28\nM109 S220\nG90\nM83\nG1 X100 Y100 Z.2\nG1 X120 E1\n; nozzle_diameter = 0.4\n")
        checks.assert_no_errors(self, printer)
        self.assertEqual(self.line_moves(printer), [])

    def test_every_nozzle_size_draws_its_own_line(self):
        for nozzle, recipe in measure.RECIPES.items():
            with self.subTest(nozzle=nozzle):
                printer = self.printer("plus5")
                printer.print_file(self.job("orca", printer, nozzle=f"{nozzle:g}"))
                checks.assert_no_errors(self, printer)
                self.assertAlmostEqual(self.offset(printer), ERROR - compensation("plus5"), places=4)
                for move in self.line_moves(printer):
                    height = (move.start[2] + move.end[2]) / 2 - PLATE
                    length = max(abs(move.end[i] - move.start[i]) for i in (0, 1))
                    self.assertAlmostEqual(move.extrude * measure.FILAMENT_AREA / length / height, recipe.width, places=2)

    def test_no_nozzle_is_asked_for_more_plastic_than_it_can_push(self):
        """QIDI's PETG profiles allow 1 mm3/s through a 0.2 mm nozzle. The larger ones take far more than 8."""
        for nozzle, recipe in measure.RECIPES.items():
            with self.subTest(nozzle=nozzle):
                limit = 1. if nozzle == .2 else 8.
                self.assertLessEqual(recipe.prime * measure.FILAMENT_AREA, limit)
                self.assertLessEqual(recipe.width * recipe.high * recipe.speed, limit)

    def test_the_line_comes_before_the_prime_line_and_every_touch_waits_for_the_nozzle(self):
        """PROBE zeroes the load cell as Klipper reads it. Without an M400 before it, the zero was taken with the
        nozzle still on the plate, and the next touch triggered in the air (Plus 5, 2026-12-22)."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                printer.print_file(self.job("orca", printer, area=((75., 75.), (95., 95.)), first=(75., 80.)))
                checks.assert_no_errors(self, printer)
                names = [command.name for command in printer.trace]
                start, prime = names.index("_VO_MEASURE_START_Z_OFFSET"), names.index("_VO_PRIME_LINE_START")
                self.assertLess(start, prime)
                probes = [i for i in range(start, prime) if names[i] == "PROBE"]
                self.assertEqual(len(probes), 20)
                self.assertTrue(all(names[i - 1] == "M400" for i in probes))
                checks.assert_rear_moves_around_the_chute(self, printer)
                # 5 mm between their middles leaves about 2 mm between the lines.
                primed = {round(m.end[1], 3) for m in printer.toolhead.moves if m.extrude > 0 and m.xy_moved
                          and m.stack and any("_VO_PRIME_LINE_DRAW" in name for name in m.stack)}
                self.assertEqual({round(m.end[1] + 5, 3) for m in self.line_moves(printer)}, primed)
                line = self.line_moves(printer)
                self.assertTrue(line)
                # Off the plate by at least the last height, above what the hot nozzle takes up.
                self.assertGreaterEqual(min(m.end[2] for m in line) - PLATE, .12 - 1e-6)

    def test_the_stages_show_the_measurement_between_the_mesh_and_the_prime_line(self):
        for printer_id in PRINTERS:
            for name, nozzle in (("measured", "0.4"), ("not measured", None)):
                with self.subTest(printer=printer_id, start=name):
                    printer = self.printer(printer_id)
                    shown = []
                    draw = printer.gcode.register_command("_VO_PRIME_LINE_DRAW", None)

                    def note(gcmd):
                        status = printer.status("vo_start_stages")
                        shown.append((status["stages"], status["stages"][status["current"]]))
                        draw(gcmd)
                    printer.gcode.register_command("_VO_PRIME_LINE_DRAW", note)
                    during = []
                    probe = printer.lookup_object("probe")
                    surface = probe.surface

                    def touch(x, y):
                        status = printer.status("vo_start_stages")
                        during.append(status["stages"][status["current"]])
                        return surface(x, y)
                    probe.surface = touch
                    printer.print_file(self.job("orca", printer, nozzle=nozzle))
                    if name == "not measured":
                        self.assert_paused_unmeasured(printer)
                        printer.command("RESUME")
                    checks.assert_no_errors(self, printer)
                    stages, current = shown[0]
                    self.assertEqual(current, "prime")
                    if name == "measured":
                        self.assertEqual(stages[-3:], ["mesh", "measure_z", "prime"])
                        self.assertEqual(during[-1], "measure_z")
                    else:
                        self.assertEqual(stages[-2:], ["mesh", "prime"])
                        self.assertEqual(self.offset(printer), SAVED)

    def test_with_the_setting_off_nothing_is_drawn(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id, vo_measure_z_offset=0)
                printer.print_file(self.job("orca", printer))
                checks.assert_no_errors(self, printer)
                self.assertEqual(self.line_moves(printer), [])
                self.assertEqual(self.offset(printer), SAVED)


class UntrustedTests(MeasuredPrint):
    def assert_prints_with_the_saved_offset(self, printer, offset=SAVED):
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertFalse(printer.is_shutdown())
        self.assertEqual(printer.status(UNMEASURED)["pending"], 0)
        self.assertAlmostEqual(self.offset(printer), offset)
        # A print over the whole plate has its prime line elsewhere.
        self.assertLessEqual([command.name for command in printer.trace].count("_VO_PRIME_LINE_START"), 1)
        self.assertEqual([command.name for command in printer.trace].count("_VO_PRIME_RETRACT"), 1)
        self.assertEqual(printer.status("extruder")["target"], slicer.Filament().temperature)
        checks.assert_rear_moves_around_the_chute(self, printer)

    def assert_pauses_then_prints_with_the_saved_offset(self, printer, reason):
        self.assert_paused_unmeasured(printer, reason)
        printer.command("RESUME")
        self.assert_prints_with_the_saved_offset(printer)

    def unmeasured(self, printer_id, **variables):
        """A print whose test line never stuck."""
        printer = self.printer(printer_id, **variables)
        lay_line(printer, lambda z: 0.)
        printer.print_file(self.job("orca", printer))
        return printer

    def test_a_line_it_cant_trust_leaves_the_saved_offset(self):
        lines = (("no line", lambda z: 0., "follow the height"),
                 ("squashed by the touch", lambda z: z * .5, "follow the height"),
                 ("far too thick", lambda z: z + .1, "too far from the saved offset"))
        for printer_id in PRINTERS:
            for name, thickness, reason in lines:
                with self.subTest(printer=printer_id, line=name):
                    printer = self.printer(printer_id)
                    lay_line(printer, thickness)
                    printer.print_file(self.job("orca", printer))
                    checks.assert_no_errors(self, printer)
                    self.assert_pauses_then_prints_with_the_saved_offset(printer, reason)

    def test_a_print_it_cant_measure_leaves_the_saved_offset_without_drawing(self):
        for printer_id in PRINTERS:
            bed = [printer_max for printer_max in FlowPrinter(printer_id, box=BoxSetup()).lookup_object(
                "bed_mesh").mesh_max]
            for name, context, reason in (
                    ("no room", {"area": ((0., 0.), tuple(bed)), "bed_area": ((0., 0.), tuple(bed))}, "no free spot"),
                    ("no nozzle size", {"nozzle": None}, "nozzle size"),
                    ("a nozzle without a recipe", {"nozzle": "1"}, "1 mm nozzle"),
                    ("parts printed one at a time, without labels", {"sequence": "by object"}, "where its parts are")):
                with self.subTest(printer=printer_id, case=name):
                    printer = self.printer(printer_id)
                    printer.lookup_object("exclude_object").objects = []
                    text = self.job("orca", printer, **context)
                    printer.print_file("\n".join(l for l in text.split("\n") if not l.startswith("EXCLUDE_OBJECT")))
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(self.line_moves(printer), [])
                    self.assert_pauses_then_prints_with_the_saved_offset(printer, reason)

    def test_an_error_partway_leaves_the_saved_offset_and_a_clear_nozzle(self):
        """A failed touch leaves the nozzle at the plate, and a failed wait or wipe behind the bed. The print goes on
        from there, so the nozzle has to be up and in front of the chute before the start's next move."""
        failures = {"the plate's touches": ("PROBE", 3), "the line's touches": ("PROBE", 14),
                    "heating": ("M109", 1), "wiping": ("VO_WIPE_NOZZLE_DROP", 1), "drawing": ("move", 1)}
        for printer_id in PRINTERS:
            for name, (command, count) in failures.items():
                with self.subTest(printer=printer_id, fails=name):
                    printer = self.printer(printer_id)
                    measuring = {"on": False, "left": count}
                    ask = printer.gcode.register_command("_VO_MEASURE_START_Z_OFFSET", None)
                    after = []

                    def asked(gcmd):
                        measuring["on"] = True
                        ask(gcmd)
                        measuring["on"] = False
                        after.append(printer.toolhead.get_position())
                    printer.gcode.register_command("_VO_MEASURE_START_Z_OFFSET", asked)

                    def fail():
                        if measuring["on"]:
                            measuring["left"] -= 1
                            if measuring["left"] == 0:
                                raise printer.command_error("test failure")

                    if command == "move":
                        # The first of the line's own moves, with the nozzle at the plate.
                        move = printer.toolhead.manual_move

                        def manual_move(position, speed):
                            if len(position) > 3 and None not in (position[0], position[3]):
                                fail()
                            move(position, speed)
                        printer.toolhead.manual_move = manual_move
                    else:
                        original = printer.gcode.register_command(command, None)

                        def failing(gcmd):
                            fail()
                            original(gcmd)
                        printer.gcode.register_command(command, failing)
                    printer.print_file(self.job("orca", printer))
                    self.assert_pauses_then_prints_with_the_saved_offset(printer, "test failure")
                    x, y, z = after[0][:3]
                    self.assertGreaterEqual(z, 10.)
                    self.assertLessEqual(y, printer.lookup_object("gcode_macro _km_globals").variables["print_max"][1])

    def test_with_the_pause_off_the_print_goes_on(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.unmeasured(printer_id, vo_measure_z_offset_pause=0)
                checks.assert_no_errors(self, printer)
                self.assertNotIn("PAUSE", [command.name for command in printer.trace])
                self.assert_prints_with_the_saved_offset(printer)
                shown = REASON.search("\n".join(printer.responses.lines))
                self.assertTrue(shown.group(2).startswith("Printing with"))

    def test_an_offset_set_during_the_pause_is_used_and_saved(self):
        """The operator looks at the test line and sets the offset by eye, which is then the one for unmeasured
        prints."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                lay_line(printer, lambda z: 0.)
                printer.print_file(self.job("orca", printer, end=["PRINT_END"]))
                self.assert_paused_unmeasured(printer)
                printer.operator("SET_GCODE_OFFSET Z_ADJUST=0.03 MOVE=0")
                printer.command("RESUME")
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertAlmostEqual(printer.variables()["z_offset"], SAVED + .03)
                self.assertNotIn("vo_measured_z_offset_adjustment", printer.variables())

    def test_a_cancel_during_the_pause_ends_it(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.unmeasured(printer_id)
                printer.command("CANCEL_PRINT")
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                self.assertEqual(printer.status(UNMEASURED)["pending"], 0)
                self.assertEqual(printer.status("heater_bed")["target"], 0.)
                self.assertEqual(printer.variables()["z_offset"], SAVED)

    def test_qidis_resume_commands_continue_the_start_too(self):
        """QIDI's own resume purges at the chute and goes back to where the pause was."""
        for printer_id in PRINTERS:
            for command in ("RESUME_PRINT", "TRY_RESUME_PRINT"):
                with self.subTest(printer=printer_id, command=command):
                    printer = self.unmeasured(printer_id)
                    printer.command(command)
                    self.assert_prints_with_the_saved_offset(printer)

    def test_a_resume_without_filament_waits_for_it(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.unmeasured(printer_id)
                printer.set_filament_detected(False)
                printer.command("RESUME")
                self.assert_paused_unmeasured(printer)
                printer.set_filament_detected(True)
                printer.command("RESUME")
                self.assert_prints_with_the_saved_offset(printer)

    def test_a_nozzle_jogged_to_the_plate_is_lifted_before_it_travels(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.unmeasured(printer_id)
                printer.command("G90\nG1 Z0.1 F600")
                before = len(printer.toolhead.moves)
                printer.command("RESUME")
                self.assert_prints_with_the_saved_offset(printer)
                first = next(m for m in printer.toolhead.moves[before:] if m.xy_moved)
                self.assertGreaterEqual(first.start[2], 9.9)

    def test_every_way_the_filament_gets_ready_pauses(self):
        one_slot = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)
        kept = {"vo_keep_loaded_between_prints": 1, "retained_tool_ready": 1, "retained_slot": "slot0",
                "slot_sync": "slot0", "filament_slot0": "QFA94", "retained_filament_id": "QFA94",
                "vendor_slot0": 1, "retained_vendor_id": 1}
        for printer_id in PRINTERS:
            for name, variables in (("Box load", {}), ("kept loaded", kept)):
                with self.subTest(printer=printer_id, case=name):
                    printer = self.printer(printer_id, box=one_slot, **variables)
                    lay_line(printer, lambda z: 0.)
                    printer.print_file(self.job("orca", printer))
                    self.assert_pauses_then_prints_with_the_saved_offset(printer, "follow the height")

    def test_a_retried_box_load_pauses_again_for_the_offset(self):
        """The print is paused already while the retry runs, and the pause's reason changes from the Box's."""
        box = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot16", current_tool=0,
                   load_failure="QDE_004_006")
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id, box=box)
                printer.set_filament_detected(False)
                lay_line(printer, lambda z: 0.)
                printer.print_file(self.job("orca", printer))
                self.assertEqual(printer.status(UNMEASURED)["pending"], 0)
                printer.reactor.advance(printer.reactor.monotonic() + 2.)
                self.assertEqual(printer.status("vo_load_alert")["pause"]["reason"], "box_step")
                printer.vendor.load_failure = None
                printer.command("RESUME")
                self.assert_pauses_then_prints_with_the_saved_offset(printer, "follow the height")

    def test_a_cancel_stops_before_the_next_touch(self):
        for printer_id in PRINTERS:
            for touch in (4, 15):
                with self.subTest(printer=printer_id, touch=touch):
                    printer = self.printer(printer_id)
                    homing = printer.lookup_object("homing")
                    sd = printer.lookup_object("virtual_sdcard")
                    seen = {"measuring": 0}

                    def cancel(_count):
                        if any("_VO_MEASURE" in name for name in printer.stack):
                            seen["measuring"] += 1
                            if seen["measuring"] == touch:
                                sd.do_cancel()
                                # Moonraker's cancel runs CANCEL_PRINT once the running command ends.
                                printer.reactor.register_callback(
                                    lambda e: printer.gcode.run_script("CANCEL_PRINT"))
                    homing.on_probing_move = cancel
                    printer.print_file(self.job("orca", printer, end=["PRINT_END"]))
                    printer.reactor.advance(printer.reactor.monotonic() + 60.)
                    self.assertEqual(seen["measuring"], touch)
                    self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                    self.assertEqual(printer.variables()["z_offset"], SAVED)
                    self.assertNotIn("vo_measured_z_offset_adjustment", printer.variables())
                    self.assertEqual(printer.status("extruder")["target"], 0.)


class PrintEndTests(MeasuredPrint):
    ADJUST = "SET_GCODE_OFFSET Z_ADJUST=%g MOVE=1"

    def console(self, printer):
        sdcard = printer.lookup_object("virtual_sdcard")

        def adjust(gcmd):
            sdcard.cmd_from_sd = False
            try:
                printer.gcode.run_script_from_command(self.ADJUST % (gcmd.get_float("BY"),))
            finally:
                sdcard.cmd_from_sd = True
        printer.gcode.register_command("_TEST_OPERATOR_ADJUST", adjust)
        printer.gcode.register_command("_TEST_CANCEL",
                                       lambda gcmd: printer.gcode.run_script_from_command("CANCEL_PRINT"))

    def test_the_operators_adjustment_carries_to_measured_prints_only(self):
        """Saved into z_offset, the measured part would move prints without a measurement, and the next measurement
        would cancel what the operator adjusted."""
        for printer_id in PRINTERS:
            for end in ("PRINT_END", "_TEST_CANCEL"):
                with self.subTest(printer=printer_id, end=end):
                    printer = self.printer(printer_id)
                    self.console(printer)
                    # The file's own adjustment, as a filament profile makes, isn't the operator's.
                    printer.print_file(self.job("orca", printer, end=[
                        self.ADJUST % (.05,), "_TEST_OPERATOR_ADJUST BY=0.02", end]))
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.variables()["z_offset"], SAVED)
                    self.assertAlmostEqual(printer.variables()["vo_measured_z_offset_adjustment"], .02, places=5)

                    lay_line(printer)
                    printer.toolhead.moves.clear()
                    printer.print_file(self.job("orca", printer))
                    self.assertAlmostEqual(self.offset(printer), ERROR + .02 - compensation(printer_id), places=4)

                    printer.command("SAVE_VARIABLE VARIABLE=vo_measure_z_offset VALUE=0")
                    printer.print_file(self.job("orca", printer, end=["_TEST_OPERATOR_ADJUST BY=0.01", "PRINT_END"]))
                    checks.assert_no_errors(self, printer)
                    self.assertAlmostEqual(printer.variables()["z_offset"], SAVED + .01)
                    self.assertAlmostEqual(printer.variables()["vo_measured_z_offset_adjustment"], .02, places=5)

    def test_a_print_resumed_after_a_power_cut_saves_no_offset(self):
        """Klipper restarted in between, so what was measured and what the file adjusted are no longer known."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                lines = ["G90", "M83"] + ["G1 X%.1f Y80 E0.05 F3000" % (40 + i % 10) for i in range(400)] + ["PRINT_END"]
                (printer.root / ".cache/job.gcode").write_text("\n".join(lines), encoding="utf-8")
                printer.job_lines = lines
                state = saved_state(6000, [], homing_position=[0, 0, .06, 0], all_objects=[])
                printer.command("SDCARD_POWER_OFF_CONTINUES_PINT_FILE STATE=%s" % (state,))
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["z_offset"], SAVED)
                self.assertNotIn("vo_measured_z_offset_adjustment", printer.variables())


class CommandTests(MeasuredPrint):
    COMMAND = "VO_MEASURE_Z_OFFSET NOZZLETEMP=220 BEDTEMP=60 NOZZLE=0.4"

    def assert_nothing_changed(self, printer):
        self.assertEqual(printer.variables()["z_offset"], SAVED)
        self.assertNotIn("vo_measured_z_offset_adjustment", printer.variables())
        self.assertEqual(self.offset(printer), 0.)
        self.assertEqual(printer.status("extruder")["target"], 0.)
        self.assertEqual(printer.status("heater_bed")["target"], 0.)

    def test_it_reports_what_a_print_would_use(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                printer.idle(at=(*checks.chute(printer), 20.))
                printer.operator(self.COMMAND)
                checks.assert_no_errors(self, printer)
                shown = MEASURED.search("\n".join(printer.responses.lines))
                self.assertAlmostEqual(float(shown.group(1)), ERROR - compensation(printer_id), places=3)
                self.assertAlmostEqual(float(shown.group(2)), SAVED)
                self.assert_nothing_changed(printer)
                checks.assert_rear_moves_around_the_chute(self, printer)

    def test_a_failed_run_says_why_and_turns_the_heaters_off(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = self.printer(printer_id)
                lay_line(printer, lambda z: 0.)
                printer.idle(at=(*checks.chute(printer), 20.))
                with self.assertRaises(Exception) as caught:
                    printer.command(self.COMMAND)
                self.assertIn("follow the height", str(caught.exception))
                self.assert_nothing_changed(printer)

    def test_it_is_refused_without_a_temperature_or_while_the_bed_is_in_use(self):
        printer = self.printer("plus5")
        printer.idle(at=(*checks.chute(printer), 20.))
        moves = len(printer.toolhead.moves)
        for command in ("VO_MEASURE_Z_OFFSET", "VO_MEASURE_Z_OFFSET NOZZLETEMP=220 NOZZLE=0.4",
                        "VO_MEASURE_Z_OFFSET NOZZLETEMP=220 BEDTEMP=60"):
            with self.subTest(command=command), self.assertRaisesRegex(Exception, "first layer temperatures"):
                printer.command(command)
        for state in ("printing", "paused"):
            printer.lookup_object("print_stats").state = state
            with self.subTest(state=state), self.assertRaisesRegex(Exception, "running or paused"):
                printer.command(self.COMMAND)
        printer.lookup_object("print_stats").state = "standby"
        printer.lookup_object("vo_bed_dry").end = 1.
        with self.assertRaisesRegex(Exception, "drying on the bed"):
            printer.command(self.COMMAND)
        printer.lookup_object("vo_bed_dry").end = None
        self.assertEqual(len(printer.toolhead.moves), moves)
        self.assertEqual(printer.status("extruder")["target"], 0.)


if __name__ == "__main__":
    unittest.main()
