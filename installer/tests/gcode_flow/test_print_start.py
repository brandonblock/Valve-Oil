"""A print's start from the slicer packs' start G-code on an idle, cold printer, through Valve Oil's print start
macros, on every printer: homing, heating, leveling, meshing, priming, and the Box's part in it."""
from __future__ import annotations

import itertools
import shutil
import unittest

from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter, installed_printer_data, temp_path
from installer.tests.gcode_flow.qidi import BoxSetup

FIRST_LAYER_MIN_Y = 140.
# A bed mesh saved by a name Valve Oil UI has to quote.
SAVED_MESH = 'cold "PEI" plate'
# The name as VO_PRINT_CHOICE takes it.
MESH_PARAM = 'MESH_PROFILE="cold \\"PEI\\" plate"'


class StageTrace(list):
    """The printer's command trace, with what vo_start_stages showed as each command ran: the current stage and the
    whole list, as Valve Oil UI would read them."""

    def __init__(self, printer):
        super().__init__()
        self.printer = printer
        self.current = []
        self.lists = []

    def append(self, command):
        super().append(command)
        status = self.printer.status("vo_start_stages")
        self.current.append(status["stages"][status["current"]] if status["current"] >= 0 else None)
        self.lists.append(list(status["stages"]))

    def clear(self):
        super().clear()
        self.current.clear()
        self.lists.clear()


