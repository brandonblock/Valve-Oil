"""vo_bed_mesh_grid: [bed_mesh] mesh_min, mesh_max, and probe_count from saved variables (issue #744).

A warped bed needs more probe points than QIDI's, and QIDI's package puts printer.cfg back to stock at every firmware
update, so the operator's mesh lives in saved_variables.cfg, which the package keeps. Klipper refuses to start on a mesh
it can't build, and a point off the plate fails the print start that probes it, so a saved value Klipper or the plate
can't take leaves the configured one.
"""
from __future__ import annotations

import collections
import configparser
import importlib
import itertools
import types
import unittest

from installer.tests.gcode_flow import hardware
from installer.tests.gcode_flow.printer import FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.klipper_fakes import load_extra

bed_mesh_grid = load_extra("bed_mesh_grid")

# QIDI's Plus 5 [bed_mesh], firmware 01.01.02.02.
STOCK = """
[save_variables]
filename = ~/printer_data/config/saved_variables.cfg

[bed_mesh]
speed:150
horizontal_move_z:5
mesh_min:15,15
mesh_max:305,305
probe_count:7,7
algorithm:bicubic
bicubic_tension:0.2
mesh_pps: 2, 2
"""


class Printer:
    def __init__(self, variables, objects=None):
        self.save_variables = types.SimpleNamespace(allVariables=dict(variables))
        self.objects = dict(objects or {})

    def load_object(self, config, name):
        return self.save_variables

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)


class Config:
    def __init__(self, printer, fileconfig):
        self.printer, self.fileconfig = printer, fileconfig

    def get_printer(self):
        return self.printer

    def has_section(self, section):
        return self.fileconfig.has_section(section)


def start(variables, text=STOCK, objects=None):
    fileconfig = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(";", "#"))
    # Klipper cuts each line at its first "#" before parsing (configfile.py).
    fileconfig.read_string("\n".join(line.split("#")[0] for line in text.splitlines()))
    grid = bed_mesh_grid.load_config(Config(Printer(variables, objects), fileconfig))
    return {option: fileconfig.get("bed_mesh", option) for option in ("mesh_min", "mesh_max", "probe_count")}, grid


QIDI = {"mesh_min": "15,15", "mesh_max": "305,305", "probe_count": "7,7"}


class SavedValueTests(unittest.TestCase):
    def test_unset_and_none_keep_the_config(self):
        for variables in ({}, {"vo_bed_mesh_min": None, "vo_bed_mesh_max": None, "vo_bed_mesh_probe_count": None}):
            with self.subTest(variables=variables):
                options, grid = start(variables)
                self.assertEqual(options, QIDI)
                self.assertEqual(grid.get_status(), {"mesh_min": [15., 15.], "mesh_max": [305., 305.],
                                                     "probe_count": [7, 7], "probe_count_limits": [4, 11],
                                                     "min_span": 20., "mesh": {"mesh_min": [15., 15.],
                                                     "mesh_max": [305., 305.], "probe_count": [7, 7]}})

    def test_saved_values_set_the_mesh(self):
        options, grid = start({"vo_bed_mesh_min": [30, 20.5], "vo_bed_mesh_max": [290, 305],
                               "vo_bed_mesh_probe_count": [11, 9]})
        self.assertEqual(options, {"mesh_min": "30,20.5", "mesh_max": "290,305", "probe_count": "11,9"})
        self.assertEqual(grid.get_status()["probe_count"], [7, 7], "the status is the config's own")
        self.assertEqual(grid.get_status()["mesh"], {"mesh_min": [30., 20.5], "mesh_max": [290., 305.],
                                                     "probe_count": [11, 9]}, "the adaptive mesh adapts these")

    def test_counts_klipper_or_the_plate_cant_take_keep_the_config(self):
        for count in ([3, 3], [12, 12], [9.5, 9], "lots", [9], [True, 9], [9, 9, 9]):
            with self.subTest(count=count):
                with self.assertLogs(level="WARNING"):
                    options, _ = start({"vo_bed_mesh_probe_count": count})
                self.assertEqual(options["probe_count"], "7,7")

    def test_an_area_off_qidis_or_too_small_keeps_both_corners(self):
        for low, high in (([10, 15], [305, 305]), ([15, 15], [306, 305]), ([200, 15], [219, 305])):
            with self.subTest(low=low, high=high):
                with self.assertLogs(level="WARNING"):
                    options, _ = start({"vo_bed_mesh_min": low, "vo_bed_mesh_max": high})
                self.assertEqual((options["mesh_min"], options["mesh_max"]), ("15,15", "305,305"))

    def test_an_unreadable_corner_leaves_only_itself(self):
        with self.assertLogs(level="WARNING"):
            options, _ = start({"vo_bed_mesh_min": [15, "x"], "vo_bed_mesh_max": [290, 290]})
        self.assertEqual((options["mesh_min"], options["mesh_max"]), ("15,15", "290,290"))

    def test_a_count_too_dense_for_the_area_gives_way(self):
        text = STOCK.replace("mesh_max:305,305", "mesh_max:30,305")
        with self.assertLogs(level="WARNING"):
            options, _ = start({"vo_bed_mesh_probe_count": [11, 11]}, text)
        self.assertEqual(options["probe_count"], "7,7")

    def test_lagrange_takes_3_to_6(self):
        text = STOCK.replace("algorithm:bicubic", "algorithm:lagrange#bicubic")
        options, grid = start({"vo_bed_mesh_probe_count": [3, 6]}, text)
        self.assertEqual((options["probe_count"], grid.get_status()["probe_count_limits"]), ("3,6", [3, 6]))
        with self.assertLogs(level="WARNING"):
            options, _ = start({"vo_bed_mesh_probe_count": [7, 7]}, text)
        self.assertEqual(options["probe_count"], "7,7")

    def test_a_mesh_this_cant_change_safely_is_left_alone(self):
        for extra in ("zero_reference_position: 150,150", "relative_reference_index: 24",
                      "faulty_region_1_min: 0,0\nfaulty_region_1_max: 20,20", "mesh_radius: 100"):
            with self.subTest(extra=extra):
                options, grid = start({"vo_bed_mesh_probe_count": [9, 9]}, STOCK + extra + "\n")
                self.assertEqual(options["probe_count"], "7,7")
                self.assertEqual(grid.get_status(), {})
        with self.assertLogs(level="WARNING"):
            options, grid = start({"vo_bed_mesh_probe_count": [9, 9]}, objects={"bed_mesh": object()})
        self.assertEqual((options["probe_count"], grid.get_status()), ("7,7", {}))


