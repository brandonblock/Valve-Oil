"""A print whose file uses a tool with no QIDI Box slot on the printer, such as T4 with one Box. OrcaSlicer's
upload-and-print skips the print dialog, so nothing matches the file's tools to slots first. The resume of such a print
shut Klipper down and lost it (issue #903). Print start now asks for a slot, a tool change that gets to one pauses and
asks, and no resume or QIDI Box command run during a print may shut Klipper down, whatever is saved."""
from __future__ import annotations

import configparser
import itertools
from unittest.mock import patch

from installer.tests.gcode_flow import checks, qidi, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

PRINTERS = (*FIRMWARE, "q2")
ALL_LOADED = frozenset({"slot0", "slot1", "slot2", "slot3"})
RESUMES = ("RESUME", "TRY_RESUME_PRINT", "RESUME_PRINT")


def metadata(used, kinds=None, colors=None):
    """The lines OrcaSlicer ends a file with; `used` names the tools that print."""
    count = max(used) + 1
    kinds = kinds or ["PLA"] * count
    colors = colors or ["#FAFAFA"] * count
    return "\n; filament used [mm] = %s\n; filament_type = %s\n; filament_colour = %s\n" % (
        ", ".join("951.51" if tool in used else "0.00" for tool in range(count)), ";".join(kinds), ";".join(colors))


def box(**overrides):
    setup = dict(boxes=1, enable_box=1, current_tool=0, loaded_slot="slot16", inlets=ALL_LOADED,
                 tools={tool: "slot%d" % (tool,) for tool in range(4)})
    setup.update(overrides)
    return BoxSetup(**setup)


class ToolWithoutSlotCase(checks.FlowTestCase):
    def started(self, printer_id="max4", used=(1, 2, 3, 4), tool=3, *, setup=None, slicer_name="orca", filament=False,
                variables=None, tail=None, toolchanges=9):
        """A print from its start G-code, whose file uses the tools `used` and starts on `tool`."""
        printer = FlowPrinter(printer_id, box=setup or box(), variables=variables)
        printer.set_filament_detected(filament)
        job = slicer.print_from_start(slicer_name, printer_id, filaments=[slicer.Filament()] * 8, tool=tool,
                                      toolchanges=toolchanges)
        printer.print_file(job.text + (metadata(used) if tail is None else tail))
        return printer

    def changed(self, printer_id="max4", following=4, *, setup=None, slicer_name="orca", variables=None):
        """A print on T3 from 1D whose file changes to `following`."""
        setup = setup or box(loaded_slot="slot3", current_tool=3)
        printer = FlowPrinter(printer_id, box=setup, filament_detected=True, variables=variables)
        job = slicer.print_with_change(slicer_name, printer_id, filaments=[slicer.Filament()] * 8, current=3,
                                       following=following)
        printer.start_print(job.text)
        self.resume_xy = job.resume_xy
        return printer

    def send(self, printer, command):
        """Send `command`, which may fail as any command can. Any other error is one Klipper shuts down for."""
        try:
            printer.command(command)
        except printer.command_error:
            pass
        self.assertFalse(printer.is_shutdown(), printer.shutdown_message)

    def runout(self, printer):
        return printer.status("vo_box_runout_continue")

    def assert_asks(self, printer, tool, slot=None):
        """The print is paused, waiting for a slot for `tool`, with nothing failed."""
        self.assertFalse(printer.is_shutdown(), printer.shutdown_message)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertEqual(printer.status("print_stats")["state"], "paused")
        status = self.runout(printer)
        self.assertEqual((status["cause"], status["tool"], status["runout_slot"]),
                         ("no_slot", tool, tool if slot is None else slot))
        self.assertNotIn(16, status["choices"])
        printer.reactor.advance(printer.reactor.monotonic() + 5.)
        self.assertEqual(printer.status("vo_load_alert")["pause"]["reason"], "no_slot")
        self.assertEqual(printer.status("extruder")["target"], 0)

    def assert_printed(self, printer):
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertFalse(self.runout(printer)["runout"])


