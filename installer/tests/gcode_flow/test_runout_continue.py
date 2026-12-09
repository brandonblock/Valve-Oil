"""A print paused by a runout, continued from another Box slot, the refilled one, or the external spool with
VO_RUNOUT_CONTINUE (Valve Oil's box_runout_continue module), on every printer; and the pause alert's reason
(vo_load_alert) for a runout and for the operator's own pause."""
from __future__ import annotations

from unittest.mock import patch

from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

PRINT_TEMPERATURE = 220.
AT = (150., 150.)
TOOLS = {0: "slot0", 1: "slot2"}
END = ["OPTIMIZED_END_PRINT_FILAMENT_PREP T=0", "OPTIMIZED_END_NOZZLE_COOLDOWN_START EXHAUST_SPEED=0"]
# Filaments in QIDI's officiall_filas_list.cfg, by ID, as firmware before 01.01.07.01 saves them.
PLA_MATTE, PLA_SILK, PLA_CF, PLA_BASIC, PETG_BASIC = 2, 4, 5, 7, 39
WHITE, BLACK = 1, 2


def filaments(**slots):
    """Saved variables for each slot's filament: slot=(filament ID, color ID)."""
    variables = {}
    for slot, (filament, color) in slots.items():
        number = slot.removeprefix("slot")
        variables.update({f"filament_slot{number}": filament, f"color_slot{number}": color,
                          f"vendor_slot{number}": 1})
    return variables


def box(**overrides):
    setup = dict(boxes=1, enable_box=1, loaded_slot="slot0", current_tool=0, tools=dict(TOOLS),
                 inlets=frozenset({"slot0", "slot1", "slot2"}))
    setup.update(overrides)
    return BoxSetup(**setup)


