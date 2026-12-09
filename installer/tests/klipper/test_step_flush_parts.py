"""Valve Oil's Klipper can send a span's first steps before it generates the rest, and groups them as before.

When the step lead is short, motion_queuing generates the steps up to 0.7 s ahead and sends them before it generates
the rest of the catch-up (test_step_underrun.py). The first part is flushed with stepcompress_flush_partial(), which
leaves queued the compressed move that reaches the last step generated, since the next steps may extend it. These tests
build stepcompress.c with the host's C compiler and compress the same steps flushed in one go and in two parts:
- flushed in two parts with the partial flush, the messages are the ones one flush makes
- the first flush sends the moves before the split, so they don't wait for the rest
- a plain flush at the split groups the steps differently, which is what the partial flush avoids"""
from __future__ import annotations

import ctypes
import math
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from installer.tests.helpers import FIXTURES_ROOT, REPO_ROOT

CHELPER = REPO_ROOT / "klipper/klippy/chelper"
HARNESS = FIXTURES_ROOT / "step_flush/harness.c"
CC = shutil.which("cc") or shutil.which("gcc")
STEP_DIST = 39. / 200 / 32      # mm, the Max 4's and Plus 5's X/Y
MAX_OUT = 1 << 20


def build(directory: Path) -> ctypes.CDLL:
    out = directory / "harness.so"
    subprocess.run([CC, "-O2", "-shared", "-fPIC", "-w", "-I", str(CHELPER), "-o", str(out), str(HARNESS), "-lm"],
                   check=True, capture_output=True, text=True)
    lib = ctypes.CDLL(str(out))
    lib.harness_compress.restype = ctypes.c_int
    lib.harness_compress.argtypes = [
        ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_int), ctypes.c_int, ctypes.c_int, ctypes.c_double,
        ctypes.c_int, ctypes.POINTER(ctypes.c_uint8), ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    return lib


def move_steps(start: float, distance: float, v: float, accel: float) -> list[float]:
    """Step times of a move from rest to rest at constant acceleration, with a cruise at v."""
    accel_d = min(v * v / (2 * accel), distance / 2)
    v = math.sqrt(2 * accel * accel_d)
    accel_t = v / accel
    cruise_t = (distance - 2 * accel_d) / v
    times = []
    for k in range(int(distance / STEP_DIST)):
        s = (k + .5) * STEP_DIST
        if s < accel_d:
            t = math.sqrt(2 * s / accel)
        elif s < distance - accel_d:
            t = accel_t + (s - accel_d) / v
        else:
            t = accel_t + cruise_t + accel_t - math.sqrt(2 * (distance - s) / accel)
        times.append(start + t)
    return times


@unittest.skipUnless(CC, "needs a C compiler")
class StepFlushPartsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.lib = build(Path(cls.tmp.name))
        # Long cruises at 200 mm/s, out and back, as at a print's motion start
        cls.times = move_steps(.25, 80., 200., 5000.) + move_steps(.75, 60., 150., 5000.)
        cls.dirs = [1] * len(move_steps(.25, 80., 200., 5000.)) + [0] * len(move_steps(.75, 60., 150., 5000.))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def compress(self, split_time: float | None = None, partial: bool = True) -> tuple[bytes, int]:
        n = len(self.times)
        times = (ctypes.c_double * n)(*self.times)
        dirs = (ctypes.c_int * n)(*self.dirs)
        out = (ctypes.c_uint8 * MAX_OUT)()
        first = ctypes.c_int()
        split = n + 1 if split_time is None else sum(1 for t in self.times if t < split_time)
        # As motion_queuing: steps generated to split_time, flushed to 50 ms before it
        flush_time = 0. if split_time is None else split_time - .05
        length = self.lib.harness_compress(times, dirs, n, split, flush_time, int(partial), out, MAX_OUT,
                                           ctypes.byref(first))
        self.assertGreater(length, 0)
        self.assertLessEqual(length, MAX_OUT)
        return bytes(out[:length]), first.value

    def test_two_parts_send_what_one_flush_does(self) -> None:
        whole, _ = self.compress()
        for split_time in (.3, .45, .7, .95, 1.1):
            parts, first = self.compress(split_time)
            self.assertEqual(parts, whole, split_time)
            self.assertGreater(first, 0, split_time)
            self.assertLess(first, len(whole), split_time)

    def test_the_first_flush_sends_the_moves_before_the_split(self) -> None:
        # All but the move that reaches the last step generated, which a cruise can stretch past the flush time
        _, plain_first = self.compress(.7, partial=False)
        _, first = self.compress(.7)
        self.assertGreater(first, 0)
        self.assertLessEqual(first, plain_first)

    def test_a_plain_flush_at_the_split_groups_steps_differently(self) -> None:
        whole, _ = self.compress()
        plain, _ = self.compress(.45, partial=False)
        self.assertNotEqual(plain, whole)


if __name__ == "__main__":
    unittest.main()
