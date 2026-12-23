"""The operator's homing, probing, leveling, and Z moves during a print (vo_print_guard), and Valve Oil's own moves at
the chute, the wiper, and a cancel's park, which go where they should whatever frame the print or the operator left."""
from __future__ import annotations

import unittest

from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.gcode_flow.test_box_flows import LOADED
from installer.tests.printer_geometry import REAR_LIMITS, TRAVEL

PRINTERS = (*FIRMWARE, "q2")
# Refused while a print runs or is paused: QIDI's touchscreen, Fluidd, and the console send each of these.
MOVES = ("G28", "G28 X Y", "g28 z", "G29", "BED_MESH_CALIBRATE", "Z_TILT_ADJUST", "MOVE_SCREW1", "move_screw4",
         "M4029", "M4030", "M4031", "M4032", "N12 G28", "M901", "OPTIMIZED_PRINT_START_HOME", "PREPARE_FILAMENT_DRY",
         "RESTORE_FACTORY_SETTINGS", "VO_PROBE_ACCURACY_CENTER", "VO_WIPE_AND_SCRAPE_NOZZLE", "TRY_INTO_EXTRUDER",
         "FILAMENT_IN_OUT_HOTEND T=1", "TOOL_CHANGE_START F=0 T=1", "M18", "M84", "PRINT_END", "TIMELAPSE_RENDER")
# Refused while a print runs, and not while it is paused, where RESUME goes back to the print and puts its frame back.
FRAME = ("G91", "G92", "G92 X0 Y0", "G92 Z5", "G91\nG1 X10 F6000\nG90", "PARK", "G27", "CLEAR_NOZZLE",
         "CUT_FILAMENT_1")
# Never refused.
ALLOWED = ("G92 E0", "M117 hello", "SET_GCODE_OFFSET Z_ADJUST=0.01", "; G28 in a comment")
# Long moves, so the print loop waits on the toolhead's queue as a real print does and a command gets the lock.
LONG_PRINT = "\n".join("G1 X%d Y150 E1 F3000" % (100 if i % 2 else 150,) for i in range(40))


def operator(printer, script):
    """The operator's script through Moonraker; the refusal's text, or None when it ran."""
    try:
        printer.lookup_object("webhooks").call("gcode/script", script=script)
    except printer.command_error as error:
        return str(error)
    return None


def send_mid_print(printer, scripts, text=LONG_PRINT):
    """Prints `text` and sends each script as the operator once the print loop has sent its tenth line; {script:
    refusal or None}."""
    sent, lines = {}, [0]

    def at_point(point):
        if point.kind == "line":
            lines[0] += 1
            if lines[0] == 10:
                for script in scripts:
                    sent[script] = operator(printer, script)
    printer.reactor.scheduler = at_point
    try:
        printer.start_print(text)
    finally:
        printer.reactor.scheduler = None
    return sent