def klipper_grid(printer):
    """Klipper's own reading of the [bed_mesh] the printer started with, and its probe points: what refuses to start
    on a mesh it can't build (bed_mesh.py's BedMeshCalibrate and ProbeManager)."""
    bed_mesh = importlib.import_module("extras.bed_mesh")
    calibrate = bed_mesh.BedMeshCalibrate.__new__(bed_mesh.BedMeshCalibrate)
    calibrate.orig_config, calibrate.mesh_config = {"radius": None, "origin": None}, collections.OrderedDict()
    calibrate._init_mesh_config(printer.config.getsection("bed_mesh"))
    manager = bed_mesh.ProbeManager.__new__(bed_mesh.ProbeManager)
    manager.zero_ref_pos, manager.faulty_regions, manager.substitutes = None, [], collections.OrderedDict()
    manager.is_round, manager.orig_config = False, calibrate.orig_config
    manager.overshoot = manager.cfg_overshoot = 0.
    manager.probe_helper = types.SimpleNamespace(update_probe_points=lambda points, minimum: None)
    manager.generate_points(calibrate.mesh_config, calibrate.mesh_min, calibrate.mesh_max, None, None)
    return calibrate, manager.get_base_points()


class InstalledConfigTests(unittest.TestCase):
    """Valve Oil installed on QIDI's newest stock config, read with Klipper's config reader and loaded in Klipper's
    section order. QIDI's Klipper reads includes and orders sections the same way."""

    def test_the_mesh_is_set_before_bed_mesh_loads_and_qidis_mesh_command_probes_it(self):
        printer = FlowPrinter("plus5", box=BoxSetup(), variables={
            "vo_bed_mesh_min": [30, 30], "vo_bed_mesh_max": [290, 305], "vo_bed_mesh_probe_count": [9, 9]})
        order = list(printer.objects)
        self.assertLess(order.index("vo_bed_mesh_grid"), order.index("bed_mesh"))
        grids = []
        grid = hardware.BedMesh.grid
        hardware.BedMesh.grid = staticmethod(lambda *args: grids.append(args) or grid(*args))
        self.addCleanup(setattr, hardware.BedMesh, "grid", staticmethod(grid))
        printer.run("G28\nBED_MESH_CALIBRATE")
        self.assertEqual(grids, [((30., 30.), (290., 305.), (9, 9))])

    def test_unset_keeps_qidis_mesh(self):
        printer = FlowPrinter("max4", box=BoxSetup())
        mesh = printer.config.getsection("bed_mesh")
        self.assertEqual((mesh.get("mesh_min"), mesh.get("mesh_max"), mesh.get("probe_count")),
                         ("15,15", "375,375", "9,9"))

    def test_klipper_builds_every_mesh_the_settings_offer(self):
        """The corners of what Valve Oil UI and the VO screen offer, on each printer: the counts at their limits over
        the whole area and over the smallest area at each corner of QIDI's."""
        for printer_id in ("max4", "plus5", "smart5", "q2"):
            status = FlowPrinter(printer_id, box=BoxSetup()).objects["vo_bed_mesh_grid"].get_status()
            low, high = status["mesh_min"], status["mesh_max"]
            span = status["min_span"]
            areas = [(low, high)] + [
                ([x, y], [x + span, y + span])
                for x in (low[0], high[0] - span) for y in (low[1], high[1] - span)]
            counts = itertools.product(status["probe_count_limits"], repeat=2)
            for (mesh_min, mesh_max), count in itertools.product(areas, counts):
                variables = {"vo_bed_mesh_min": mesh_min, "vo_bed_mesh_max": mesh_max,
                             "vo_bed_mesh_probe_count": list(count)}
                with self.subTest(printer=printer_id, **variables):
                    calibrate, points = klipper_grid(FlowPrinter(printer_id, box=BoxSetup(), variables=variables))
                    self.assertEqual((calibrate.mesh_min, calibrate.mesh_max), (tuple(mesh_min), tuple(mesh_max)))
                    self.assertEqual(len(points), count[0] * count[1])
                    self.assertTrue(all(low[0] <= x <= high[0] and low[1] <= y <= high[1] for x, y in points))


if __name__ == "__main__":
    unittest.main()