class PrintStartAsksTests(ToolWithoutSlotCase):
    def test_print_start_asks_for_the_tools_slot_before_anything_loads(self):
        """Every printer, both slicers: the print waits at its start, a resume asks again, and the chosen slot
        prints the tool."""
        for printer_id, slicer_name in itertools.product(PRINTERS, slicer.PACKS):
            with self.subTest(printer=printer_id, slicer=slicer_name):
                printer = self.started(printer_id, slicer_name=slicer_name)
                self.assert_asks(printer, 4)
                status = self.runout(printer)
                self.assertEqual(status["choices"], [0, 1, 2, 3])
                self.assertEqual((status["family"], status["color"]), ("PLA", "#FAFAFA"))
                self.assertEqual(printer.vendor.slot_loads, [])
                self.assertEqual([out for _, out in checks.pushed_out(printer.toolhead.moves) if out > .01], [])

                printer.command("RESUME")
                self.assert_asks(printer, 4)
                self.assertEqual(printer.vendor.slot_loads, [])

                printer.command("VO_RUNOUT_CONTINUE SLOT=0")
                self.assertEqual(printer.variables()["value_t4"], "slot0")
                self.assertEqual(printer.variables()["last_load_slot"], "slot3")
                self.assert_printed(printer)

    def test_each_tool_is_asked_about_in_turn(self):
        printer = self.started(used=(3, 4, 6))
        self.assert_asks(printer, 4)
        printer.command("VO_RUNOUT_CONTINUE SLOT=1")
        self.assert_asks(printer, 6)
        printer.command("RESUME")
        self.assert_asks(printer, 6)
        printer.command("VO_RUNOUT_CONTINUE SLOT=2")
        variables = printer.variables()
        self.assertEqual((variables["value_t4"], variables["value_t6"]), ("slot1", "slot2"))
        self.assert_printed(printer)

    def test_the_start_tool_itself_without_a_slot_is_asked_about(self):
        printer = self.started(used=(3, 4), tool=4)
        self.assert_asks(printer, 4)
        printer.command("VO_RUNOUT_CONTINUE SLOT=2")
        self.assertEqual(printer.variables()["last_load_slot"], "slot2")
        self.assert_printed(printer)

    def test_a_tool_on_the_external_spool_beside_box_tools_is_asked_about(self):
        """QIDI's tool change can't load the external spool either, and resuming from it shut Klipper down the same
        way."""
        setup = box(tools={0: "slot0", 1: "slot16"})
        printer = self.started(used=(0, 1), tool=0, setup=setup)
        self.assert_asks(printer, 1, slot=16)
        printer.command("VO_RUNOUT_CONTINUE SLOT=1")
        self.assert_printed(printer)

    def test_a_print_that_can_print_as_it_is_isnt_asked_about(self):
        """Tools the Box has, the slot a second Box adds, a file on one tool or all on the external spool, a file that
        doesn't name its tools, and a printer without a Box."""
        external = {tool: "slot16" for tool in range(5)}
        cases = {
            "every tool has a slot": dict(used=(0, 1, 2, 3)),
            "the second Box has it": dict(setup=box(boxes=2, tools={t: "slot%d" % (t,) for t in range(8)})),
            "one tool": dict(used=(4,), tool=4, filament=True, toolchanges=0),
            "all on the external spool": dict(setup=box(tools=external), filament=True),
            "tools not named": dict(tail="\n"),
            "Box off": dict(setup=box(enable_box=0), filament=True),
            "no Box": dict(setup=BoxSetup(), filament=True),
        }
        for name, case in cases.items():
            with self.subTest(name):
                self.assert_printed(self.started(**case))

    def test_filament_from_the_external_spool_at_the_toolhead_is_asked_about_first(self):
        """Print start's own question comes before anything about slots, and answering it prints every tool from the
        external spool."""
        printer = self.started(filament=True)
        self.assertEqual(self.runout(printer)["cause"], "")
        self.assertTrue(printer.status("gcode_macro _VO_START_SPOOL_CHOICE")["pending"])
        printer.command("RESUME")
        self.assert_printed(printer)

    def test_cancelling_ends_the_question(self):
        printer = self.started()
        printer.command("CANCEL_PRINT")
        checks.assert_no_errors(self, printer)
        self.assertFalse(self.runout(printer)["runout"])
        self.assertFalse(printer.status("gcode_macro _VO_START_LOAD_RETRY")["pending"])

    def test_only_a_slot_with_the_files_material_or_none_set_is_taken(self):
        """1A holds PLA and 1B PETG; 1C and 1D have no material set, so the operator decides on those."""
        variables = {"filament_slot0": 7, "color_slot0": 1, "vendor_slot0": 1,
                     "filament_slot1": 39, "color_slot1": 1, "vendor_slot1": 1}
        printer = self.started(variables=variables)
        self.assertEqual(self.runout(printer)["choices"], [0, 2, 3])
        for slot in (1, 4, 16):
            with self.subTest(refused=slot):
                with self.assertRaises(printer.command_error):
                    printer.gcode.run_script("VO_RUNOUT_CONTINUE SLOT=%d" % (slot,))
                self.assert_asks(printer, 4)
        printer.command("VO_RUNOUT_CONTINUE SLOT=0")
        self.assertEqual(printer.status("print_stats")["state"], "complete")