class RunoutContinueTests(checks.FlowTestCase):
    def runout(self, printer_id, setup=None, after=(), variables=None):
        """A print on T0 whose slot, 1A, runs out partway, then `after`. On the printer the toolhead sensor's runout
        G-code, VO_FILAMENT_SENSOR_RUNOUT, runs once the line running when the sensor tripped finishes; here the trip
        is a line and the runout G-code the next. The tail is past the hub by then."""
        printer = FlowPrinter(printer_id, box=setup or box(), variables=variables)
        sensor = printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper

        def trip(gcmd):
            printer.vendor.inlets.discard("slot0")
            printer.vendor.hub_slot = None
            sensor.filament_present = False

        printer.gcode.register_command("TEST_SLOT_RUNS_OUT", trip)
        x, y = AT
        before = [
            f"G1 X{x - 10:g} Y{y:g} F12000",
            "G1 Z2 F600",
            f"G1 X{x:g} Y{y:g} E0.5 F3000",
            "TEST_SLOT_RUNS_OUT",
            "VO_FILAMENT_SENSOR_RUNOUT",
        ]
        rest = [f"G1 X{x + 5:g} Y{y:g} E0.25 F3000", *after, f"G1 X{x:g} Y{y:g} E0.25 F3000"]
        printer.start_print("\n".join(before + rest), nozzle=PRINT_TEMPERATURE)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertEqual(printer.status("print_stats_manager")["sub_status"], "box_filament_exhausted")
        return printer, len(before)

    def external_runout(self, printer_id, after=(), variables=None):
        """A print on T0 from the external spool, with Use QIDI Box off and a Box connected, whose filament runs out
        partway (it broke, or the spool ended)."""
        setup = box(enable_box=0, loaded_slot="slot16", tools={0: "slot0"})
        printer = FlowPrinter(printer_id, box=setup, variables=variables)
        printer.set_filament_detected(True)
        printer.vendor.hub_slot = None
        sensor = printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper

        def trip(gcmd):
            sensor.filament_present = False

        printer.gcode.register_command("TEST_EXTERNAL_RUNS_OUT", trip)
        x, y = AT
        before = [
            f"G1 X{x - 10:g} Y{y:g} F12000",
            "G1 Z2 F600",
            f"G1 X{x:g} Y{y:g} E0.5 F3000",
            "TEST_EXTERNAL_RUNS_OUT",
            "VO_FILAMENT_SENSOR_RUNOUT",
        ]
        rest = [f"G1 X{x + 5:g} Y{y:g} E0.25 F3000", *after, f"G1 X{x:g} Y{y:g} E0.25 F3000"]
        printer.start_print("\n".join(before + rest), nozzle=PRINT_TEMPERATURE)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertEqual(printer.status("print_stats_manager")["sub_status"], "ext_filament_exhausted")
        return printer

    def continue_from(self, printer, slot):
        printer.trace.clear()
        printer.command("VO_RUNOUT_CONTINUE SLOT=%d" % (slot,))

    def settle(self, printer, seconds=5.):
        """Let the pause settle, as Klipper's clock moves on while the printer waits."""
        printer.reactor.advance(printer.reactor.monotonic() + seconds)

    def test_the_status_names_the_runout_the_tool_and_the_choices(self):
        """Valve Oil UI and the VO screen read which tool is paused on which slot, and what it can continue from:
        every loaded slot when the filament that ran out has no type, then the external spool."""
        printer, _ = self.runout("max4")
        status = printer.status("vo_box_runout_continue")
        self.assertEqual(status, {"runout": True, "source": "box", "tool": 0, "runout_slot": 0, "family": "",
                                  "choices": [1, 2, 16], "suggested": -1, "continuing": -1, "error": ""})

    def test_the_pause_alert_names_a_runout_and_not_the_operators_pause(self):
        """The runout pauses on its own, so vo_load_alert reports why once the pause settles; Pause from Moonraker
        is the operator's and reports nothing."""
        printer = self.external_runout("max4")
        self.settle(printer)
        self.assertEqual(printer.status("vo_load_alert")["pause"]["reason"], "external_runout")
        printer, _ = self.runout("max4")
        self.settle(printer)
        self.assertEqual(printer.status("vo_load_alert")["pause"]["reason"], "box_runout")

        printer = FlowPrinter("max4", box=box())
        job = slicer.print_with_pause("orca", "max4")
        printer.start_print(job.text, nozzle=PRINT_TEMPERATURE)
        self.settle(printer)
        self.assertEqual(printer.status("vo_load_alert")["pause"]["reason"], "paused_by_print")

        printer = FlowPrinter("max4", box=box())
        gcode = printer.gcode

        def moonraker_pause(gcmd):
            # Pause from Moonraker arrives between two lines of the file. Here it runs as a line, so its script
            # runs inside that line's hold on the G-code lock.
            with patch.object(gcode, "run_script", gcode.run_script_from_command):
                printer.lookup_object("webhooks")._endpoints["pause_resume/pause"](None)

        gcode.register_command("TEST_MOONRAKER_PAUSE", moonraker_pause)
        x, y = AT
        printer.start_print(f"G1 X{x:g} Y{y:g} E0.1 F3000\nTEST_MOONRAKER_PAUSE\nG1 X{x + 5:g} Y{y:g} E0.1 F3000",
                            nozzle=PRINT_TEMPERATURE)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.settle(printer, 60.)
        self.assertIsNone(printer.status("vo_load_alert")["pause"])

    def test_slots_are_offered_by_material_family_in_any_color(self):
        """1A's red PLA Matte ran out. Another PLA, Silk or filled, is offered in any color, the one QIDI's reload
        would pick (same filament and color) first, and PETG isn't; continuing from it is refused."""
        cases = {
            "another color": (filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE),
                                        slot2=(PETG_BASIC, BLACK)), [1, 16], -1),
            "the same filament first": (filaments(slot0=(PLA_MATTE, BLACK), slot1=(PLA_SILK, WHITE),
                                                  slot2=(PLA_MATTE, BLACK)), [2, 1, 16], 2),
            "a filled filament to its plain one": (filaments(slot0=(PLA_CF, BLACK), slot1=(PLA_BASIC, WHITE),
                                                             slot2=(PETG_BASIC, BLACK)), [1, 16], -1),
        }
        for case, (variables, choices, suggested) in cases.items():
            with self.subTest(case):
                printer, _ = self.runout("max4", variables=variables)
                status = printer.status("vo_box_runout_continue")
                self.assertEqual((status["family"], status["choices"], status["suggested"]),
                                 ("PLA", choices, suggested))
        printer, _ = self.runout("max4", variables=cases["another color"][0])
        with self.assertRaisesRegex(printer.command_error, "1C holds PETG, not PLA like the filament that ran out"):
            self.continue_from(printer, 2)
        printer.responses.lines.clear()
        self.assertEqual(printer.variables()["value_t1"], "slot2")
        self.assertEqual(printer.variables()["value_t0"], "slot0")
        self.continue_from(printer, 1)
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["value_t0"], "slot1")
        self.assertEqual(printer.status("extruder")["target"], PRINT_TEMPERATURE)

    def test_filaments_qidi_resolves_on_newer_firmware(self):
        """01.01.07.01 on publishes each slot's filament in box_extras and the external spool's in
        multi_color_controller, with saved IDs such as QFA94 that QIDI's list file doesn't hold."""
        printer, _ = self.runout("max4", variables={"filament_slot0": "QFA94", "filament_slot1": "QFA95"})
        infos = [{"index": 0, "filament_type": "PLA-CF", "filament_str": "PLA-CF", "vendor_str": "QIDI",
                  "color_rgb_str": ["060606"]},
                 {"index": 1, "filament_type": "PLA", "filament_str": "PLA Basic", "vendor_str": "QIDI",
                  "color_rgb_str": ["FAFAFA"]},
                 {"index": 2, "filament_type": "PETG", "filament_str": "PETG Basic", "vendor_str": "QIDI",
                  "color_rgb_str": ["060606"]}]
        extras = printer.lookup_object("box_extras")
        status = extras.get_status

        def resolved(eventtime=None):
            current = dict(status(eventtime))
            current["boxes"] = [{**current["boxes"][0], "filament_info": infos}]
            return current

        with patch.object(extras, "get_status", resolved):
            runout = printer.status("vo_box_runout_continue")
        self.assertEqual((runout["family"], runout["choices"]), ("PLA", [1, 16]))

    def test_an_external_runout_continues_from_a_box_slot_and_the_box_goes_back_off(self):
        """The external spool set to PLA ran out with the Box connected and Use QIDI Box off. 1C holds PLA: Use QIDI
        Box turns on for the rest of the print, QIDI's resume loads 1C through the hub, and the print's end turns
        Use QIDI Box back off."""
        variables = {**filaments(slot16=(PLA_BASIC, WHITE), slot1=(PETG_BASIC, WHITE), slot2=(PLA_MATTE, BLACK))}
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = self.external_runout(printer_id, variables=variables)
                status = printer.status("vo_box_runout_continue")
                self.assertEqual((status["runout"], status["source"], status["runout_slot"], status["family"],
                                  status["choices"]), (True, "external", 16, "PLA", [2]))
                with self.assertRaisesRegex(printer.command_error, "the external spool ran out"):
                    self.continue_from(printer, 16)
                printer.responses.lines.clear()
                self.continue_from(printer, 2)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertIn("TRY_RESUME_PRINT", [c.name for c in printer.trace])
                self.assertEqual(printer.variables()["value_t0"], "slot2")
                self.assertEqual(printer.variables()["last_load_slot"], "slot2")
                self.assertEqual(printer.variables()["enable_box"], 1)
                self.assertEqual(printer.variables()["vo_box_on_for_runout"], 1)
                self.assertEqual(printer.status("extruder")["target"], PRINT_TEMPERATURE)

        printer = self.external_runout("max4", variables=variables, after=END)
        self.continue_from(printer, 2)
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["enable_box"], 0)
        self.assertEqual(printer.variables()["vo_box_on_for_runout"], 0)

    def test_an_external_runout_with_no_type_offers_every_loaded_slot(self):
        printer = self.external_runout("max4", variables=filaments(slot1=(PETG_BASIC, WHITE)))
        status = printer.status("vo_box_runout_continue")
        self.assertEqual((status["family"], status["choices"]), ("", [0, 1, 2]))

    def test_an_external_runout_without_a_box_leaves_the_runout_screen_to_the_pause_card(self):
        printer = self.external_runout("max4")
        printer.vendor.save("box_count", 0)
        self.assertFalse(printer.status("vo_box_runout_continue")["runout"])
        self.settle(printer)
        self.assertEqual(printer.status("vo_load_alert")["pause"]["reason"], "external_runout")

    def test_a_box_runout_continues_from_the_external_spool(self):
        """1A ran out and the operator chose the external spool, with the Box's and the spool's tubes merged before
        the toolhead. Use QIDI Box turns off for the rest of the print, QIDI's external load heats and waits, the
        operator pushes filament in, and the print resumes once it's loaded. The print's end turns Use QIDI Box back
        on."""
        printer, _ = self.runout("max4", after=END)
        self.continue_from(printer, 16)
        checks.assert_no_errors(self, printer)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertEqual(printer.variables()["enable_box"], 0)
        self.assertEqual(printer.variables()["vo_box_off_for_external_tool"], 1)
        self.assertEqual(printer.variables()["last_load_slot"], "slot16")
        self.assertIn("LOAD_FILAMENT_CONTROL", [c.name for c in printer.trace])
        self.assertEqual(printer.status("vo_box_runout_continue")["continuing"], 16)
        self.settle(printer, 30.)
        self.assertTrue(printer.status("vo_load_alert")["waiting"], "the load alert calls the operator")
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        printer.set_filament_detected(True)
        self.settle(printer, 30.)
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.status("vo_box_runout_continue")["continuing"], -1)
        self.assertEqual(printer.variables()["enable_box"], 1)
        self.assertEqual(printer.variables()["vo_box_off_for_external_tool"], 0)

    def test_an_external_load_that_is_stopped_turns_the_box_back_on(self):
        printer, _ = self.runout("max4")
        self.continue_from(printer, 16)
        self.settle(printer, 10.)
        printer.command("FLOW_STOP")
        self.settle(printer, 5.)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        status = printer.status("vo_box_runout_continue")
        self.assertEqual(status["continuing"], -1)
        self.assertIn("The external spool didn't load", status["error"])
        self.assertEqual(printer.variables()["enable_box"], 1)
        self.assertEqual(printer.variables()["vo_box_off_for_external_tool"], 0)
        self.assertEqual(status["choices"], [1, 2, 16], "the operator can choose again")

    def test_continue_from_another_slot_loads_it_and_resumes_the_print(self):
        """The tool's slot becomes the chosen one, QIDI's resume loads it at the chute, and the print carries on where
        it stopped at its temperature, purging only at the chute."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer, resume_line = self.runout(printer_id)
                paused_at = len(printer.toolhead.moves)
                self.continue_from(printer, 1)

                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["value_t0"], "slot1")
                self.assertEqual(printer.variables()["last_load_slot"], "slot1")
                self.assertEqual(printer.variables()["value_t1"], "slot2")
                resumed_at = printer.moves_from_line(resume_line)
                checks.assert_purges_only_at_the_chute(self, printer, paused_at, resumed_at)
                checks.assert_rear_moves_around_the_chute(self, printer)
                self.assertEqual(printer.toolhead.moves[resumed_at - 1].end[:3], (*AT, 2.))
                self.assertEqual(printer.status("extruder")["target"], PRINT_TEMPERATURE)
                self.assertEqual(printer.status("vo_box_runout_continue")["runout"], False)

    def test_later_changes_to_the_tool_use_the_new_slot(self):
        """After the continue the print changes to T1 (2C) and back to T0, which loads 1B, not the empty 1A."""
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=220)]
        changes = []
        for current, following in ((0, 1), (1, 0)):
            context = slicer.change_filament_context(filaments, current, following, slicer.Layer())
            changes += slicer.expand(slicer.pack_file("orca", "max4", "change_filament.gcode"), context).splitlines()
            changes.append(f"G1 X{AT[0]:g} Y{AT[1]:g} E0.25 F3000")
        printer, _ = self.runout("max4", after=changes)
        self.continue_from(printer, 1)

        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual([c.line for c in printer.trace if c.name == "T_MANAGER"], ["T_MANAGER T=1", "T_MANAGER T=0"])
        loaded = [c.line.split("VALUE=")[1] for c in printer.trace
                  if c.line.startswith("SAVE_VARIABLE VARIABLE=last_load_slot")]
        self.assertEqual(loaded, ["'\"slot1\"'", "'\"slot16\"'", "'\"slot2\"'", "'\"slot16\"'", "'\"slot1\"'"])

    def test_continue_from_the_refilled_slot_resumes_from_it(self):
        """A new spool in the slot that ran out: QIDI feeds it to the hub, and the resume pulls it back and loads it."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer, _ = self.runout(printer_id)
                printer.vendor.inlets.add("slot0")
                printer.vendor.hub_slot = "slot0"
                self.continue_from(printer, 0)

                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["value_t0"], "slot0")
                self.assertEqual(printer.variables()["last_load_slot"], "slot0")
                self.assertEqual(printer.status("extruder")["target"], PRINT_TEMPERATURE)

    def test_refused_without_a_runout_pause_or_filament_in_the_slot(self):
        """Nothing saves, heats, or moves when the command is refused."""
        cases = {
            "the empty slot that ran out": (0, "1A has no filament at its inlet"),
            "a slot on no Box": (5, "slot 5 isn't on a connected Box"),
        }
        for case, (slot, message) in cases.items():
            with self.subTest(case):
                printer, _ = self.runout("max4")
                moves = len(printer.toolhead.moves)
                with self.assertRaisesRegex(printer.command_error, message):
                    self.continue_from(printer, slot)
                self.assertEqual([c.name for c in printer.trace], ["VO_RUNOUT_CONTINUE"])
                self.assertEqual(len(printer.toolhead.moves), moves)
                self.assertTrue(printer.status("pause_resume")["is_paused"])
                self.assertEqual(printer.status("extruder")["target"], 0.)

        with self.subTest("a pause from the slicer"):
            printer = FlowPrinter("max4", box=box())
            job = slicer.print_with_pause("orca", "max4")
            printer.start_print(job.text, nozzle=PRINT_TEMPERATURE)
            self.assertTrue(printer.status("pause_resume")["is_paused"])
            with self.assertRaisesRegex(printer.command_error, "isn't paused for a spool that ran out"):
                self.continue_from(printer, 1)
            self.assertEqual([c.name for c in printer.trace], ["VO_RUNOUT_CONTINUE"])

        with self.subTest("a pause in the next print, after the runout print was cancelled"):
            printer, _ = self.runout("max4")
            printer.command("CANCEL_PRINT")
            job = slicer.print_with_pause("orca", "max4")
            printer.start_print(job.text, nozzle=PRINT_TEMPERATURE)
            self.assertTrue(printer.status("pause_resume")["is_paused"])
            self.assertFalse(printer.status("vo_box_runout_continue")["runout"])
            with self.assertRaisesRegex(printer.command_error, "isn't paused for a spool that ran out"):
                self.continue_from(printer, 1)

        with self.subTest("a slot whose inlet sensor isn't reported"):
            printer, _ = self.runout("max4")
            printer.vendor.stepper("slot1").get_status = lambda eventtime=None: {}
            with self.assertRaisesRegex(printer.command_error, "1B has no filament at its inlet"):
                self.continue_from(printer, 1)
            self.assertEqual(printer.variables()["value_t0"], "slot0")

        with self.subTest("a second request after the print resumed"):
            printer, _ = self.runout("max4")
            self.continue_from(printer, 1)
            with self.assertRaisesRegex(printer.command_error, "isn't paused for a spool that ran out"):
                self.continue_from(printer, 2)
            self.assertEqual(printer.variables()["value_t0"], "slot1")

    def test_a_request_while_one_runs_is_refused_and_the_status_names_the_slot(self):
        printer, _ = self.runout("max4")
        stepper = printer.vendor.stepper("slot1")
        load = stepper.extruder_load_single_func
        seen = {}

        def loading():
            seen["status"] = printer.status("vo_box_runout_continue")
            try:
                printer.gcode.run_script_from_command("VO_RUNOUT_CONTINUE SLOT=2")
            except printer.command_error as e:
                seen["refused"] = str(e)
            return load()

        stepper.extruder_load_single_func = loading
        self.continue_from(printer, 1)
        self.assertEqual(seen["status"]["continuing"], 1)
        self.assertIn("already continuing from 1B", seen["refused"])
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["value_t0"], "slot1")

    def test_a_failed_load_stays_paused_keeps_the_tools_slot_and_says_why(self):
        """The resume stops before printing. The tool keeps the slot it had, so the next try starts from what the
        printer holds, and the status and the error give QIDI's reason."""
        cases = {
            # The old tail still at the hub, and its unload's motor homing times out.
            "the unload raises": (dict(hub="slot0", unload_error="Communication timeout during homing"),
                                  "Communication timeout during homing"),
            # Filament at the hub that QIDI has no record of: its resume refuses without loading.
            "QIDI's resume refuses": (dict(hub="slot1", loaded_slot="slot16"), None),
        }
        for case, (overrides, reason) in cases.items():
            for printer_id in FIRMWARE:
                with self.subTest(case, printer=printer_id):
                    printer, _ = self.runout(printer_id, box(**overrides))
                    printer.vendor.hub_slot = overrides["hub"]
                    with self.assertRaisesRegex(printer.command_error, "1B didn't load, so the print is still paused"):
                        self.continue_from(printer, 1)

                    self.assertTrue(printer.status("pause_resume")["is_paused"])
                    self.assertEqual(printer.status("print_stats")["state"], "paused")
                    self.assertEqual(printer.variables()["value_t0"], "slot0")
                    status = printer.status("vo_box_runout_continue")
                    self.assertTrue(status["runout"])
                    self.assertEqual(status["continuing"], -1)
                    self.assertIn("1B didn't load", status["error"])
                    if reason:
                        self.assertIn(reason, status["error"])
                    elif printer.vendor.box_extras_0702:
                        self.assertIn("QDE_004_021", status["error"])
                    # A second try is still a runout continue, though QIDI cleared its sub status on the error.
                    printer.vendor.unload_error = None
                    printer.vendor.hub_slot = None
                    self.continue_from(printer, 1)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertEqual(printer.variables()["value_t0"], "slot1")