class OperatorMoveTests(checks.FlowTestCase):
    def assert_in_travel(self, printer, since=0):
        travel = TRAVEL[printer.printer_id]
        for move in printer.toolhead.moves[since:]:
            for index, axis in enumerate("XY"):
                low, high = travel[axis]
                self.assertTrue(low <= move.end[index] <= high,
                                f"{axis}{move.end[index]:g} outside {low}-{high} ({' > '.join(move.stack)})")
        checks.assert_rear_moves_around_the_chute(self, printer)

    def test_homing_probing_leveling_and_frame_changes_are_refused_while_a_print_runs(self):
        """An operator G92 mid-print moved Valve Oil's end and cancel moves behind the Max 4's rear window, a G91 made
        the print's own moves relative, and a G28 or QIDI's M4029 homed and moved the toolhead the print was using.
        Each is refused, with nothing of its script run, and the print goes on as it would have."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                alone = FlowPrinter(printer_id, box=BoxSetup())
                alone.start_print(LONG_PRINT)
                printer = FlowPrinter(printer_id, box=BoxSetup())
                sent = send_mid_print(printer, MOVES + FRAME + ALLOWED)
                for script in MOVES:
                    self.assertRegex(sent[script] or "", "can't run while a print is running or paused", script)
                for script in FRAME:
                    self.assertRegex(sent[script] or "", "can't run while a print is running", script)
                for script in ALLOWED:
                    self.assertIsNone(sent[script], script)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual([move.end[:3] for move in printer.toolhead.moves],
                                 [move.end[:3] for move in alone.toolhead.moves])
                self.assertIn("!! G28 can't run while a print is running or paused. Cancel the print first.",
                              printer.responses.lines)

    def test_a_paused_print_refuses_homing_but_lets_the_operator_jog_and_resumes_where_it_paused(self):
        """Paused, the operator may move the nozzle aside to clean it, with a jog's G91 or by setting a position with
        G92, and even leave relative moves on. RESUME puts the print's frame back, so its moves to the chute and
        back to the print go where they should. Homing, probing, and QIDI's Z moves stay refused."""
        for printer_id in PRINTERS:
            for case, box in (("no Box", BoxSetup()), ("Box", BoxSetup(**LOADED))):
                for left in ("G91\nG1 X-20 Y-20 F6000\nG90", "G92 X0 Y0 Z0", "G91", "PARK", "CUT_FILAMENT_1"):
                    with self.subTest(printer=printer_id, box=case, left=left):
                        printer = FlowPrinter(printer_id, box=box)
                        if left.split()[0] not in printer.gcode.ready_gcode_handlers:
                            continue  # the Q2 has no PARK
                        job = slicer.print_with_pause("orca", printer_id)
                        printer.start_print(job.text, nozzle=220.)
                        self.assertTrue(printer.status("pause_resume")["is_paused"])
                        for script in MOVES:
                            self.assertRegex(operator(printer, script) or "", "running or paused", script)
                        printer.responses.lines.clear()
                        paused_at = len(printer.toolhead.moves)
                        self.assertIsNone(operator(printer, left))
                        self.assertIsNone(operator(printer, "RESUME"))
                        printer.reactor.advance(printer.reactor.monotonic())
                        checks.assert_no_errors(self, printer)
                        self.assertEqual(printer.status("print_stats")["state"], "complete")
                        self.assert_in_travel(printer, paused_at)
                        back = printer.toolhead.moves[printer.moves_from_line(job.change_line + job.change_lines + 1)]
                        self.assertEqual(back.end[:2], job.resume_xy)
                        self.assertAlmostEqual(back.start[2], slicer.Layer().z)

    def test_the_operators_own_macros_wait_for_the_print_to_end(self):
        """An operator's own macro (vo_user_macros), such as one that runs the axes back and forth after lubing the
        rails, moves the toolhead the print is using. Sent by the operator it's refused while a print runs or is
        paused, with nothing of its script run, and runs between prints. Called from the print file it runs, since
        the guard sees only the operator's commands."""
        lube = ("[gcode_macro LUBE_RAILS]\ngcode:\n  G1 X100 Y100 F6000\n  G1 X150 Y150 F6000\n")
        refusal = ("LUBE_RAILS is a macro you added, and it could move the toolhead the print is using. Run it after "
                   "the print ends.")
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                alone = FlowPrinter(printer_id, box=BoxSetup())
                alone.start_print(LONG_PRINT)
                printer = FlowPrinter(printer_id, box=BoxSetup())
                (printer.config_root / "vo-user-macros.cfg").write_text(lube, encoding="utf-8")
                self.assertIsNone(operator(printer, "VO_USER_MACROS_RELOAD"))
                sent = send_mid_print(printer, ("LUBE_RAILS", "lube_rails SPEED=3000", "G90\nLUBE_RAILS",
                                                "VO_USER_MACROS_RELOAD"))
                self.assertEqual(sent["LUBE_RAILS"], refusal)
                self.assertEqual(sent["lube_rails SPEED=3000"], refusal)
                self.assertEqual(sent["G90\nLUBE_RAILS"], refusal)
                self.assertIsNone(sent["VO_USER_MACROS_RELOAD"])
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual([move.end[:3] for move in printer.toolhead.moves],
                                 [move.end[:3] for move in alone.toolhead.moves])
                paused = FlowPrinter(printer_id, box=BoxSetup())
                (paused.config_root / "vo-user-macros.cfg").write_text(lube, encoding="utf-8")
                paused.operator("VO_USER_MACROS_RELOAD")
                paused.start_print(slicer.print_with_pause("orca", printer_id).text, nozzle=220.)
                self.assertTrue(paused.status("pause_resume")["is_paused"])
                moves = len(paused.toolhead.moves)
                self.assertEqual(operator(paused, "LUBE_RAILS"), refusal)
                self.assertEqual(len(paused.toolhead.moves), moves)
                self.assertIsNone(operator(paused, "CANCEL_PRINT"))
                paused.idle()
                self.assertIsNone(operator(paused, "LUBE_RAILS"))
                self.assertEqual([tuple(move.end[:2]) for move in paused.toolhead.moves], [(100., 100.), (150., 150.)])
                paused.responses.lines.clear()
                paused.start_print("G1 X120 Y120 F6000\nLUBE_RAILS\nG1 X130 Y130 F6000\n")
                checks.assert_no_errors(self, paused)
                self.assertEqual(paused.status("print_stats")["state"], "complete")
                self.assertEqual([tuple(move.end[:2]) for move in paused.toolhead.moves],
                                 [(120., 120.), (100., 100.), (150., 150.), (130., 130.)])

    def test_a_cancel_after_the_operators_g92_or_g91_while_paused_parks_at_the_chute(self):
        """A G92 sent while paused moved the frame the cancel's park went to the chute in, behind the Max 4's rear
        window. The park sets absolute moves and print start's frame first."""
        for printer_id in PRINTERS:
            for left in ("G92", "G92 X0 Y0", "G91"):
                with self.subTest(printer=printer_id, left=left):
                    printer = FlowPrinter(printer_id, box=BoxSetup())
                    printer.start_print(slicer.print_with_pause("orca", printer_id).text, nozzle=220.)
                    printer.operator("G91\nG1 X-30 Y-40 F6000\nG90")
                    self.assertIsNone(operator(printer, left))
                    paused_at = len(printer.toolhead.moves)
                    self.assertIsNone(operator(printer, "CANCEL_PRINT"))
                    printer.reactor.advance(printer.reactor.monotonic())
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                    self.assert_in_travel(printer, paused_at)
                    self.assertTrue(checks.at_park(printer, printer.toolhead.get_position()[:2]),
                                    printer.toolhead.get_position())

    def test_a_print_that_ends_after_its_own_g92_or_g91_wipes_and_parks_where_it_always_does(self):
        """Valve Oil's end G-code moves to the chute, wipes, and parks at the printer's own positions, even after the
        print file has set G92 X, Y, or Z or left relative moves on."""
        for printer_id in PRINTERS:
            ends = {}
            for left in ("", "G92", "G91"):
                with self.subTest(printer=printer_id, left=left):
                    printer = FlowPrinter(printer_id, box=BoxSetup(**LOADED))
                    printer.set_filament_detected(True)
                    start = slicer.print_from_start("qidistudio", printer_id, filaments=[slicer.Filament()], tool=0)
                    end = slicer.expand(slicer.pack_file("qidistudio", printer_id, "end.gcode"),
                                        {"max_print_height": 180, "max_layer_z": 10, "current_extruder": 0})
                    printer.print_file("\n".join([start.text, "G1 X155 Y150 E0.5 F3000", left, end]) + "\n")
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assert_in_travel(printer)
                    ends[left] = printer.toolhead.get_position()[:2]
                    self.assertEqual(ends[left], ends[""])

    def test_the_operators_file_reset_waits_for_the_print_to_end(self):
        """SDCARD_RESET_FILE from the operator ended a running or paused print without the cancel, so its heaters
        stayed on. During the print it's refused and the print goes on; once it has ended, the Done of Valve Oil UI and
        the VO screen, and Fluidd's reset, send it as before."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                sent = send_mid_print(printer, ("SDCARD_RESET_FILE",))
                self.assertEqual(sent["SDCARD_RESET_FILE"], "SDCARD_RESET_FILE can't run while a print is running or "
                                                            "paused. Cancel the print first.")
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertIsNone(operator(printer, "SDCARD_RESET_FILE"))
                self.assertEqual(printer.status("print_stats")["state"], "standby")
                paused = FlowPrinter(printer_id, box=BoxSetup())
                paused.start_print(slicer.print_with_pause("orca", printer_id).text, nozzle=220.)
                self.assertRegex(operator(paused, "SDCARD_RESET_FILE") or "", "running or paused")
                self.assertEqual(paused.status("print_stats")["state"], "paused")
                self.assertIsNone(operator(paused, "CANCEL_PRINT"))
                self.assertEqual(paused.status("print_stats")["state"], "cancelled")

    def test_a_file_load_keeps_a_paused_print(self):
        """Klipper drops the loaded print before M23, SDCARD_PRINT_FILE, QIDI's power-loss resume, or SDCARD_RESET_FILE
        loads a file, and refused them only while it read the file. A paused print was dropped without the cancel, so
        its heaters stayed on, and a print started over it kept the pause, so its own pauses didn't stop it. From the
        operator or from a macro, malformed or not, each is refused while paused, and the print resumes."""
        scripts = ("M23 other.gcode", "M23", "SDCARD_PRINT_FILE FILENAME=other.gcode", "SDCARD_PRINT_FILE",
                   "SDCARD_POWER_OFF_CONTINUES_PINT_FILE STATE=xx", "SDCARD_RESET_FILE")
        heaters = ("extruder", "heater_bed")
        for printer_id in PRINTERS:
            for sender in ("operator", "macro"):
                with self.subTest(printer=printer_id, sender=sender):
                    printer = FlowPrinter(printer_id, box=BoxSetup())
                    printer.start_print(slicer.print_with_pause("orca", printer_id).text, nozzle=220.)
                    sd = printer.lookup_object("virtual_sdcard")
                    before = (sd.current_file, sd.file_position, [printer.status(h)["target"] for h in heaters])
                    self.assertGreater(before[2][1], 0.)
                    for script in scripts:
                        command = script.split()[0]
                        if sender == "operator":
                            refusal = operator(printer, script)
                        else:
                            with self.assertRaises(printer.command_error) as caught:
                                printer.command(script)
                            refusal = str(caught.exception)
                        self.assertEqual(refusal, "%s can't run while a print is running or paused. Cancel the print "
                                                  "first." % command, script)
                        self.assertEqual(printer.status("print_stats")["state"], "paused")
                        self.assertTrue(printer.status("pause_resume")["is_paused"])
                        self.assertEqual((sd.current_file, sd.file_position,
                                          [printer.status(h)["target"] for h in heaters]), before)
                    self.assertIsNone(operator(printer, "RESUME"))
                    printer.reactor.advance(printer.reactor.monotonic())
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertIsNone(operator(printer, "SDCARD_RESET_FILE"))
                    self.assertEqual(printer.status("print_stats")["state"], "standby")

    def test_a_tool_on_no_box_is_refused_during_a_print(self):
        """With one Box, T4 to T15 name slots on no Box. Sent by the operator while paused, QIDI's tool change saved
        the tool, and the resume looked its slot up and shut Klipper down. It's refused before QIDI's code saves the
        tool, and the print resumes on its own. A tool on the Box still runs."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup(**LOADED))
                printer.set_filament_detected(True)
                printer.start_print(slicer.print_with_pause("orca", printer_id).text, nozzle=220.)
                self.assertTrue(printer.status("pause_resume")["is_paused"])
                tool = printer.variables().get("extrude_state")
                for script, refusal in (("T4", "T4 not run: it uses 2A, which is on no connected QIDI Box."),
                                        ("T15", "T15 not run: it uses 4D, which is on no connected QIDI Box."),
                                        ("T_MANAGER T=9", "T9 not run: it uses 3B, which is on no connected QIDI Box.")):
                    self.assertEqual(operator(printer, script), refusal)
                self.assertEqual(printer.variables().get("extrude_state"), tool)
                printer.responses.lines.clear()
                self.assertIsNone(operator(printer, "T0"))
                self.assertIsNone(operator(printer, "RESUME"))
                printer.reactor.advance(printer.reactor.monotonic())
                checks.assert_no_errors(self, printer)
                self.assertFalse(printer.is_shutdown())
                self.assertEqual(printer.status("print_stats")["state"], "complete")

    def test_the_chute_wipe_sent_from_over_the_bed_wipes_at_the_chute(self):
        """The Smart 5's wipe runs along Y at the toolhead's X, so VO_WIPE_NOZZLE_DROP and the end G-code's staged
        wipe, sent from over the bed, drove behind the bed outside the chute's window, and the Max 4 01.01.07.02's
        WIPE_NOZZLE_DROP, from the cutter, drove into its left motor mount. The wipe moves to the chute first on every
        printer."""
        for printer_id in PRINTERS:
            for script in ("VO_WIPE_NOZZLE_DROP", "VO_WIPE_NOZZLE_DROP PATTERN=MIXED", "WIPE_NOZZLE_DROP",
                           "OPTIMIZED_END_STAGED_NOZZLE_WIPE START_TEMP=0 FINAL_TEMP=300"):
                for at in ((20., 20., 20.), (150., 150., 20.)):
                    with self.subTest(printer=printer_id, script=script, at=at):
                        printer = FlowPrinter(printer_id, box=BoxSetup(**LOADED))
                        printer.idle(at=at)
                        printer.operator(script)
                        checks.assert_no_errors(self, printer)
                        self.assert_in_travel(printer)
                        self.assertIn(checks.chute(printer), [tuple(move.end[:2]) for move in printer.toolhead.moves])

    def test_qidis_wipe_sent_at_the_chute_wipes_where_it_is(self):
        """QIDI's Box flows send WIPE_NOZZLE_DROP at the chute, where it runs as QIDI's, with no move first."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup(**LOADED))
                printer.idle(at=(*checks.chute(printer), 20.))
                printer.operator("WIPE_NOZZLE_DROP")
                checks.assert_no_errors(self, printer)
                self.assert_in_travel(printer)
                self.assertNotIn("_VO_CHUTE_APPROACH", [command.name for command in printer.trace])

    def test_the_stream_delay_sweep_from_the_chute_comes_forward_first(self):
        """QIDI's TEST_STREAM_DELAY sweeps X across the full travel at the toolhead's Y, which from the chute ran into
        the rear frame. Behind the rear windows it first comes straight forward to chute_leave_y. Over the bed it
        sweeps as QIDI's does, and below Z5 it refuses as QIDI's does."""
        for printer_id in PRINTERS:
            for at in ("chute", (150., 150., 20.)):
                with self.subTest(printer=printer_id, at=at):
                    printer = FlowPrinter(printer_id, box=BoxSetup())
                    profile = printer.lookup_object("gcode_macro _vo_printer").variables
                    start = (*checks.chute(printer), 20.) if at == "chute" else at
                    printer.idle(at=start)
                    printer.operator("TEST_STREAM_DELAY")
                    checks.assert_no_errors(self, printer)
                    self.assert_in_travel(printer)
                    toolhead = printer.status("toolhead")
                    low, high = toolhead["axis_minimum"][0], toolhead["axis_maximum"][0]
                    y = start[1]
                    ends = [tuple(move.end[:3]) for move in printer.toolhead.moves]
                    if at == "chute":
                        y = float(profile["chute_leave_y"])
                        self.assertEqual(ends[0], (start[0], y, 20.))
                        ends = ends[1:]
                    self.assertEqual(ends, [(low + 5., y, 20.), ((high - low) / 2, y, 20.), (high - 5., y, 20.)])
                    self.assertEqual([method for method, _ in printer.lookup_object("webhooks").remote_calls],
                                     ["timelapse_newframe"])
            with self.subTest(printer=printer_id, at="low"):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                printer.idle(at=(*checks.chute(printer), 2.))
                self.assertRegex(operator(printer, "TEST_STREAM_DELAY") or "", "Toolhead z 2.000 to low")
                self.assertEqual(printer.toolhead.moves, [])

    def test_the_rear_window_y_is_where_the_rear_limits_start(self):
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                profile = printer.lookup_object("gcode_macro _vo_printer").variables
                self.assertEqual(float(profile["rear_window_y"]), min(y for y, _, _ in REAR_LIMITS[printer_id]))
                self.assertLessEqual(float(profile["chute_leave_y"]), float(profile["rear_window_y"]))

    def test_a_tool_change_left_without_its_end_drops_none_of_the_next_prints_moves(self):
        """QIDI's TOOL_CHANGE_START for two tools on one Box slot drops every move until TOOL_CHANGE_END. Sent by the
        operator between prints, or left by a print that ended or was cancelled inside the change, it dropped the next
        print's moves, so its levelling probed from the chute. A new print ends the change first."""
        tools = dict(LOADED, tools={0: "slot0", 1: "slot0"})
        for printer_id in FIRMWARE:
            alone = FlowPrinter(printer_id, box=BoxSetup(**tools))
            alone.set_filament_detected(True)
            alone.start_print(LONG_PRINT)
            for before in ("operator", "print"):
                with self.subTest(printer=printer_id, before=before):
                    printer = FlowPrinter(printer_id, box=BoxSetup(**tools))
                    printer.set_filament_detected(True)
                    if before == "operator":
                        printer.idle()
                        self.assertIsNone(operator(printer, "TOOL_CHANGE_START F=0 T=1"))
                    else:
                        printer.start_print("TOOL_CHANGE_START F=0 T=1\nG1 X120 Y120 F3000")
                    printer.start_print(LONG_PRINT)
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertEqual([move.end[:3] for move in printer.toolhead.moves],
                                     [move.end[:3] for move in alone.toolhead.moves])

    def test_the_probe_test_reads_the_load_cell_and_moves_nothing(self):
        """VO_TEST_PROBE reads QIDI's WEIGHTING_DEBUG_QUERY 36 times on an idle, cold printer, keeps the readings out
        of the console, and neither moves nor heats. With nobody pressing the nozzle it can't tell."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                printer.idle()
                printer.responses.lines.clear()
                printer.operator("VO_TEST_PROBE CONFIRM=1")
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.toolhead.moves, [])
                self.assertFalse([line for line in printer.responses.lines if "传感器数据" in line])
                self.assertEqual(printer.status("vo_probe_test")["result"], "INCONCLUSIVE")
                self.assertIn("No pressure change clearly above baseline noise was detected.",
                              "\n".join(printer.responses.lines))
                self.assertEqual(printer.status("vo_probe_test")["metrics"]["noise"], 0.)
                self.assertEqual(printer.status("extruder")["target"], 0.)
                self.assertEqual(printer.status("heater_bed")["target"], 0.)

    def test_levelling_and_the_mesh_from_the_chute_come_forward_first(self):
        """Z_TILT_ADJUST and BED_MESH_CALIBRATE travel straight to their first probe point, which from the chute went
        diagonally through the area behind the bed, on the Plus 5 through the chute's surround left of X75. With X and
        Y homed they first come straight forward to the bed's rear edge, whoever sends them. Over the bed they start
        as they always did."""
        for printer_id in PRINTERS:
            for script in ("Z_TILT_ADJUST", "BED_MESH_CALIBRATE"):
                for at in ("chute", (150., 150., 20.)):
                    printer = FlowPrinter(printer_id, box=BoxSetup())
                    if script not in printer.lookup_object("gcode").ready_gcode_handlers:
                        continue
                    with self.subTest(printer=printer_id, script=script, at=at):
                        km = printer.lookup_object("gcode_macro _km_globals").variables
                        start = (*checks.chute(printer), 20.) if at == "chute" else at
                        printer.idle(at=start)
                        printer.operator(script)
                        checks.assert_no_errors(self, printer)
                        self.assert_in_travel(printer)
                        first = tuple(printer.toolhead.moves[0].end[:2])
                        rear_edge = float(km["print_max"][1])
                        if start[1] > rear_edge:
                            self.assertEqual(first, (start[0], rear_edge))
                        else:
                            self.assertNotEqual(first[1], rear_edge)

    def test_homing_and_leveling_run_between_prints_and_inside_the_print(self):
        """The guard holds only during a print: between prints the operator homes and levels as before, and the print
        file's own start G-code homes, levels, and meshes."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                printer.idle(homed=False)
                printer.operator("G28")
                self.assertEqual(set(printer.toolhead.homed) & set("xyz"), set("xyz"))
                printer.operator("G91\nG1 X-10 F6000\nG90")
                printer.set_filament_detected(True)
                homes = checks.trace_homes(printer)
                start = slicer.print_from_start("qidistudio", printer_id, filaments=[slicer.Filament()], tool=0)
                printer.print_file(start.text + "\n")
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertTrue(homes)


if __name__ == "__main__":
    unittest.main()