class ToolChangeAsksTests(ToolWithoutSlotCase):
    def test_a_change_to_a_tool_with_no_slot_pauses_asks_and_carries_on(self):
        """The slicer's own G-code before the change isn't always Valve Oil's, so a print can still get to one. Every
        way to resume used to shut Klipper down here."""
        for printer_id, slicer_name in itertools.product(PRINTERS, slicer.PACKS):
            with self.subTest(printer=printer_id, slicer=slicer_name):
                printer = self.changed(printer_id, slicer_name=slicer_name)
                self.assert_asks(printer, 4)
                self.assertEqual(printer.variables()["extrude_state"], 4)
                paused = len(printer.toolhead.moves)
                for resume in RESUMES:
                    printer.command(resume)
                    self.assert_asks(printer, 4)
                printer.command("VO_RUNOUT_CONTINUE SLOT=0")
                self.assertEqual(printer.variables()["value_t4"], "slot0")
                self.assertEqual(printer.variables()["last_load_slot"], "slot0")
                self.assert_printed(printer)
                # The file goes on from where the pause was, so it has to be the chute.
                last = next(index for index, move in enumerate(printer.toolhead.moves)
                            if index >= paused and move.end[:2] == self.resume_xy)
                checks.assert_purges_only_at_the_chute(self, printer, paused, last)
                checks.assert_rear_moves_around_the_chute(self, printer)

    def test_a_paused_prints_own_tool_that_loses_its_slot_is_asked_about(self):
        """The mapping can change before the resume, as when a second Box is gone."""
        printer = FlowPrinter("max4", box=box(loaded_slot="slot3", current_tool=3), filament_detected=True)
        printer.start_print("G1 X100 Y100 F6000\nPAUSE\nG1 X110 Y100")
        printer.command('SAVE_VARIABLE VARIABLE=value_t3 VALUE=\'"slot9"\'')
        for resume in RESUMES:
            printer.command(resume)
            self.assert_asks(printer, 3, slot=9)
        printer.command("VO_RUNOUT_CONTINUE SLOT=1")
        self.assert_printed(printer)


class NoResumeShutsKlipperDownTests(ToolWithoutSlotCase):
    """A resume during a print may refuse, ask, or stay paused, and never shuts Klipper down. Each saved state is one
    QIDI's code, an older release, or the operator can leave."""

    TOOLS = (-2, -1, 0, 3, 4, 7, 15, 16, "None")
    SLOTS = ("slot0", "slot3", "slot4", "slot15", "slot16", "slot-1", "slot", "", "None", 3)
    LOADED = ("slot0", "slot9", "slot16", "slot-1", "", "None")

    def states(self):
        """Each value against the others' usual one, then the bad ones together."""
        usual = dict(extrude_state=3, value_t3="slot3", last_load_slot="slot3")
        for tool in self.TOOLS:
            yield dict(usual, extrude_state=tool)
        for slot in self.SLOTS:
            yield dict(usual, value_t3=slot)
        for slot in self.LOADED:
            yield dict(usual, last_load_slot=slot)
        for slot, loaded in itertools.product(("slot9", "slot-1", ""), ("slot9", "slot16", "")):
            yield dict(usual, value_t3=slot, last_load_slot=loaded)

    def paused(self, printer_id, filament):
        printer = FlowPrinter(printer_id, box=box(loaded_slot="slot3", current_tool=3), filament_detected=True)
        printer.start_print("G1 X100 Y100 F6000\nPAUSE\nG1 X110 Y100")
        printer.set_filament_detected(filament)
        return printer

    def sweep(self, printer_id):
        printer = None
        for number, state in enumerate(self.states()):
            for resume, filament in ((RESUMES[number % 3], True), (RESUMES[(number + 1) % 3], False)):
                with self.subTest(printer=printer_id, resume=resume, filament=filament, **state):
                    if printer is None or not printer.status("pause_resume")["is_paused"] or printer.is_shutdown():
                        printer = self.paused(printer_id, filament)
                    printer.set_filament_detected(filament)
                    for name, value in state.items():
                        printer.vendor.save_direct(name, value)
                    self.send(printer, resume)
                    self.assertIn(printer.status("print_stats")["state"], ("paused", "complete"))

    def test_max4(self):
        self.sweep("max4")

    def test_plus5(self):
        self.sweep("plus5")

    def test_smart5(self):
        self.sweep("smart5")

    def test_q2(self):
        self.sweep("q2")


