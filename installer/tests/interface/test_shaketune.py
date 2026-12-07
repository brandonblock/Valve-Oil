"""`vo-services shaketune analyze` turns a Shake&Tune capture that Valve Oil's Klipper module recorded into a result
file for Valve Oil UI and the module (openspec/specs/shaketune, "Measurement and analysis don't burden Klipper" and
"Shake&Tune results"). These run it as the module does, on a capture file, and read the result and exit status."""
from __future__ import annotations

import json
import math
import struct

from installer.tests.interface.harness import Printer, Service, for_each_implementation
from installer.tests.klipper import test_shaketune as module_tests

FOLDER = "/home/qidi/printer_data/config/vo_shaketune/static_freq"
CAPTURE = f"{FOLDER}/20261206-213000.vost"
RESULT = f"{FOLDER}/20261206-213000.json"
FS = 1600.0


def capture(*, end: bool = True, seconds: float = 3.0) -> bytes:
    """A static frequency capture: 37 Hz on X for `seconds`, in records of 160 samples as the module writes them."""
    header = {"format": "vo-shaketune-capture", "version": 1, "tool": "static_freq", "created": "2026-12-06T21:30:00",
              "params": {"freq": 37.0, "duration": seconds, "accel_per_hz": 60.0, "accel_chip": "lis2dw",
                         "max_freq": 200.0}}
    out = bytearray(json.dumps(header).encode() + b"\n")
    n = int(FS * seconds)
    for start in range(0, n, 160):
        count = min(160, n - start)
        out += json.dumps({"m": "static", "n": count}).encode() + b"\n"
        for i in range(start, start + count):
            t = i / FS
            out += struct.pack("<4d", 50.0 + t, 2200.0 * math.sin(2 * math.pi * 37.0 * t), 0.0, 9810.0)
    if end:
        out += b'{"end": true}\n'
    return bytes(out)


class ShakeTune:
    implementation = None

    def setUp(self) -> None:
        self.printer = Printer()
        self.addCleanup(self.printer.remove)
        self.printer.path(FOLDER).mkdir(parents=True)

    def analyze(self, *args: str):
        return Service(self.implementation, self.printer, *args).run(timeout=60)

    def test_a_capture_becomes_a_result(self) -> None:
        self.printer.path(CAPTURE).write_bytes(capture())
        result = self.analyze("analyze", CAPTURE, RESULT)
        self.assertEqual(result.returncode, 0, result.stdout)
        document = json.loads(self.printer.read(RESULT))
        self.assertEqual((document["format"], document["version"]), ("vo-shaketune-result", 1))
        self.assertEqual((document["tool"], document["name"]), ("static_freq", "20261206-213000"))
        self.assertEqual(document["params"]["freq"], 37.0)
        data = document["data"]
        freqs, power = data["t"], data["pdata"]
        self.assertLessEqual(max(freqs), 200.0)
        self.assertEqual(len(power), len(freqs))
        self.assertEqual(len(power[0]), len(data["bins"]))
        # The excitation's frequency holds the most power
        totals = [sum(row) for row in power]
        self.assertAlmostEqual(freqs[totals.index(max(totals))], 37.0, delta=2.0)
        # Floats at 5 significant digits
        self.assertTrue(all(len(f"{v:.6e}".split("e")[0].rstrip("0").replace(".", "").lstrip("-")) <= 5
                            for v in data["bins"]))
        self.assertEqual(sorted(p.name for p in self.printer.path(FOLDER).iterdir()),
                         ["20261206-213000.json", "20261206-213000.vost"])

    def test_an_incomplete_capture_is_refused(self) -> None:
        self.printer.path(CAPTURE).write_bytes(capture(end=False))
        result = self.analyze("analyze", CAPTURE, RESULT)
        self.assertEqual(result.returncode, 1)
        self.assertIn("incomplete", result.stdout.strip().splitlines()[-1])
        self.assertFalse(self.printer.path(RESULT).exists())
        self.assertEqual([p.name for p in self.printer.path(FOLDER).iterdir()], ["20261206-213000.vost"])

    def test_a_missing_capture_and_other_arguments(self) -> None:
        result = self.analyze("analyze", CAPTURE, RESULT)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Can't read the capture", result.stdout)
        result = self.analyze("analyze", CAPTURE)
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stdout)


    def test_every_tool_capture_the_klipper_module_writes(self) -> None:
        """The capture each tool of Valve Oil's Klipper module writes, on its fake printer, is one this reads."""
        runs = (("input_shaper", "AXES_SHAPER_CALIBRATION", {"AXIS": "x", "FREQ_START": 5, "FREQ_END": 40}),
                ("belts", "COMPARE_BELTS_RESPONSES", {"FREQ_START": 5, "FREQ_END": 40}),
                ("vibrations", "CREATE_VIBRATIONS_PROFILE", {"MIN_SPEED": 20, "MAX_SPEED": 30, "SPEED_INCREMENT": 5}),
                ("axes_map", "AXES_MAP_CALIBRATION", {}),
                ("static_freq", "EXCITATE_AXIS_AT_FREQ", {"CREATE_GRAPH": 1, "DURATION": 2, "FREQUENCY": 30}))
        for tool, command, params in runs:
            with self.subTest(tool=tool):
                klipper = module_tests.Printer()
                klipper.run(command, **params)
                self.printer.path(CAPTURE).write_bytes(klipper.captures[0])
                result = self.analyze("analyze", CAPTURE, RESULT)
                self.assertEqual(result.returncode, 0, result.stdout)
                document = json.loads(self.printer.read(RESULT))
                self.assertEqual((document["format"], document["tool"]), ("vo-shaketune-result", tool))


for_each_implementation("shaketune", globals(), ShakeTune)
