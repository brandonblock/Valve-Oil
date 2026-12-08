"""A phase correction calibration and verification end to end, in batch mode, with every part real but the printer.

Valve Oil's Klipper (this tree, with its step filter) runs vo_phase_correction, which runs the printers' vo-services
build (installer/system/vo_services/vo-services, aarch64 Linux) as its analysis. The accelerometer samples a simulated
toolhead (fixtures/phase_shift/vo_test_phase_correction_fakes.py): each motor's rotor runs off its steps by a known
error at H1, H2 and H4 of its electrical angle, and the steps carry whatever the motor's installed filter shifts them
by, through the C helper's own phase_shift_eval. So the correction only cancels the error if the module reads the
angle, places the strokes, writes the captures and applies the tables the way the analysis expects. The tests check:
- a calibration runs to its end with every move inside the calibration area, writes the profile and a report, and
  switches the correction on
- a verification after it finds the motor-harmonic vibration clearly lower with the correction on
- an analysis that fails partway leaves acceleration, minimum cruise ratio, square corner velocity and input shaping
  as they were, and no profile
The speeds are cut to two to keep the run short. Batch mode needs Linux, a C compiler, cffi and greenlet, and the
analysis an aarch64 host, as in the arm64 k14-smoke container."""
from __future__ import annotations

import json
import platform
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from installer.tests.helpers import REPO_ROOT
from installer.tests.klipper import test_phase_correction_steps as steps
from installer.tests.klipper import test_phase_shift_steps as batch

ANALYZER = REPO_ROOT / "installer/system/vo_services/vo-services"
CAN_RUN = batch.CAN_RUN and platform.machine() in ("aarch64", "arm64")
AREA = (10., 10., 316., 310.)
# Fails the third invocation, the analysis of the second run, as a crash would.
FAILING = """#!/usr/bin/env python3
import os, sys
count = os.path.join(os.path.dirname(os.path.abspath(__file__)), "count")
n = int(open(count).read()) + 1 if os.path.exists(count) else 1
open(count, "w").write(str(n))
if n == 3:
    sys.stderr.write("simulated crash\\n")
    sys.exit(1)
os.execv(%r, [%r] + sys.argv[1:])
""" % (str(ANALYZER), str(ANALYZER))


class Tree(steps.Tree):
    def configure(self, *, analyzer: Path) -> None:
        (self.root / "vo_phase_correction/profile.json").unlink(missing_ok=True)
        (self.root / "variables.cfg").write_text("[Variables]\nvo_phase_correction = 0\n")
        sections = ("[save_variables]\nfilename: %s\n\n[vo_phase_correction]\nanalyzer: %s\nsession_folder: %s\n"
                    "calibration_center: 162, 162\ncalibration_area: 10, 10, 316, 310\n\n"
                    "[vo_test_phase_correction_fakes]\nplant: True\n"
                    % (self.root / "variables.cfg", analyzer, self.root / "sessions"))
        (self.root / "printer.cfg").write_text(batch.CONFIG.replace("[vo_test_phase_shift]\n", sections))

    def session(self, text: str) -> tuple[int, str]:
        """Run G-code; returns klippy's exit code and its log."""
        self.runs += 1
        name = f"session{self.runs}"
        (self.root / f"{name}.gcode").write_text(text)
        log = self.root / f"{name}.log"
        result = subprocess.run([sys.executable, "klippy/klippy.py", "printer.cfg", "-i", f"{name}.gcode", "-o",
                                 str(self.root / f"{name}.serial"), "-d", "mcu.dict", "-l", str(log)],
                                cwd=self.root, capture_output=True, text=True, timeout=1800)
        return result.returncode, log.read_text() if log.exists() else result.stderr


def states(log: str) -> dict:
    return {state["when"]: state for state in map(json.loads, re.findall(
        r"vo_test_phase_correction_fakes state (.*)", log))}


@unittest.skipUnless(CAN_RUN, "needs batch mode (" + batch.WHY_NOT + ") on an aarch64 host for vo-services")
class PhaseCorrectionSessionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.tree = Tree(Path(cls.tmp.name))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def assert_restored(self, state: dict) -> None:
        self.assertEqual((state["max_accel"], state["minimum_cruise_ratio"], state["square_corner_velocity"]),
                         (20000., .5, 8.))
        self.assertTrue(state["shaping"])

    def test_calibration_then_verification(self) -> None:
        self.tree.configure(analyzer=ANALYZER)
        code, log = self.tree.session(
            "SET_KINEMATIC_POSITION X=150 Y=150 Z=10\nTEST_STATE WHEN=start\n"
            "VO_PHASE_CORRECTION_CALIBRATE SPEEDS=20,40\nTEST_FILTERS\nTEST_STATE WHEN=calibrated\n"
            "VO_PHASE_CORRECTION_VERIFY SPEEDS=20,40 REPEATS=2\nTEST_STATE WHEN=verified\n")
        self.assertEqual(code, 0, log[-5000:])
        self.assertNotIn("Traceback", log)
        found = states(log)
        self.assertEqual(found["start"]["minimum_cruise_ratio"], .5)
        for when in ("calibrated", "verified"):
            self.assert_restored(found[when])
        moves = found["verified"]["moves"]
        self.assertGreater(len(moves), 20)
        for x0, y0, x1, y1 in moves:
            for x, y in ((x0, y0), (x1, y1)):
                self.assertTrue(AREA[0] <= x <= AREA[2] and AREA[1] <= y <= AREA[3], (x0, y0, x1, y1))

        results = self.tree.root / "vo_phase_correction"
        profile = json.loads((results / "profile.json").read_text())
        self.assertEqual(sorted(profile["steppers"]), ["stepper_x", "stepper_y"])
        self.assertEqual(len(list(results.glob("calibration-*.json"))), 1)
        self.assertIn("vo_phase_correction = 1", (self.tree.root / "variables.cfg").read_text())
        self.assertEqual(re.findall(r"vo_test_phase_correction_fakes filters (.*)", log), ["2e-06 True"])
        self.assertEqual(list((self.tree.root / "sessions").iterdir()), [])

        reports = list(results.glob("verify-*.json"))
        self.assertEqual(len(reports), 1)
        report = json.loads(reports[0].read_text())
        # About -73 % on X and -50 % on Y with two speeds; verification's order is random, so the bound has room.
        for name in ("stepper_x", "stepper_y"):
            change = report["motors"][name]["harmonic"]["total"]["change"]
            self.assertLess(change, -.3, (name, change))

    def test_analysis_failing_partway_restores_the_printer(self) -> None:
        failing = self.tree.root / "failing-analyzer"
        failing.write_text(FAILING)
        failing.chmod(0o755)
        (self.tree.root / "count").unlink(missing_ok=True)
        self.tree.configure(analyzer=failing)
        code, log = self.tree.session("SET_KINEMATIC_POSITION X=150 Y=150 Z=10\n"
                                      "VO_PHASE_CORRECTION_CALIBRATE SPEEDS=20,40\n")
        # Batch mode exits with an error at the G-code error.
        self.assertNotEqual(code, 0)
        self.assertIn("The analysis failed. simulated crash", log)
        self.assertNotIn("Traceback", log)
        state = states(log)["error"]
        self.assert_restored(state)
        self.assertGreater(len(state["moves"]), 2)
        self.assertFalse((self.tree.root / "vo_phase_correction/profile.json").exists())
        self.assertEqual(list((self.tree.root / "sessions").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
