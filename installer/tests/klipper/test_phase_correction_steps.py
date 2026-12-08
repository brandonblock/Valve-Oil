"""vo_phase_correction on Valve Oil's Klipper's real step filter, as batch-mode step streams.

test_phase_correction.py runs the module against fakes of the C helper's calls. These tests run it in this tree's
Klipper in batch mode (`klippy.py -o`) on test_phase_shift_steps.py's Plus 5-like CoreXY config, with a fixed profile,
microstep counters faked half a microstep off the grid (fixtures/phase_shift/vo_test_phase_correction_fakes.py), and
the position sync a homing move ends with, which batch mode otherwise skips. They check what the module does to the
steps the printer would get:
- homing and probing moves are unshifted with the correction on, and the moves after them are shifted, so the module's
  flush before muting holds on this tree's homing paths
- the filter installed after the first homing move that read the angle leaves a valid step stream
- with the correction off, and after switching it on and off at idle, the stream is the one without phase correction
- the MCU's stats carry bytes_write, which the captures' tx_bytes are taken from
Batch mode needs Linux, a C compiler, cffi and greenlet, as on the printers."""
from __future__ import annotations

import json
import importlib.machinery
import math
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from installer.tests.helpers import FIXTURES_ROOT, REPO_ROOT
from installer.tests.klipper import test_phase_shift_steps as steps_test

FAKES = FIXTURES_ROOT / "phase_shift/vo_test_phase_correction_fakes.py"
EXTRAS = REPO_ROOT / "installer/klipper/extras"
PERIOD = 128 * steps_test.STEP_DIST
# A constant H4 correction of 4 um (as test_phase_shift_steps.py's), in rad, held from 5 to 300 mm/s.
MAG = .004 * 2 * math.pi / PERIOD
TABLE = [[5., MAG, .3], [300., MAG, .3]]
PROFILE = {"version": 2, "plugin": "phase_correction", "saved": "2026-12-08 01:24:11", "harmonics": [4],
           "steppers": {name: {"fingerprint": {}, "tables": {"pos": {"4": TABLE}, "neg": {"4": TABLE}}}
                        for name in ("stepper_x", "stepper_y")}}
HOMING = "G28 X Y\n" + steps_test.MOVES + "PROBE\n" + steps_test.MOVES


class Tree(steps_test.Tree):
    """test_phase_shift_steps.py's test copy of klipper/klippy, with vo_phase_correction, its shared recorder and the
    stand-ins. The config folder holds the profile and the saved on/off choice."""

    def __init__(self, root: Path):
        super().__init__(root)
        extras = root / "klippy/extras"
        shutil.copy(EXTRAS / "phase_correction.py", extras / "vo_phase_correction.py")
        shutil.copy(EXTRAS / "accel_capture.py", extras / "vo_accel_capture.py")
        shutil.copy(FAKES, extras / FAKES.name)
        (root / "vo_phase_correction").mkdir()
        (root / "vo_phase_correction/profile.json").write_text(json.dumps(PROFILE))

    def configure(self, *, module: bool, on: bool = False) -> None:
        (self.root / "variables.cfg").write_text("[Variables]\nvo_phase_correction = %d\n" % on)
        sections = "[save_variables]\nfilename: %s\n\n" % (self.root / "variables.cfg")
        if module:
            sections += ("[vo_phase_correction]\nanalyzer: /bin/false\nsession_folder: %s\n"
                         "calibration_center: 162, 162\ncalibration_area: 10, 10, 316, 310\n\n"
                         % (self.root / "sessions"))
        # After [vo_phase_correction], so its homing handlers run after the module's.
        sections += "[vo_test_phase_correction_fakes]\n"
        (self.root / "printer.cfg").write_text(steps_test.CONFIG.replace("[vo_test_phase_shift]\n", sections))


def muted(log: str) -> list:
    return [(float(a) * steps_test.CLOCK_FREQ, float(b) * steps_test.CLOCK_FREQ)
            for a, b in re.findall(r"vo_test_phase_correction_fakes muted ([\d.]+) ([\d.]+)", log)]


# QIDI's save_variables, which the profile's on/off choice uses, imports requests.
# Looked up on the path, since other tests may put a stand-in in sys.modules that klippy, run on its own, won't see.
HAS_REQUESTS = importlib.machinery.PathFinder.find_spec("requests") is not None