class QidiErrorsDuringAPrintTests(ToolWithoutSlotCase):
    """Klipper shuts down on any error but its own command error, and QIDI's compiled Box code raises others when
    something it looks up is missing (issue #903). During a print each command ends as a failed command instead."""

    ERRORS = (configparser.Error("Unknown config object 'box_stepper slot4'"), KeyError("slot4"),
              AttributeError("'NoneType' object has no attribute 'do_move'"), TypeError("bad operand"),
              ValueError("invalid literal for int()"), IndexError("list index out of range"))
    PAUSED = ("TRY_RESUME_PRINT", "LOAD_FILAMENT_CONTROL SLOT=0", "UNLOAD_FILAMENT_CONTROL SLOT=3",
              "EJECT_FILAMENT_CONTROL SLOT=3", "FLOW_RETRY", "FLOW_STOP", "EXTRUSION_AND_FLUSH HOTEND=220",
              "CLEAR_TOOLCHANGE_STATE", "T_MANAGER T=1")

    def failing(self, name, error):
        """QIDI's own command `name` raises `error`, however often it runs."""
        def fail(controller, gcmd):
            raise error
        return patch.object(qidi.MultiColorController, "cmd_" + name, fail)

    def test_an_error_while_paused_leaves_the_print_paused(self):
        for command, error in zip(self.PAUSED, itertools.cycle(self.ERRORS)):
            with self.subTest(command=command, error=type(error).__name__), self.failing(command.split()[0], error):
                printer = FlowPrinter("max4", box=box(loaded_slot="slot3", current_tool=3), filament_detected=True)
                printer.start_print("G1 X100 Y100 F6000\nPAUSE\nG1 X110 Y100")
                self.send(printer, command)
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                self.assertTrue(printer.status("pause_resume")["is_paused"])
                self.send(printer, "CANCEL_PRINT")
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")

    def test_every_error_in_a_resume_leaves_the_print_paused_with_the_nozzle_off(self):
        for printer_id in PRINTERS:
            for error in self.ERRORS:
                with self.subTest(printer=printer_id, error=type(error).__name__), \
                        self.failing("TRY_RESUME_PRINT", error):
                    printer = FlowPrinter(printer_id, box=box(loaded_slot="slot3", current_tool=3),
                                          filament_detected=True)
                    printer.start_print("G1 X100 Y100 F6000\nPAUSE\nG1 X110 Y100")
                    with self.assertRaisesRegex(printer.command_error, "still paused"):
                        printer.command("RESUME")
                    self.assertFalse(printer.is_shutdown(), printer.shutdown_message)
                    self.assertEqual(printer.status("print_stats")["state"], "paused")
                    self.assertEqual(printer.status("extruder")["target"], 0)

    def test_an_error_in_a_tool_change_or_a_print_starts_load_pauses_the_print(self):
        self.expect_errors("vo_box_flow_recovery: ", "each error is logged where the print's command caught it")
        for error in self.ERRORS:
            with self.subTest("tool change", error=type(error).__name__), self.failing("T_MANAGER", error):
                printer = self.changed(following=1)
                self.assertFalse(printer.is_shutdown(), printer.shutdown_message)
                self.assertEqual(printer.status("print_stats")["state"], "paused")
            with self.subTest("print start", error=type(error).__name__), self.failing("BOX_PRINT_START", error):
                printer = self.started(used=(2, 3))
                self.assertFalse(printer.is_shutdown(), printer.shutdown_message)
                self.assertEqual(printer.status("print_stats")["state"], "paused")

    def test_a_resume_with_no_print_doesnt_shut_klipper_down(self):
        """One sent just as the print ends runs after it, with the print's last tool still saved."""
        for printer_id in PRINTERS:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=box(loaded_slot="slot3", current_tool=3), filament_detected=True)
                printer.start_print("G1 X100 Y100 F6000")
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                printer.vendor.save_direct("extrude_state", 4)
                printer.set_filament_detected(False)
                for resume in RESUMES:
                    self.send(printer, resume)
                self.assertEqual(printer.status("extruder")["target"], 0)

    def test_between_prints_klipper_treats_an_error_as_it_does(self):
        """Hiding a fault with nothing to lose would hide it from the operator."""
        with self.failing("LOAD_FILAMENT_CONTROL", KeyError("slot4")):
            printer = FlowPrinter("max4", box=box(loaded_slot="slot3", current_tool=3), filament_detected=False)
            printer.idle()
            with self.assertRaises(KeyError):
                printer.command("LOAD_FILAMENT_CONTROL SLOT=0")
            self.assertTrue(printer.is_shutdown())