class PrintStartTests(checks.FlowTestCase):
    def started(self, printer_id, slicer_name, box, tool=0):
        printer = FlowPrinter(printer_id, box=box)
        printer.set_filament_detected(True)
        job = slicer.print_from_start(slicer_name, printer_id, filaments=[slicer.Filament()] * 8, tool=tool)
        printer.print_file(job.text)
        return printer, job

    def assert_primes_only_on_the_prime_line(self, printer, job):
        """Before the first part's first move, filament leaves the nozzle only on the prime line, drawn on the first
        layer in front of the print, or at the chute."""
        last = printer.moves_from_line(job.change_lines)
        for move, out in checks.pushed_out(printer.toolhead.moves[:last]):
            if out <= .01 or checks.at_chute(printer, move.end[:2]):
                continue
            x, y, z = move.end[:3]
            self.assertTrue(z <= .3 and y <= FIRST_LAYER_MIN_Y - 5,
                            f"{out:.1f} mm left the nozzle at X{x:g} Y{y:g} Z{z:g} ({' > '.join(move.stack)})")

    def assert_z_homes_after_leveling(self, printer):
        """Z_TILT_ADJUST moves the Z motors against each other, so Z=0 is no longer where Z homed, and Klipper's docs
        home Z again before the mesh. Valve Oil's re-home never ran from March to November 2026: Klipper ran
        _VO_G29_HOME_Z_OR_FULL as _VO_G29, and QIDI's Klipper ignores unknown commands without a word."""
        names = [command.name for command in printer.trace]
        self.assertEqual("Z_TILT_ADJUST" in names, printer.lookup_object("z_tilt", None) is not None)
        if "Z_TILT_ADJUST" not in names:
            return
        tilt = max(i for i, name in enumerate(names) if name == "Z_TILT_ADJUST")
        mesh = next(i for i in range(tilt, len(names)) if names[i] in ("BED_MESH_CALIBRATE", "BED_MESH_PROFILE"))
        self.assertTrue(any(command.name == "G28" and "Z" in command.line.upper().split()[1:]
                            for command in printer.trace[tilt:mesh]))

    def test_a_print_starts_primes_in_front_and_prints(self):
        """Print start with no Box, and with the Box off, homes, heats the bed and nozzle, levels and meshes, draws
        the prime line, and hands over to the print with the nozzle at the first layer's temperature."""
        boxes = (("no Box", BoxSetup()),
                 ("Box off", BoxSetup(boxes=1, enable_box=0, tools={0: "slot0"}, loaded_slot="slot0")))
        for printer_id in (*FIRMWARE, "q2"):
            for slicer_name in slicer.PACKS:
                for name, box in boxes:
                    with self.subTest(printer=printer_id, slicer=slicer_name, box=name):
                        printer, job = self.started(printer_id, slicer_name, box)
                        checks.assert_no_errors(self, printer)
                        self.assertEqual(printer.status("print_stats")["state"], "complete")
                        self.assertEqual(printer.status("toolhead")["homed_axes"], "xyz")
                        self.assertEqual(printer.status("extruder")["target"], slicer.Filament().temperature)
                        self.assertEqual(printer.status("heater_bed")["target"], 60.)
                        self.assert_primes_only_on_the_prime_line(printer, job)
                        self.assert_z_homes_after_leveling(printer)
                        checks.assert_rear_moves_around_the_chute(self, printer)

    def test_the_prime_line_ends_in_front_of_the_part_the_print_starts_on(self):
        """The slicer gives the start G-code only the first layer's bounds, so the prime line ended at their left edge
        and the nozzle crossed the bed to a first part on the right (issue #719). The line now ends in front of where
        the print first extrudes, still 10 mm in front of the whole first layer. With no room on that point's right it
        runs toward it from the left, and on the Smart 5 it stays left of the cutter at X160."""
        for printer_id in (*FIRMWARE, "q2"):
            for slicer_name in slicer.PACKS:
                printer = FlowPrinter(printer_id, box=BoxSetup())
                bed = [printer.config.getsection(f"stepper_{axis}").getfloat("position_max") for axis in "xy"]
                limit = 160. if printer_id == "smart5" else bed[0]
                for where, x in (("past the middle", round(bed[0] * .6)), ("at the right edge", bed[0] - 15)):
                    with self.subTest(printer=printer_id, slicer=slicer_name, first_part=where):
                        printer = FlowPrinter(printer_id, box=BoxSetup())
                        printer.set_filament_detected(True)
                        job = slicer.print_from_start(slicer_name, printer_id, filaments=[slicer.Filament()], tool=0,
                                                      first=(x, 120.), area=((20., 100.), (bed[0] - 5, 140.)),
                                                      bed_area=((0., 0.), tuple(bed)))
                        printer.print_file(job.text)
                        checks.assert_no_errors(self, printer)
                        self.assertEqual(printer.status("print_stats")["state"], "complete")
                        end = min(x, limit)
                        start = end + 45 if end + 45 <= limit else end - 45
                        last = printer.moves_from_line(job.change_lines)
                        line = [move.end[:3] for move, out in checks.pushed_out(printer.toolhead.moves[:last])
                                if out > .01 and not checks.at_chute(printer, move.end[:2])]
                        # The load at the line's start, the line, and its taper.
                        self.assertEqual(len(line), 3, line)
                        self.assertEqual([(round(px, 3), round(py, 3)) for px, py, _ in line],
                                         [(start, 90.), (start + (end - start) * 40 / 45, 90.), (end, 90.)])
                        self.assertTrue(all(pz <= .3 for _, _, pz in line), line)

    # The command that does each stage's work, and the stage Valve Oil UI must show while it runs.
    STAGE_WORK = (("OPTIMIZED_PRINT_START_HOME", None), ("BOX_PRINT_START", "load"),
                  ("VO_EXTRUSION_AND_FLUSH", "load"), ("_VO_REAR_BED_SCRAPE", "clean_nozzle"),
                  ("Z_TILT_ADJUST", "level"), ("_VO_HOME_Z_FROM_SAFE_POINT", "home_z"),
                  ("BED_MESH_CALIBRATE", "mesh"), ("BED_MESH_PROFILE", "mesh"), ("_VO_PRIME_RETRACT", "prime"))

    def assert_stages_follow_the_start(self, printer, trace, expected):
        """Each stage is current while its work runs, the list names the stages that ran in the order they ran, as
        soon as the filament prep knows its branch, and nothing is left once the print begins."""
        names = [command.name for command in trace]
        lines = [command.line for command in trace]
        for name, stage in self.STAGE_WORK:
            for i in (i for i, n in enumerate(names) if n == name):
                self.assertEqual(trace.current[i], stage, f"{lines[i]} ran during {trace.current[i]}")
        homing = next(i for i, line in enumerate(lines) if line == "G28")
        self.assertEqual(trace.current[homing], "homing")
        prime = names.index("_VO_PRIME_RETRACT")
        # The wait for the first layer's temperature and the line after it are one stage: Klipper can't tell them
        # apart without new start G-code.
        heat = max(i for i in range(prime) if names[i] == "M109")
        self.assertEqual(trace.current[heat], "prime")
        for i in (i for i, n in enumerate(names) if n in ("VO_WAIT_BED", "TEMPERATURE_WAIT")
                  and "heater_bed" in lines[i] or n == "VO_WAIT_BED"):
            self.assertIn("heat_bed", trace.lists[i][:trace.lists[i].index(trace.current[i]) + 1], lines[i])
        ran = []
        for stage in trace.current:
            if stage and stage not in ran:
                ran.append(stage)
        self.assertEqual(ran, expected)
        prep = names.index("OPTIMIZED_START_PRINT_FILAMENT_PREP")
        self.assertTrue(all(stages == expected for stages in trace.lists[prep + 1:prime]))
        # The prime line's retract ends the start.
        self.assertEqual(set(trace.current[prime + 1:]), {None})
        self.assertEqual(printer.status("vo_start_stages")["stages"], [])
        self.assertEqual([line for line in printer.responses.lines if "not valid for main status" in line], [])

    def test_the_start_reports_each_stage_as_it_runs(self):
        """Valve Oil UI lists the start's stages and marks the current one, whichever UI started the print, so the
        stages come from what the printer runs: Box loads, kept filament, heating before homing, a chamber, and the
        Z home after leveling on a printer that levels, from the start G-code already shipped. QIDI's own sub status
        takes 8 values in a start and refused the homing, heating, and mesh values Valve Oil's and QIDI's macros set,
        with a console line each time on every start."""
        one_slot = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)
        kept = {"vo_keep_loaded_between_prints": 1, "retained_tool_ready": 1, "retained_slot": "slot0",
                "slot_sync": "slot0", "filament_slot0": "QFA94", "retained_filament_id": "QFA94",
                "vendor_slot0": 1, "retained_vendor_id": 1}
        cases = (
            ("external spool", BoxSetup(), {}, 0, ["homing", "clean_nozzle", "heat_bed"]),
            ("Box load", BoxSetup(**one_slot), {}, 0, ["homing", "load", "clean_nozzle", "heat_bed"]),
            ("kept loaded", BoxSetup(**one_slot), kept, 0, ["homing", "heat_bed", "clean_nozzle"]),
            ("staggered heating with a chamber", BoxSetup(), {"vo_staggered_start_heating": 1}, 40,
             ["heat_bed", "heat_chamber", "homing", "clean_nozzle"]),
        )
        for printer_id in FIRMWARE:
            for slicer_name in slicer.PACKS:
                for name, box, variables, chamber, head in cases:
                    with self.subTest(printer=printer_id, slicer=slicer_name, case=name):
                        printer = FlowPrinter(printer_id, box=box, variables=variables)
                        chambered = printer.lookup_object("heater_generic chamber", None) is not None
                        if chamber and not chambered:
                            continue
                        printer.set_filament_detected(True)
                        printer.trace = trace = StageTrace(printer)
                        job = slicer.print_from_start(slicer_name, printer_id, filaments=[slicer.Filament()] * 2,
                                                      tool=0, chamber=chamber)
                        printer.print_file(job.text)
                        checks.assert_no_errors(self, printer)
                        self.assertEqual(printer.status("print_stats")["state"], "complete")
                        leveling = ["level", "home_z"] if printer.lookup_object("z_tilt", None) else []
                        self.assert_stages_follow_the_start(printer, trace,
                                                            head + leveling + ["mesh", "prime"])

    def test_the_auxiliary_fan_runs_while_the_start_waits_for_the_chamber(self):
        """Air moved across the hot bed warms the chamber sooner (issue #710), so the auxiliary fan runs at the saved
        speed, 50% unless saved, while the start waits for the chamber, and goes back to its speed afterwards. 0 leaves
        the fan alone."""
        cases = (
            ("unsaved", {}, 0., .5),
            ("saved speed", {"vo_chamber_heat_aux_fan": 100}, 0., 1.),
            ("off", {"vo_chamber_heat_aux_fan": 0}, 0., 0.),
        )
        helper = {"_VO_CHAMBER_AUX_FAN", "M106", "SET_FAN_SPEED", "SET_GCODE_VARIABLE"}
        for printer_id in FIRMWARE:
            for slicer_name in slicer.PACKS:
                for staggered in (0, 1):
                    for name, variables, before, during in cases:
                        with self.subTest(printer=printer_id, slicer=slicer_name, staggered=staggered, case=name):
                            printer = FlowPrinter(printer_id, box=BoxSetup(),
                                                  variables={**variables, "vo_staggered_start_heating": staggered})
                            if printer.lookup_object("heater_generic chamber", None) is None:
                                continue
                            fan = printer.lookup_object("fan_generic auxiliary_cooling_fan")
                            fan.speed = before
                            speeds = []

                            class FanTrace(list):
                                def append(self, command):
                                    super().append(command)
                                    speeds.append(fan.speed)
                            printer.trace = trace = FanTrace()
                            printer.set_filament_detected(True)
                            job = slicer.print_from_start(slicer_name, printer_id, filaments=[slicer.Filament()],
                                                          tool=0, chamber=50)
                            printer.print_file(job.text)
                            checks.assert_no_errors(self, printer)
                            waits = [i for i, command in enumerate(trace) if command.name == "TEMPERATURE_WAIT"
                                     and "heater_generic chamber" in command.line]
                            # Staggered heating waits before homing and again in the filament prep.
                            self.assertEqual(len(waits), 1 + staggered, [command.line for command in trace])
                            self.assertAlmostEqual(speeds[waits[0]], during, places=2)
                            for wait in waits:
                                after = next(i for i in range(wait + 1, len(trace)) if trace[i].name not in helper)
                                self.assertAlmostEqual(speeds[after], before, places=2)

    def test_the_chamber_heats_from_the_start_to_the_print(self):
        """The Q2's chamber heater turns off with the bed below Z 230, and each Z home read as such a bed, so the
        chamber only heated once the bed was hot and was off again from leveling through the mesh (issue #898). It now
        heats from its first target on, also after a print tall enough to leave the bed that low, where a start that
        heats before homing waited for a chamber that wasn't heating."""
        one_slot = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)
        kept = {"vo_keep_loaded_between_prints": 1, "retained_tool_ready": 1, "retained_slot": "slot0",
                "slot_sync": "slot0", "filament_slot0": "QFA94", "retained_filament_id": "QFA94",
                "vendor_slot0": 1, "retained_vendor_id": 1}
        boxes = (("external spool", BoxSetup(), {}), ("Box load", BoxSetup(**one_slot), {}),
                 ("kept loaded", BoxSetup(**one_slot), kept))
        for printer_id in (*FIRMWARE, "q2"):
            if FlowPrinter(printer_id, box=BoxSetup()).lookup_object("heater_generic chamber", None) is None:
                continue
            for slicer_name, staggered, (name, box, variables), (bed, z, motors) in itertools.product(
                    slicer.PACKS, (0, 1), boxes, (("near the nozzle", 20., "on"), ("low", 250., "on"),
                                                  ("low", 250., "off"))):
                with self.subTest(printer=printer_id, slicer=slicer_name, staggered=staggered, box=name, bed=bed,
                                  motors=motors):
                    printer = FlowPrinter(printer_id, box=box,
                                          variables={**variables, "vo_staggered_start_heating": staggered})
                    printer.idle(at=(150., 150., min(z, printer.status("toolhead")["axis_maximum"].z)),
                                 homed=motors == "on")
                    chamber = printer.lookup_object("heater_generic chamber")
                    targets = []

                    class ChamberTrace(list):
                        def append(self, command):
                            super().append(command)
                            targets.append(chamber.target_temp)
                    printer.trace = trace = ChamberTrace()
                    printer.set_filament_detected(True)
                    job = slicer.print_from_start(slicer_name, printer_id, filaments=[slicer.Filament()] * 2, tool=0,
                                                  chamber=50)
                    printer.print_file(job.text)
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    names = [command.name for command in trace]
                    # The filament prep follows the first home, and from there to the print the target holds.
                    prep = names.index("OPTIMIZED_START_PRINT_FILAMENT_PREP")
                    prime = names.index("_VO_PRIME_RETRACT")
                    off = [trace[i].line for i in range(prep, prime) if targets[i] != 50.]
                    self.assertEqual(off, [])
                    homes = [i for i, command in enumerate(trace) if command.line == "G28"]
                    waits = [i for i, command in enumerate(trace) if command.name == "TEMPERATURE_WAIT"
                             and "heater_generic chamber" in command.line]
                    self.assertTrue(all(targets[i] == 50. for i in waits), targets)
                    # Only the Q2's chamber depends on the bed's height, so only it homes before it heats.
                    early = staggered and bed == "low" and printer_id == "q2"
                    self.assertEqual(len(homes), 2 if early else 1)

    def test_the_chamber_wait_leaves_the_auxiliary_fan_alone_when_it_has_nothing_to_do(self):
        """A fan already faster than the saved speed, as a preset that heats the chamber leaves it, stays as it is,
        and a chamber already warm has no wait to run the fan for."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                chamber = printer.lookup_object("heater_generic chamber", None)
                if chamber is None:
                    continue
                fan = printer.lookup_object("fan_generic auxiliary_cooling_fan")
                printer.gcode.run_script_from_command("M106 P2 S255\nVO_WAIT_CHAMBER S=50")
                self.assertEqual([speed for _, speed in fan.changes], [1.])
                printer.gcode.run_script_from_command("M106 P2 S0")
                chamber.set_smoothed_temp(50.)
                printer.gcode.run_script_from_command("VO_WAIT_CHAMBER S=50")
                self.assertEqual([speed for _, speed in fan.changes], [1., 0.])

    def test_a_resumed_start_keeps_its_stages_until_the_prime_line_ends(self):
        """QIDI's PAUSE sets its main status to pausing and its RESUME to printing while the start carries on, so the
        start G-code's own change to printing at the end changes nothing. The stages stay through the pause and end
        at the prime line."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                printer.set_filament_detected(True)
                homing = printer.lookup_object("homing")
                paused = []

                def pause_and_resume(touch):
                    status = printer.status("vo_start_stages")
                    if not paused and status["stages"][status["current"]] == "mesh":
                        paused.append(touch)
                        printer.gcode.run_script_from_command("SET_PRINT_MAIN_STATUS MAIN_STATUS=pausing\n"
                                                              "SET_PRINT_MAIN_STATUS MAIN_STATUS=printing")
                homing.on_probing_move = pause_and_resume
                printer.trace = trace = StageTrace(printer)
                job = slicer.print_from_start("orca", printer_id, filaments=[slicer.Filament()], tool=0)
                printer.print_file(job.text)
                checks.assert_no_errors(self, printer)
                self.assertTrue(paused)
                names = [command.name for command in trace]
                self.assertEqual(trace.current[names.index("_VO_PRIME_RETRACT")], "prime")
                self.assertEqual(printer.status("vo_start_stages")["stages"], [])

    def test_a_start_that_fails_leaves_no_stages(self):
        """A start stopped by an error, here a probe that fails during the bed mesh, ends the print; Valve Oil UI
        shows no stage of it afterwards."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                printer.set_filament_detected(True)
                homing = printer.lookup_object("homing")
                failed_during = []

                def fail(touch):
                    status = printer.status("vo_start_stages")
                    if status["stages"][status["current"]] == "mesh":
                        failed_during.append("mesh")
                        raise printer.command_error("Probe triggered prior to movement")
                homing.on_probing_move = fail
                job = slicer.print_from_start("orca", printer_id, filaments=[slicer.Filament()], tool=0)
                printer.print_file(job.text)
                self.assertEqual(failed_during, ["mesh"])
                # virtual_sdcard's on_error_gcode cancels the failed print.
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                self.assertIn("!! Probe triggered prior to movement", printer.responses.errors)
                self.assertEqual(printer.status("vo_start_stages")["stages"], [])

    def test_the_mesh_covers_the_printed_parts_on_every_printer_and_the_whole_bed_between_prints(self):
        """An operator saw the Q2's mesh run the bed's whole depth for a small print. QIDI's Q2 macro always probed
        the whole area along Y; every printer now probes the parts the file defines plus a margin, and saves the mesh
        as kamp, which QIDI's power-loss resume loads, with its points no farther apart than the whole bed's. From
        the console after the print, with its parts still defined, the mesh covers the whole configured area again."""
        parts = ("EXCLUDE_OBJECT_DEFINE NAME=a CENTER=60,60 POLYGON=[[50,50],[70,50],[70,70],[50,70]]\n"
                 "EXCLUDE_OBJECT_DEFINE NAME=b CENTER=179,70 POLYGON=[[174,65],[184,65],[184,75],[174,75]]\n")

        def widest_gap(values):
            values = sorted(set(round(v, 1) for v in values))
            return max(b - a for a, b in zip(values, values[1:]))
        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                printer.set_filament_detected(True)
                touches = []

                def touched(_):
                    status = printer.status("vo_start_stages")
                    if status["current"] < 0 or status["stages"][status["current"]] == "mesh":
                        touches.append(tuple(printer.toolhead.get_position()[:2]))
                printer.lookup_object("homing").on_probing_move = touched
                job = slicer.print_from_start("orca", printer_id, filaments=[slicer.Filament()], tool=0)
                printer.print_file(parts + job.text)
                checks.assert_no_errors(self, printer)
                self.assertGreaterEqual(len(touches), 9)
                mesh = printer.status("configfile")["settings"]["bed_mesh"]
                xs, ys = zip(*touches)
                self.assertEqual((min(xs), min(ys), max(ys)), (45., 45., 80.))
                self.assertAlmostEqual(max(xs), min(189., mesh["mesh_max"][0]), delta=.1)
                self.assertIn("kamp", printer.status("bed_mesh")["profiles"])
                gaps = widest_gap(xs), widest_gap(ys)

                touches.clear()
                printer.operator("BED_MESH_CALIBRATE")
                checks.assert_no_errors(self, printer)
                xs, ys = zip(*touches)
                self.assertEqual((min(xs), min(ys)), tuple(mesh["mesh_min"]))
                self.assertAlmostEqual(max(xs), mesh["mesh_max"][0], delta=.1)
                self.assertAlmostEqual(max(ys), mesh["mesh_max"][1], delta=.1)
                self.assertLessEqual(gaps[0], widest_gap(xs) + .1)
                self.assertLessEqual(gaps[1], widest_gap(ys) + .1)

    def test_an_operators_own_bed_mesh_calibrate_runs_and_is_named_in_a_warning(self):
        """An operator's own BED_MESH_CALIBRATE in printer.cfg, which Klipper reads after Valve Oil's, runs in its
        place; the installer leaves the operator's files alone. Valve Oil UI and the VO screen then say which file
        holds it, since that printer won't mesh over the printed parts. A plain install has no such warning."""
        def mesh_warnings(printer):
            return [w for w in printer.status("vo_printer_warnings")["warnings"]
                    if w["id"] == "bed_mesh_macro_replaced"]

        for printer_id in (*FIRMWARE, "q2"):
            with self.subTest(printer=printer_id):
                self.assertEqual(mesh_warnings(FlowPrinter(printer_id, box=BoxSetup())), [])
                data = temp_path(f"own-mesh-{printer_id}-") / "printer_data"
                shutil.copytree(installed_printer_data(printer_id), data, symlinks=True)
                printer_cfg = data / "config/printer.cfg"
                text = printer_cfg.read_text(encoding="utf-8")
                own = ("[gcode_macro BED_MESH_CALIBRATE]\nrename_existing: _BED_MESH_CALIBRATE\n"
                       "gcode:\n  _BED_MESH_CALIBRATE PROFILE=mine\n\n")
                autosave = text.find("#*#")
                text = text + "\n" + own if autosave < 0 else text[:autosave] + own + text[autosave:]
                printer_cfg.write_text(text, encoding="utf-8")
                printer = FlowPrinter(printer_id, box=BoxSetup(), printer_data=data)
                printer.idle(at=(100., 100., 20.))
                printer.operator("BED_MESH_CALIBRATE")
                self.assertIn("_BED_MESH_CALIBRATE PROFILE=mine", [c.line for c in printer.trace])
                warnings = mesh_warnings(printer)
                self.assertEqual(len(warnings), 1)
                self.assertIn("It's in printer.cfg,", warnings[0]["message"])

    def test_a_print_on_a_tool_with_no_box_slot_prints_from_the_external_spool(self):
        """QIDI's BOX_PRINT_START looks up the start tool's slot with no default, so a print starting on T4 with one
        Box shut Klipper down with "Unknown config object 'box_stepper slot4'" (three OrcaSlicer prints, operator
        klippy.log, 2026-11-17). Valve Oil turns Use QIDI Box off for that print, as the touchscreen does for the
        external spool, and says so."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)
                printer, job = self.started(printer_id, "orca", box, tool=4)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["enable_box"], 0)
                self.assertTrue(any("T4 has no QIDI Box slot" in line for line in printer.responses.lines))

    def test_use_qidi_box_on_with_no_box_attached_prints_from_the_external_spool(self):
        """A Max 4 on 01.01.07.02 with no Box attached and Use QIDI Box on paused right after print start's bed mesh
        with QDE_004_029: the start G-code's T0 ran QIDI's RS-485 tool change, which QIDI picks from saved enable_box
        alone (operator klippy.log, 2026-12-01). What turned enable_box on there is unknown. With no Box attached,
        print start turns it off, the print uses the external spool, and it stays off after the print, so the
        touchscreen doesn't show the Box on between prints. A marker left from an earlier print that turned the Box
        off for a tool with no slot is cleared, so the end doesn't turn it back on either."""
        end = "OPTIMIZED_END_PRINT_FILAMENT_PREP T=0\nOPTIMIZED_END_NOZZLE_COOLDOWN_START EXHAUST_SPEED=0\n"
        box_off = "_VO_SAVE_VARIABLE_BASE VARIABLE=enable_box VALUE=0"
        for printer_id in FIRMWARE:
            for slicer_name, marker in itertools.product(slicer.PACKS, (0, 1)):
                with self.subTest(printer=printer_id, slicer=slicer_name, marker=marker):
                    printer = FlowPrinter(printer_id, box=BoxSetup(enable_box=1),
                                          variables={"vo_box_off_for_external_tool": marker})
                    printer.set_filament_detected(True)
                    job = slicer.print_from_start(slicer_name, printer_id, filaments=[slicer.Filament()], tool=0)
                    printer.print_file(job.text + "\n" + end)
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    lines = [c.line for c in printer.trace]
                    self.assertLess(lines.index(box_off), lines.index("T_MANAGER T=0"))
                    self.assertNotIn("BOX_PRINT_START", [c.name for c in printer.trace])
                    self.assertTrue(any("No QIDI Box is attached" in line for line in printer.responses.lines))
                    self.assert_primes_only_on_the_prime_line(printer, job)
                    self.assertEqual(printer.variables()["enable_box"], 0)
                    self.assertEqual(printer.variables()["vo_box_off_for_external_tool"], 0)

    def test_a_start_on_a_box_slot_turns_use_qidi_box_back_on(self):
        """Print start turned Use QIDI Box off for a tool with no Box slot, and a cancel skipped the end that turns
        it back on. The next print start on a Box slot turns it back on and loads the tool's slot."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                box = BoxSetup(boxes=1, enable_box=0, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)
                printer = FlowPrinter(printer_id, box=box, variables={"vo_box_off_for_external_tool": 1})
                printer.set_filament_detected(True)
                job = slicer.print_from_start("orca", printer_id, filaments=[slicer.Filament()], tool=0)
                printer.print_file(job.text)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertTrue(any(c.name == "BOX_PRINT_START" for c in printer.trace))
                self.assertEqual(printer.variables()["enable_box"], 1)
                self.assertEqual(printer.variables()["vo_box_off_for_external_tool"], 0)

    def test_a_start_after_a_runout_turned_use_qidi_box_on_turns_it_back_off(self):
        """Continuing an external spool runout from a Box slot turned Use QIDI Box on for that print, and a cancel
        skipped the end that turns it back off. The next print starts with it off, as the operator had it, and
        prints from the external spool."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot16", hub=None)
                printer = FlowPrinter(printer_id, box=box, variables={"vo_box_on_for_runout": 1})
                printer.set_filament_detected(True)
                job = slicer.print_from_start("orca", printer_id, filaments=[slicer.Filament()], tool=0)
                printer.print_file(job.text)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertNotIn("BOX_PRINT_START", [c.name for c in printer.trace])
                self.assertEqual(printer.variables()["enable_box"], 0)
                self.assertEqual(printer.variables()["vo_box_on_for_runout"], 0)

    def test_a_box_print_start_loads_the_tools_slot_at_the_chute(self):
        """QIDI's BOX_PRINT_START gets the start tool's slot to the toolhead: nothing to do but re-arm it when it's
        already there, a load when nothing is loaded, and a cut and unload first when another slot is. Everything it
        and Valve Oil's print start push out has to go into the chute or onto the prime line."""
        one_slot = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)
        # Keep filament loaded between prints, with the last print's tool, slot, and filament still at the toolhead:
        # the start reuses it without QIDI's BOX_PRINT_START.
        kept = {"vo_keep_loaded_between_prints": 1, "retained_tool_ready": 1, "retained_slot": "slot0",
                "slot_sync": "slot0", "filament_slot0": "QFA94", "retained_filament_id": "QFA94",
                "vendor_slot0": 1, "retained_vendor_id": 1}
        cases = (
            ("its slot loaded", BoxSetup(**one_slot), True, 0, {}),
            ("nothing loaded", BoxSetup(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot16", hub=None),
             False, 0, {}),
            ("another slot loaded", BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"},
                                             loaded_slot="slot1", current_tool=1), True, 1, {}),
            ("kept loaded from the last print", BoxSetup(**one_slot), True, 0, kept),
        )
        for printer_id in FIRMWARE:
            for name, box, toolhead, cuts, variables in cases:
                with self.subTest(printer=printer_id, case=name):
                    printer = FlowPrinter(printer_id, box=box, variables=variables)
                    printer.set_filament_detected(toolhead)
                    job = slicer.print_from_start("orca", printer_id, filaments=[slicer.Filament()] * 2, tool=0)
                    printer.print_file(job.text)
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertEqual(printer.variables()["last_load_slot"], "slot0")
                    self.assertEqual(any(c.name == "BOX_PRINT_START" for c in printer.trace), not variables)
                    self.assertEqual(checks.cuts(printer), cuts)
                    self.assert_primes_only_on_the_prime_line(printer, job)
                    self.assert_z_homes_after_leveling(printer)
                    checks.assert_rear_moves_around_the_chute(self, printer)

    # QIDI's Box commands that move a slot motor or start its flow.
    BOX_COMMANDS = {"BOX_PRINT_START", "T_MANAGER", "TRY_RESUME_PRINT", "EXTRUDER_LOAD", "EXTRUDER_UNLOAD",
                    "LOAD_FILAMENT_CONTROL", "UNLOAD_FILAMENT_CONTROL"}
    END = "OPTIMIZED_END_PRINT_FILAMENT_PREP T=0\nOPTIMIZED_END_NOZZLE_COOLDOWN_START EXHAUST_SPEED=0\n"

    def external_at_toolhead(self, printer_id, slicer_name, toolchanges, *, hub=None, enable_box=1, end=False):
        """Issue #553: Use QIDI Box on and T0 on 1A, with the external spool's filament at the toolhead and the Box's
        tube off the hub, so the hub sensor reads clear (`hub=None`). Print start loaded 1A into the open hub."""
        box = BoxSetup(boxes=1, enable_box=enable_box, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot0",
                       current_tool=0, hub=hub)
        printer = FlowPrinter(printer_id, box=box)
        printer.set_filament_detected(True)
        job = slicer.print_from_start(slicer_name, printer_id, filaments=[slicer.Filament()] * 2, tool=0,
                                      toolchanges=toolchanges)
        printer.print_file(job.text + ("\n" + self.END if end else ""))
        return printer, job

    def assert_no_box_commands(self, printer, allowed=()):
        forbidden = self.BOX_COMMANDS - set(allowed)
        self.assertFalse(forbidden & {c.name for c in printer.trace},
                         [c.line for c in printer.trace if c.name in forbidden])

    def test_external_spool_filament_at_the_toolhead_prints_a_one_filament_print_from_it(self):
        """With the hub clear, the toolhead's filament is the external spool's. A print with no filament changes
        prints from it with the Box off for that print, without a Box load, and the normal end turns the Box back
        on."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer, job = self.external_at_toolhead(printer_id, "orca", 0, end=True)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertNotIn("BOX_PRINT_START", [c.name for c in printer.trace])
                self.assertTrue(any("the QIDI Box hub is empty, so T0 prints from the external spool" in line
                                    for line in printer.responses.lines))
                self.assert_primes_only_on_the_prime_line(printer, job)
                self.assertEqual(printer.variables()["enable_box"], 1)
                self.assertEqual(printer.variables()["vo_box_off_for_external_tool"], 0)
                self.assertEqual(printer.status("gcode_macro _VO_START_SPOOL_CHOICE")["pending"], 0)

    def test_external_spool_filament_at_the_toolhead_asks_before_a_print_with_filament_changes(self):
        """A print that changes filament, or whose start G-code doesn't say (QIDI Studio's pack), pauses before any
        Box motion and asks. Resume prints every filament from the external spool: print start's prep runs again
        without the Box and the start carries on to the prime line."""
        cases = (("orca", 2), ("qidistudio", 0))
        for printer_id in FIRMWARE:
            for slicer_name, toolchanges in cases:
                with self.subTest(printer=printer_id, slicer=slicer_name):
                    printer, job = self.external_at_toolhead(printer_id, slicer_name, toolchanges)
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "paused")
                    self.assertEqual(printer.status("gcode_macro _VO_START_SPOOL_CHOICE")["pending"], 1)
                    self.assert_no_box_commands(printer)
                    self.assertEqual(printer.variables()["enable_box"], 1)
                    self.assertTrue(any("Resume to print every filament from the external spool" in line
                                        for line in printer.responses.lines))

                    printer.command("RESUME")
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    # The start G-code's T0 still reaches QIDI's tool change, which does nothing with the Box off.
                    self.assert_no_box_commands(printer, allowed=("T_MANAGER",))
                    self.assertEqual(printer.status("gcode_macro _VO_START_SPOOL_CHOICE")["pending"], 0)
                    self.assertEqual(printer.variables()["enable_box"], 0)
                    self.assertEqual(printer.variables()["vo_box_off_for_external_tool"], 1)
                    self.assertTrue(any("Printing every filament from the external spool" in line
                                        for line in printer.responses.lines))
                    self.assert_primes_only_on_the_prime_line(printer, job)
                    checks.assert_rear_moves_around_the_chute(self, printer)

    def test_cancel_while_print_start_asks_moves_no_box_slot(self):
        """Cancel while print start asks ends the print without a Box step and clears the question, and the next
        print asks again from scratch."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer, _ = self.external_at_toolhead(printer_id, "orca", 2)
                printer.command("CANCEL_PRINT")
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                self.assertEqual(printer.status("gcode_macro _VO_START_SPOOL_CHOICE")["pending"], 0)
                self.assert_no_box_commands(printer)
                self.assertEqual(printer.variables()["enable_box"], 1)

    LOAD_PRINTERS = (*FIRMWARE, "q2")
    RETRY = "gcode_macro _VO_START_LOAD_RETRY"

    def failed_load(self, printer_id, failure="QDE_004_006", slicer_name="orca"):
        """A print on 1A whose load at print start fails."""
        box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"}, loaded_slot="slot16", current_tool=0,
                       load_failure=failure)
        printer = FlowPrinter(printer_id, box=box)
        printer.set_filament_detected(False)
        job = slicer.print_from_start(slicer_name, printer_id, filaments=[slicer.Filament()] * 2, tool=0,
                                      toolchanges=0)
        printer.print_file(job.text)
        return printer, job

    def assert_stopped_at_the_load(self, printer, loads):
        self.assertEqual(printer.status("print_stats")["state"], "paused")
        self.assertEqual(printer.status(self.RETRY)["pending"], 1)
        self.assertEqual(printer.status("extruder")["target"], 0.)
        names = [c.name for c in printer.trace]
        self.assertEqual(names.count("BOX_PRINT_START"), loads)
        self.assertFalse({"VO_EXTRUSION_AND_FLUSH", "VO_WAIT_BED", "Z_TILT_ADJUST", "_VO_PREPARE_PRINT_MESH"} &
                         set(names))
        printer.reactor.advance(printer.reactor.monotonic() + 2.)
        pause = printer.status("vo_load_alert")["pause"]
        self.assertEqual((pause["reason"], pause["step"]), ("box_step", "BOX_LOAD"))

    def test_a_failed_box_load_stops_print_start_and_resume_loads_again(self):
        """QIDI's failed load only sends PAUSE, which a macro outruns. A load cell that never responds (QDE_004_024)
        fails with filament at the sensor."""
        for printer_id in self.LOAD_PRINTERS:
            for failure, slicer_name in (("QDE_004_006", "orca"), ("QDE_004_024", "qidistudio")):
                with self.subTest(printer=printer_id, failure=failure):
                    printer, job = self.failed_load(printer_id, failure, slicer_name)
                    self.assert_stopped_at_the_load(printer, 1)

                    if failure == "QDE_004_006":
                        printer.command("RESUME")
                        self.assert_stopped_at_the_load(printer, 2)
                        printer.vendor.load_failure = None
                    # With filament at the sensor QIDI's print start takes the slot as loaded and tries no load again.
                    printer.command("RESUME")
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertEqual(printer.status(self.RETRY)["pending"], 0)
                    self.assertTrue(printer.status("filament_switch_sensor filament_switch_sensor")
                                    ["filament_detected"])
                    self.assert_primes_only_on_the_prime_line(printer, job)
                    self.assert_z_homes_after_leveling(printer)
                    checks.assert_rear_moves_around_the_chute(self, printer)

    def test_cancel_after_a_failed_box_load_clears_the_retry(self):
        for printer_id in self.LOAD_PRINTERS:
            with self.subTest(printer=printer_id):
                printer, _ = self.failed_load(printer_id)
                printer.command("CANCEL_PRINT")
                self.assertEqual(printer.status("print_stats")["state"], "cancelled")
                self.assertEqual(printer.status(self.RETRY)["pending"], 0)

    def test_resume_after_a_failed_box_load_wants_filament_with_the_box_turned_off(self):
        """Without the Box, print start would carry on from an external spool that isn't there."""
        for printer_id in self.LOAD_PRINTERS:
            with self.subTest(printer=printer_id):
                printer, job = self.failed_load(printer_id)
                printer.command("SAVE_VARIABLE VARIABLE=enable_box VALUE=0")
                printer.command("RESUME")
                self.assert_stopped_at_the_load(printer, 1)
                printer.vendor.hub_slot = None
                printer.set_filament_detected(True)
                printer.command("RESUME")
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual([c.name for c in printer.trace].count("BOX_PRINT_START"), 1)
                self.assert_primes_only_on_the_prime_line(printer, job)

    def test_resume_after_a_failed_box_load_wants_filament_for_a_tool_mapped_off_the_box(self):
        """Mapped to the external spool, the tool no longer loads through the Box, and print start would carry on with
        an empty toolhead."""
        for printer_id in self.LOAD_PRINTERS:
            with self.subTest(printer=printer_id):
                printer, job = self.failed_load(printer_id)
                printer.command("SAVE_VARIABLE VARIABLE=value_t0 VALUE='\"slot16\"'")
                printer.command("RESUME")
                self.assert_stopped_at_the_load(printer, 1)
                self.assertNotIn("VO_WIPE_AND_SCRAPE_NOZZLE", [c.name for c in printer.trace])
                self.assertEqual(printer.variables()["enable_box"], 1)
                printer.vendor.hub_slot = None
                printer.set_filament_detected(True)
                printer.command("RESUME")
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.status(self.RETRY)["pending"], 0)
                self.assert_primes_only_on_the_prime_line(printer, job)

    def test_qidis_resume_commands_run_the_retry(self):
        """Carried on from the print file, the print would skip print start's purge, leveling, and mesh, and a later
        pause's resume would run them over the part."""
        for printer_id in self.LOAD_PRINTERS:
            for command in ("RESUME_PRINT", "TRY_RESUME_PRINT"):
                with self.subTest(printer=printer_id, command=command):
                    printer, job = self.failed_load(printer_id, "QDE_004_024", "qidistudio")
                    # TRY_RESUME_PRINT loads before it sends RESUME_PRINT.
                    printer.vendor.load_failure = None
                    printer.command(command)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertEqual(printer.status(self.RETRY)["pending"], 0)
                    names = [c.name for c in printer.trace]
                    self.assertEqual(names.count("BOX_PRINT_START"), 2)
                    self.assertIn("_VO_PREPARE_PRINT_MESH", names)
                    self.assert_primes_only_on_the_prime_line(printer, job)

    def test_a_box_pause_with_filament_at_the_toolhead_names_no_one_cause(self):
        """QDE_004_024, a failed unload, and unrecognised filament at the hub all pause print start's load with
        filament at the toolhead; QIDI's error says which."""
        for printer_id in self.LOAD_PRINTERS:
            with self.subTest(printer=printer_id):
                printer, _ = self.failed_load(printer_id, "QDE_004_024")
                self.assertTrue(any("The QIDI Box stopped print start for T0. Fix what its error says" in line
                                    for line in printer.responses.lines))
                self.assertFalse(any("entered the extruder" in line for line in printer.responses.lines))

    def test_an_error_in_the_retry_keeps_it_for_the_next_resume(self):
        """A resume that dropped the retry would print without print start's leveling and mesh."""
        for printer_id in self.LOAD_PRINTERS:
            with self.subTest(printer=printer_id):
                printer, job = self.failed_load(printer_id)
                printer.vendor.load_failure = None
                wait_bed = printer.gcode.gcode_handlers["VO_WAIT_BED"]

                def fail(gcmd):
                    raise gcmd.error("bed wait failed")
                printer.gcode.gcode_handlers["VO_WAIT_BED"] = fail
                with self.assertRaisesRegex(Exception, "bed wait failed"):
                    printer.command("RESUME")
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                self.assertEqual(printer.status(self.RETRY)["pending"], 1)
                # The retry heated the nozzle to purge, and no print error's cancel turns it off.
                self.assertEqual(printer.status("extruder")["target"], 0.)
                printer.gcode.gcode_handlers["VO_WAIT_BED"] = wait_bed
                printer.command("RESUME")
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.status(self.RETRY)["pending"], 0)
                self.assertIn("_VO_PREPARE_PRINT_MESH", [c.name for c in printer.trace])
                self.assert_primes_only_on_the_prime_line(printer, job)

    def test_another_file_waits_for_the_cancel_that_drops_the_retry(self):
        """Another file doesn't start over the paused print, so the retry stays for its resume. Kept past the cancel, a
        pause in the next print would resume into this one's homing and leveling, over the part."""
        next_print = "G28\nG1 X150 Y150 Z2 F600\nPAUSE\nG1 X155 Y150 F3000\n"
        for printer_id in self.LOAD_PRINTERS:
            with self.subTest(printer=printer_id):
                printer, _ = self.failed_load(printer_id)
                with self.assertRaisesRegex(printer.command_error, "SDCARD_PRINT_FILE can't run"):
                    printer.print_file(next_print)
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                self.assertEqual(printer.status(self.RETRY)["pending"], 1)
                printer.command("CANCEL_PRINT")
                self.assertEqual(printer.status(self.RETRY)["pending"], 0)
                printer.vendor.load_failure = None
                printer.print_file(next_print)
                printer.command("RESUME")
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                names = [c.name for c in printer.trace]
                self.assertNotIn("_VO_START_LOAD_RETRY", names)
                self.assertNotIn("BOX_PRINT_START", names)

    def test_a_box_load_that_leaves_the_toolhead_empty_pauses(self):
        """Nothing paused the print, so print start does."""
        for printer_id in self.LOAD_PRINTERS:
            with self.subTest(printer=printer_id):
                printer, _ = self.failed_load(printer_id, "silent")
                self.assert_stopped_at_the_load(printer, 1)

    def test_other_toolhead_and_hub_readings_keep_the_box_start(self):
        """Filament at the hub (the Box's own, or left there by a failed load), an empty toolhead, or Use QIDI Box
        off leave print start as it was."""
        for printer_id in FIRMWARE:
            for name, hub, toolhead, enable_box, box_start in (("filament at the hub", "slot0", True, 1, True),
                                                                ("empty toolhead", None, False, 1, True),
                                                                ("Use QIDI Box off", None, True, 0, False)):
                with self.subTest(printer=printer_id, case=name):
                    box = BoxSetup(boxes=1, enable_box=enable_box, tools={0: "slot0"},
                                   loaded_slot="slot0" if toolhead else "slot16", current_tool=0, hub=hub)
                    printer = FlowPrinter(printer_id, box=box)
                    printer.set_filament_detected(toolhead)
                    job = slicer.print_from_start("orca", printer_id, filaments=[slicer.Filament()] * 2, tool=0,
                                                  toolchanges=2)
                    printer.print_file(job.text)
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertEqual(any(c.name == "BOX_PRINT_START" for c in printer.trace), box_start)
                    self.assertEqual(printer.status("gcode_macro _VO_START_SPOOL_CHOICE")["pending"], 0)

    def test_a_tool_set_to_the_external_spool_prints_from_it_for_one_print(self):
        """Valve Oil UI's print dialog and the VO screen save every tool as slot16 for an external spool print. Print
        start turns the Box off for that print, says the tool is set to the external spool, and the end turns the
        Box back on."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot16"}, loaded_slot="slot0", current_tool=0)
                printer = FlowPrinter(printer_id, box=box)
                printer.set_filament_detected(True)
                job = slicer.print_from_start("orca", printer_id, filaments=[slicer.Filament()], tool=0)
                printer.print_file(job.text + "\n" + self.END)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertNotIn("BOX_PRINT_START", [c.name for c in printer.trace])
                self.assertTrue(any("T0 is set to the external spool" in line for line in printer.responses.lines))
                self.assertEqual(printer.variables()["enable_box"], 1)

    def chosen_start(self, printer_id, slicer_name, choice, *, polar_setting=1):
        """A print started as Valve Oil UI's print dialog starts it: the choice for the file, then the file. The
        touchscreen's polar cooler setting is polar_setting."""
        printer = FlowPrinter(printer_id, box=BoxSetup(), saved_meshes=(SAVED_MESH,))
        printer.set_filament_detected(True)
        printer.command(f"SAVE_VARIABLE VARIABLE=enable_polar_cooler VALUE={polar_setting}")
        job = slicer.print_from_start(slicer_name, printer_id, filaments=[slicer.Filament()], tool=0)
        if choice:
            printer.command("VO_PRINT_CHOICE " + choice)
        printer.print_file(job.text)
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        return printer, job

    @staticmethod
    def polar_cooler_turned_on(printer):
        return any(c.name == "SET_PIN" and "PIN=polar_cooler" in c.line and "VALUE=1" in c.line
                   for c in printer.trace)

    def assert_uses_the_settings(self, printer):
        """The print start calibrates an adaptive mesh (vo_start_bed_mesh_profile unset) and, on a printer with a
        polar cooler, the start G-code turns it on as the touchscreen's setting says."""
        names = [c.name for c in printer.trace]
        self.assertIn("BED_MESH_CALIBRATE", names)
        self.assertNotIn("BED_MESH_PROFILE", names)
        if printer.lookup_object("output_pin polar_cooler", None) is not None:
            self.assertEqual(self.polar_cooler_turned_on(printer), bool(printer.variables()["enable_polar_cooler"]))

    def test_a_mesh_and_polar_cooler_chosen_for_one_print_apply_to_that_print_only(self):
        """Valve Oil UI's print dialog chooses the bed mesh and the polar cooler for the print it starts. That print
        loads the chosen mesh, by a name that needs quoting, and keeps the polar cooler off although the touchscreen's
        setting turns it on; the printer's settings don't change, and the file's next print, as from a slicer, uses
        them."""
        for printer_id in FIRMWARE:
            for slicer_name in slicer.PACKS:
                with self.subTest(printer=printer_id, slicer=slicer_name):
                    probe = FlowPrinter(printer_id, box=BoxSetup())
                    polar = probe.lookup_object("output_pin polar_cooler", None) is not None
                    choice = "FILE=job.gcode " + MESH_PARAM + (" POLAR_COOLER=0" if polar else "")
                    printer, job = self.chosen_start(printer_id, slicer_name, choice)
                    names = [c.name for c in printer.trace]
                    self.assertNotIn("BED_MESH_CALIBRATE", names)
                    self.assertEqual(printer.status("bed_mesh")["profile_name"], SAVED_MESH)
                    self.assertFalse(self.polar_cooler_turned_on(printer))
                    self.assertNotIn("vo_start_bed_mesh_profile", printer.variables())
                    self.assertEqual(printer.variables().get("enable_polar_cooler"), 1)
                    self.assert_primes_only_on_the_prime_line(printer, job)

                    printer.print_file(job.text)
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assert_uses_the_settings(printer)

    def test_the_start_g_code_runs_the_polar_cooler_as_the_setting_says(self):
        """With no choice, both slicers' start G-code turn the polar cooler on only when the touchscreen's setting is
        on; turned on in the print dialog, it runs for that print with the setting off."""
        for printer_id in FIRMWARE:
            if printer_id == "smart5":
                continue
            for slicer_name in slicer.PACKS:
                for setting in (0, 1):
                    with self.subTest(printer=printer_id, slicer=slicer_name, setting=setting):
                        printer, _ = self.chosen_start(printer_id, slicer_name, "", polar_setting=setting)
                        self.assertEqual(self.polar_cooler_turned_on(printer), bool(setting))
                with self.subTest(printer=printer_id, slicer=slicer_name, chosen_on=True):
                    printer, _ = self.chosen_start(printer_id, slicer_name, "FILE=job.gcode POLAR_COOLER=1",
                                                   polar_setting=0)
                    self.assertTrue(self.polar_cooler_turned_on(printer))

    def test_a_polar_cooler_chosen_off_stays_off_in_a_file_that_turns_it_on(self):
        """A file sliced with the earlier OrcaSlicer start G-code, which sent M106 P4 S255, keeps the polar cooler off
        when the print dialog chose it off."""
        for printer_id in ("max4", "plus5"):
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                printer.set_filament_detected(True)
                printer.command("SAVE_VARIABLE VARIABLE=enable_polar_cooler VALUE=0")
                job = slicer.print_from_start("orca", printer_id, filaments=[slicer.Filament()], tool=0)
                self.assertIn("VO_M1004\n", job.text)
                printer.command("VO_PRINT_CHOICE FILE=job.gcode POLAR_COOLER=0")
                printer.print_file(job.text.replace("VO_M1004\n", "M106 P4 S255\n"))
                checks.assert_no_errors(self, printer)
                self.assertFalse(self.polar_cooler_turned_on(printer))
                self.assertTrue(any("Polar cooler left off, as chosen for this print" in line
                                    for line in printer.responses.lines))

    def test_a_choice_for_another_file_is_not_used(self):
        """A print of another file that starts after the dialog's choice, as from a slicer between the choice and
        Valve Oil UI's start, uses the printer's settings."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer, _ = self.chosen_start(printer_id, "orca", "FILE=other.gcode " + MESH_PARAM)
                self.assert_uses_the_settings(printer)
                self.assertEqual(printer.status("vo_print_choice")["pending_file"], "")


if __name__ == "__main__":
    unittest.main()