@unittest.skipUnless(steps_test.CAN_RUN and HAS_REQUESTS, steps_test.WHY_NOT + " (and requests)")
class PhaseCorrectionStepsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.tree = Tree(Path(cls.tmp.name))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def run_gcode(self, setup: str, body: str, **config) -> tuple[dict, str, str]:
        self.tree.configure(**config)
        return self.tree.run(steps_test.gcode(setup, body))

    def test_homing_and_probing_are_unshifted_and_later_moves_shifted(self) -> None:
        # Batch mode takes the print time after homing from the host clock, so runs are compared by step intervals.
        # The filter goes on at the end of G28 X's homing move, from the angle the move's position sync read, so G28 Y
        # and PROBE run with it on and muted. Klipper's stream checks pass too (steps_test.Tree.run fails on "Invalid
        # sequence" and stepcompress errors).
        on, _, on_log = self.run_gcode("", HOMING, module=True, on=True)
        off, _, off_log = self.run_gcode("", HOMING, module=True, on=False)
        on_muted, off_muted = muted(on_log), muted(off_log)
        self.assertEqual(len(on_muted), 3)      # two homing moves and the probing move
        for pin in ("PC14", "PB4"):
            # Each homing move on its own: the time between them comes from the host clock.
            homing = 0
            for (a, b), (c, d) in zip(on_muted, off_muted):
                homing_steps = [s for s in on[pin] if a <= s[0] <= b]
                off_homing = [s for s in off[pin] if c <= s[0] <= d]
                homing += len(homing_steps)
                # Compared whole, not with assertEqual, whose diff of lists this long takes minutes.
                self.assertTrue(steps_test.intervals(homing_steps) == steps_test.intervals(off_homing), pin)
            self.assertGreater(homing, 100000)
            after = [s for s in on[pin] if s[0] > on_muted[-1][1]]
            off_after = [s for s in off[pin] if s[0] > off_muted[-1][1]]
            self.assertGreater(len(after), 10000)
            self.assertEqual(sum(1 if d else -1 for _, d in after), sum(1 if d else -1 for _, d in off_after))
            self.assertTrue(steps_test.intervals(after) != steps_test.intervals(off_after), pin)
        self.assertIn("vo_test_phase_correction_fakes read stepper_x", on_log)

    def test_off_and_switched_off_are_the_stream_without_phase_correction(self) -> None:
        plain, plain_commands, _ = self.run_gcode("", HOMING, module=False)
        off, off_commands, _ = self.run_gcode("", HOMING, module=True, on=False)
        self.assertTrue(off == plain)
        self.assertTrue(steps_test.by_oid(off_commands) == steps_test.by_oid(plain_commands))
        # Switching on installs the filter (one flush), switching off removes it and the 2 us tolerance (another).
        flushed, flushed_commands, _ = self.run_gcode("TEST_FLUSH\nTEST_FLUSH", steps_test.MOVES, module=False)
        switched, switched_commands, log = self.run_gcode(
            "VO_PHASE_CORRECTION_ENABLE\nTEST_FILTERS\nVO_PHASE_CORRECTION_DISABLE\nTEST_FILTERS", steps_test.MOVES,
            module=True, on=False)
        self.assertEqual(re.findall(r"vo_test_phase_correction_fakes filters (.*)", log), ["2e-06 True", "2.5e-05 False"])
        self.assertGreater(len(flushed["PC14"]), 10000)
        self.assertTrue(switched == flushed)
        self.assertTrue(steps_test.by_oid(switched_commands) == steps_test.by_oid(flushed_commands))

    def test_mcu_stats_carry_bytes_write(self) -> None:
        _, _, log = self.run_gcode("TEST_TX_BYTES", steps_test.MOVES + "M400\nTEST_TX_BYTES", module=True, on=False)
        counts = [int(n) for n in re.findall(r"vo_test_phase_correction_fakes tx_bytes (\d+)", log)]
        # Batch mode writes the queued step commands when it exits, so the count doesn't grow here as it does on a
        # printer; that the stats carry it is what the captures need.
        self.assertEqual(len(counts), 2, re.findall(r"vo_test_phase_correction_fakes tx_bytes \S+", log))
        self.assertGreater(counts[0], 0)


if __name__ == "__main__":
    unittest.main()
