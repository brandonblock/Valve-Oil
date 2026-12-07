"""The printer survey's tracer (scripts/printer_survey/vo_survey_trace.py) on a printer running QIDI's Box flows: it
logs commands nested under what ran them, QIDI's calls, positions, and status changes, and changes nothing the
printer does. The harness's QIDI stand-ins stand for QIDI's compiled modules."""
from __future__ import annotations

import types
from unittest.mock import patch

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.helpers import temp_path
from scripts.printer_survey import vo_survey_trace as tracer

LOADED = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)


class SurveyTraceTests(checks.FlowTestCase):
    def setUp(self):
        # The stand-ins' module plays QIDI's compiled modules.
        patcher = patch.object(tracer, "VENDOR_PY_MODULES", tracer.VENDOR_PY_MODULES + ("qidi",))
        patcher.start()
        self.addCleanup(patcher.stop)

    def traced(self, *, max_bytes=tracer.MAX_BYTES, endpoints=None):
        printer = FlowPrinter("max4", box=BoxSetup(**LOADED))
        printer.idle()
        printer.toolhead.extruder.heater.targets.clear()
        if endpoints is not None:
            printer.lookup_object("webhooks")._endpoints = endpoints
        log = temp_path("vo-survey-trace-") / "trace.log"
        trace = tracer.SurveyTrace(types.SimpleNamespace(get_printer=lambda: printer), log_path=str(log),
                                   max_bytes=max_bytes)
        trace._ready()
        return printer, trace, log

    def lines(self, trace, log):
        trace.log.flush()
        return log.read_text(encoding="utf-8").splitlines()

    def test_a_box_unload_is_logged_nested_and_runs_as_without_the_tracer(self):
        untraced = FlowPrinter("max4", box=BoxSetup(**LOADED))
        untraced.idle()
        untraced.trace.clear()
        untraced.command("UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0")

        printer, trace, log = self.traced()
        printer.trace.clear()
        printer.command("UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0")
        printer.reactor.advance(printer.reactor.monotonic() + 2.)
        checks.assert_no_errors(self, printer)
        self.assertEqual([c.line for c in untraced.trace], [c.line for c in printer.trace])
        self.assertEqual(untraced.toolhead.moves, printer.toolhead.moves)

        lines = self.lines(trace, log)
        body = [line.split(" ", 3)[3] for line in lines if len(line.split(" ", 3)) == 4]
        self.assertIn("> UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0", [text.strip() for text in body])
        nested = [text for text in body if text.startswith("  ") and text.strip().startswith("> ")]
        self.assertTrue(any("WIPE_NOZZLE_DROP" in text for text in nested), nested)
        self.assertTrue(any(text.strip().startswith("> G1 ") for text in nested), nested)
        # A call into QIDI's code, with its arguments.
        self.assertTrue(any(text.strip().startswith("> multi_color_controller.") for text in body), body)
        self.assertTrue(any(text.startswith("pos ") for text in body))
        self.assertTrue(any(text.startswith("status save_variables.last_load_slot") for text in body))

    def test_the_dump_names_each_command_and_which_objects_are_qidis(self):
        printer, trace, log = self.traced()
        lines = self.lines(trace, log)
        dumps = {line.split(" ")[4]: line.split(" ", 5)[5] for line in lines if " dump " in line}
        self.assertTrue({"objects", "commands", "mux_commands", "endpoints", "event_handlers", "timers",
                         "vendor_modules", "start_args"} <= set(dumps), sorted(dumps))
        objects = tracer.json.loads(dumps["objects"])
        self.assertTrue(objects["multi_color_controller"]["vendor"])
        self.assertIn("attrs", objects["multi_color_controller"])
        self.assertFalse(objects["toolhead"]["vendor"])
        commands = tracer.json.loads(dumps["commands"])
        self.assertIn("UNLOAD_FILAMENT_CONTROL", commands)

    def test_a_print_files_moves_are_counted_and_its_other_commands_logged(self):
        printer, trace, log = self.traced()
        printer.start_print("G1 X100 Y100 E0.5 F3000\nG1 X120 Y100 E0.5\nM117 layer 2\nG1 X140 Y100 E0.5\n")
        printer.reactor.advance(printer.reactor.monotonic() + 2.)
        body = "\n".join(self.lines(trace, log))
        self.assertNotIn("> G1 X120 Y100", body)
        self.assertIn("> M117 layer 2", body)
        self.assertGreaterEqual(trace.file_moves, 3)

    def test_requests_other_than_status_reads_are_logged(self):
        calls = []
        endpoints = {"gcode/script": lambda request: calls.append("script"),
                     "objects/query": lambda request: calls.append("query")}
        printer, trace, log = self.traced(endpoints=endpoints)
        endpoints["gcode/script"](types.SimpleNamespace(params={"script": "G28"}))
        endpoints["objects/query"](types.SimpleNamespace(params={}))
        body = "\n".join(self.lines(trace, log))
        self.assertEqual(calls, ["script", "query"])
        self.assertIn("> endpoint gcode/script {'script': 'G28'}", body)
        self.assertNotIn("objects/query {", body)

    def test_its_status_says_it_is_ready_so_klipper_lists_it(self):
        """Klipper's objects/list names only objects with a status, and the survey looks for the tracer there."""
        _, trace, _ = self.traced()
        status = trace.get_status(0.)
        self.assertTrue(status["ready"])
        self.assertFalse(status["log_full"])

    def test_the_log_stops_at_its_limit(self):
        printer, trace, log = self.traced(max_bytes=4096)
        printer.command("UNLOAD_FILAMENT_CONTROL SLOT=0 COLD=0")
        lines = self.lines(trace, log)
        self.assertIn("log full at 4096 bytes", lines[-1])
        self.assertLess(log.stat().st_size, 4096 + 1024)
        checks.assert_no_errors(self, printer)
