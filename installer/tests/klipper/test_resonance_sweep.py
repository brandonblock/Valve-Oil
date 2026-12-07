from __future__ import annotations

import types
import unittest

from installer.tests.klipper_fakes import CommandError, load_extra


class Move:
    def calc_junction(self, prev_move):
        return "qidi"


class ToolHead:
    def cmd_M204(self, gcmd):
        return "qidi"


class TestAxis:
    def __init__(self, axis):
        self.vib_dir = (1., 0.) if axis == "x" else (0., 1.)

    def get_point(self, length):
        return (self.vib_dir[0] * length, self.vib_dir[1] * length)

    def get_name(self):
        return "x" if self.vib_dir == (1., 0.) else "y"


class VibrationPulseTest:
    def __init__(self):
        self.accel_per_hz = 150.
        self.hz_per_sec = 1.
        self.runs = []

    def prepare_test(self, gcmd):
        self.freq_start = gcmd.get_float("FREQ_START", 5.)
        self.freq_end = gcmd.get_float("FREQ_END", 133.33)

    def get_start_test_points(self):
        return [(195., 195., 10.)]

    def get_max_freq(self):
        return self.freq_end

    def run_test(self, axis, gcmd):
        self.runs.append(self.accel_per_hz)


class ResonanceTester:
    def __init__(self):
        self.test = VibrationPulseTest()

    def _run_test(self, gcmd, axes, helper):
        return None

    def _get_max_calibration_freq(self):
        return 1.5 * self.test.get_max_freq()


class CalibrationData:
    def normalize_to_frequencies(self):
        return "qidi"


def _load():
    """Import vo_resonance_sweep with stand-ins for the QIDI code it
    wraps."""
    toolhead = types.SimpleNamespace(Move=Move, ToolHead=ToolHead)
    package = types.ModuleType("extras")
    package.__path__ = []
    package.resonance_tester = types.SimpleNamespace(
        VibrationPulseTest=VibrationPulseTest, ResonanceTester=ResonanceTester)
    package.shaper_calibrate = types.SimpleNamespace(
        CalibrationData=CalibrationData, MIN_FREQ=5.)
    return load_extra("resonance_sweep", "extras.vo_resonance_sweep", stand_ins={
        "toolhead": toolhead, "extras": package})


resonance_sweep = _load()
STOCK = {
    "VibrationPulseTest": VibrationPulseTest,
    "ResonanceTester._run_test": ResonanceTester._run_test,
    "ResonanceTester._get_max_calibration_freq": ResonanceTester._get_max_calibration_freq,
    "Move.calc_junction": Move.calc_junction,
    "ToolHead.cmd_M204": ToolHead.cmd_M204,
    "CalibrationData.normalize_to_frequencies": CalibrationData.normalize_to_frequencies,
}


class GCmd:
    error = CommandError

    def __init__(self, **params):
        self.params = params
        self.messages = []

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_float(self, name, default, **kwargs):
        return float(self.params.get(name, default))

    def get_int(self, name, default, **kwargs):
        return int(self.params.get(name, default))

    def respond_info(self, msg):
        self.messages.append(msg)


class FakeToolHead:
    """Records where the test sends the toolhead."""

    def __init__(self, fail_after=None, max_accel_cap=30000.):
        self.max_accel = 20000.
        self.max_accel_cap = max_accel_cap
        self.position = [195., 195., 10., 0.]
        self.positions = []
        self.fail_after = fail_after
        self.lookahead = types.SimpleNamespace(get_last=lambda: None)

    def get_position(self):
        return list(self.position)

    def get_status(self, eventtime):
        return {"max_accel": self.max_accel, "minimum_cruise_ratio": .5}

    def cmd_M204(self, params):
        self.max_accel = min(params["S"], self.max_accel_cap)

    def move(self, newpos, speed):
        if self.fail_after is not None and len(self.positions) >= self.fail_after:
            raise CommandError("Move out of range")
        self.position = list(newpos)
        self.positions.append(tuple(newpos))

    def dwell(self, delay):
        pass


class LookaheadToolHead(FakeToolHead):
    """Calls lookahead callbacks with a print time 0.01 s per queued move, as the moves are planned."""

    def register_lookahead_callback(self, callback):
        callback(100. + 0.01 * len(self.positions))


class Printer:
    def __init__(self, variables=None, toolhead=None):
        self.toolhead = toolhead or FakeToolHead()
        self.scripts = []
        self.tester = ResonanceTester()
        gcode = types.SimpleNamespace(
            create_gcode_command=lambda cmd, line, params: params,
            run_script_from_command=self.scripts.append)
        self.objects = {"toolhead": self.toolhead, "gcode": gcode,
                        "resonance_tester": self.tester}
        if variables is not None:
            self.objects["save_variables"] = types.SimpleNamespace(
                get_status=lambda eventtime: {"variables": variables})
        self.handlers = {}

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def get_reactor(self):
        return types.SimpleNamespace(monotonic=lambda: 0., pause=lambda waketime: None)

    def register_event_handler(self, event, callback):
        self.handlers[event] = callback

    def connect(self):
        resonance_sweep.load_config(types.SimpleNamespace(get_printer=lambda: self))
        self.handlers["klippy:connect"]()
        return self.tester


class ResonanceSweepTest(unittest.TestCase):
    def setUp(self) -> None:
        saved = dict(resonance_sweep.ORIGINALS)
        self.addCleanup(resonance_sweep.ORIGINALS.update, saved)
        for label, obj in STOCK.items():
            resonance_sweep.ORIGINALS[label] = resonance_sweep.source_hash(obj)
        normalize = CalibrationData.__dict__["normalize_to_frequencies"]
        self.addCleanup(setattr, CalibrationData, "normalize_to_frequencies", normalize)

    def run_test(self, printer, **params):
        tester = printer.connect()
        gcmd = GCmd(**params)
        tester.test.prepare_test(gcmd)
        tester.test.run_test(TestAxis("x"), gcmd)
        return tester, gcmd

    def test_saved_variable_and_sweeping_period_choose_the_test(self) -> None:
        cases = [
            (None, {}, True),
            ({"vo_resonance_sweep": 1}, {}, True),
            ({"vo_resonance_sweep": 0}, {}, False),
            ({"vo_resonance_sweep": 0}, {"SWEEPING_PERIOD": 1.2}, True),
            (None, {"SWEEPING_PERIOD": 0}, False),
        ]
        for variables, params, sweeps in cases:
            with self.subTest(variables=variables, params=params):
                printer = Printer(variables)
                tester, gcmd = self.run_test(printer, FREQ_END=20, ACCEL_PER_HZ=60, **params)
                stock = tester.test.stock
                self.assertEqual(stock.runs, [] if sweeps else [60.])
                self.assertEqual(stock.accel_per_hz, 150.)
                self.assertEqual(bool(printer.toolhead.positions), sweeps)
                self.assertIn("with sweeping" if sweeps else "without sweeping", gcmd.messages[0])

    def test_changed_qidi_code_keeps_qidi_test(self) -> None:
        resonance_sweep.ORIGINALS["Move.calc_junction"] = "0" * 64
        printer = Printer()
        tester = printer.connect()
        self.assertIsInstance(tester.test, VibrationPulseTest)
        self.assertIs(CalibrationData.__dict__["normalize_to_frequencies"],
                      STOCK["CalibrationData.normalize_to_frequencies"])

    def test_sweeping_run_stays_near_the_test_point(self) -> None:
        printer = Printer()
        self.run_test(printer)
        xs = [pos[0] - 195. for pos in printer.toolhead.positions]
        self.assertLess(max(abs(x) for x in xs), 25.)
        self.assertTrue(all(pos[1:] == (195., 10., 0.) for pos in printer.toolhead.positions))
        self.assertIs(Move.__dict__["calc_junction"], STOCK["Move.calc_junction"])
        self.assertEqual(printer.scripts[-1], "SET_VELOCITY_LIMIT ACCEL=20000.000 MINIMUM_CRUISE_RATIO=0.500")

    def test_qidi_planning_returns_after_a_failed_run(self) -> None:
        printer = Printer(toolhead=FakeToolHead(fail_after=10))
        with self.assertRaises(CommandError):
            self.run_test(printer, FREQ_END=20)
        self.assertIs(Move.__dict__["calc_junction"], STOCK["Move.calc_junction"])

    def test_default_test_is_lowered_to_fit_max_accel(self) -> None:
        # The Plus 5: accel_per_hz 150 to 133.33 Hz plus the sweep needs 20400.
        printer = Printer(toolhead=FakeToolHead(max_accel_cap=20000.))
        tester, gcmd = self.run_test(printer)
        self.assertTrue(printer.toolhead.positions)
        accel = float(printer.scripts[0].split("ACCEL=")[1].split()[0])
        self.assertLessEqual(accel, 20000.)
        self.assertTrue(any("ACCEL_PER_HZ=147 " in message for message in gcmd.messages))
        self.assertEqual(tester.test.stock.accel_per_hz, 150.)

    def test_a_printer_profile_limit_lowers_the_sweep_further(self) -> None:
        # The Smart 5 skipped steps sweeping at QIDI's 20000 mm/s^2.
        printer = Printer(toolhead=FakeToolHead(max_accel_cap=20000.))
        printer.objects["gcode_macro _vo_printer"] = types.SimpleNamespace(
            variables={"resonance_sweep_max_accel": 13000})
        tester, gcmd = self.run_test(printer)
        accel = float(printer.scripts[0].split("ACCEL=")[1].split()[0])
        self.assertLessEqual(accel, 13000.)
        self.assertTrue(any("ACCEL_PER_HZ=94 " in message for message in gcmd.messages))
        tester = printer.connect()
        with self.assertRaisesRegex(CommandError, "above this printer's sweeping limit 13000"):
            tester.test.prepare_test(GCmd(ACCEL_PER_HZ=150))

    def test_test_beyond_max_accel_is_refused_while_preparing(self) -> None:
        # QIDI's code starts the accelerometer after preparing the test and
        # doesn't stop it after an error.
        cases = [
            (30000., {"ACCEL_PER_HZ": 300}),
            (20000., {"ACCEL_PER_HZ": 150}),
            (20000., {"SWEEPING_ACCEL": 800}),
            (20000., {"FREQ_END": 133.33}),
        ]
        for max_accel_cap, params in cases:
            with self.subTest(max_accel_cap=max_accel_cap, params=params):
                tester = Printer(toolhead=FakeToolHead(max_accel_cap=max_accel_cap)).connect()
                with self.assertRaisesRegex(CommandError, "above max_accel %.0f" % max_accel_cap):
                    tester.test.prepare_test(GCmd(**params))


if __name__ == "__main__":
    unittest.main()


class NativeGenerator:
    """Klipper 0.14's SweepingVibrationsTestGenerator, which sweeps itself."""

    def __init__(self):
        self.vibration_generator = types.SimpleNamespace()

    def prepare_test(self, gcmd, is_z):
        vib = self.vibration_generator
        vib.freq_end = gcmd.get_float("FREQ_END", 100. if is_z else 133.33)
        vib.test_accel_per_hz = gcmd.get_float("ACCEL_PER_HZ", 15. if is_z else 150.)
        self.test_sweeping_accel = gcmd.get_float("SWEEPING_ACCEL", 50. if is_z else 400.)
        self.test_sweeping_period = gcmd.get_float("SWEEPING_PERIOD", 1.2)


class TestProgressTest(unittest.TestCase):
    """A slip during a resonance test is placed at the test frequencies it happened between, so the step-loss monitor
    can say which results to distrust."""

    setUp = ResonanceSweepTest.setUp
    run_test = ResonanceSweepTest.run_test

    def progress(self, printer):
        return printer.objects["vo_resonance_sweep"].progress

    def connect_with_progress(self, printer):
        original = resonance_sweep.load_config
        def load_config(config):
            obj = original(config)
            printer.objects["vo_resonance_sweep"] = obj
            return obj
        self.addCleanup(setattr, resonance_sweep, "load_config", original)
        resonance_sweep.load_config = load_config

    def test_the_sweep_records_when_each_whole_hertz_starts(self) -> None:
        printer = Printer(toolhead=LookaheadToolHead())
        self.connect_with_progress(printer)
        self.run_test(printer, FREQ_END=20)
        test = self.progress(printer).test
        self.assertEqual(test["axis"], "x")
        self.assertEqual(test["start"], 100.)
        self.assertAlmostEqual(test["end"], 100. + 0.01 * len(printer.toolhead.positions))
        self.assertEqual([int(freq) for _, freq in test["marks"]], list(range(5, 20)))
        times = [time for time, _ in test["marks"]]
        self.assertEqual(times, sorted(times))
        # A slip read between two marks is placed between their frequencies.
        marks = {int(freq): time for time, freq in test["marks"]}
        t10, t12 = marks[10], marks[12]
        axis, low, high = self.progress(printer).during(t10 - 0.005, t12 - 0.005)
        self.assertEqual((axis, int(low), int(high)), ("x", 10, 12))
        self.assertIsNone(self.progress(printer).during(test["end"] + 1., test["end"] + 2.))
        self.assertIsNone(self.progress(printer).during(90., 99.))

    def test_tracking_leaves_the_moves_unchanged(self) -> None:
        plain, tracked = Printer(), Printer(toolhead=LookaheadToolHead())
        self.run_test(plain, FREQ_END=20)
        self.connect_with_progress(tracked)
        self.run_test(tracked, FREQ_END=20)
        self.assertEqual(plain.toolhead.positions, tracked.toolhead.positions)

    def test_a_failed_run_still_ends_the_record(self) -> None:
        printer = Printer(toolhead=LookaheadToolHead(fail_after=10))
        self.connect_with_progress(printer)
        with self.assertRaises(CommandError):
            self.run_test(printer, FREQ_END=20)
        self.assertIsNotNone(self.progress(printer).test["end"])

    def test_qidis_own_test_is_recorded_without_frequencies(self) -> None:
        printer = Printer(variables={"vo_resonance_sweep": 0}, toolhead=LookaheadToolHead())
        self.connect_with_progress(printer)
        self.run_test(printer)
        self.assertEqual(self.progress(printer).during(100., 100.), ("x", None, None))

    def test_valve_oils_klipper_reports_each_whole_hertz(self) -> None:
        printer = Printer(toolhead=LookaheadToolHead())
        self.connect_with_progress(printer)
        printer.tester.generator = NativeGenerator()
        runs = []

        class Executor:
            on_frequency = None

            def run_test(self, test_seq, axis, gcmd):
                runs.append(test_seq)
                for freq in (5., 6., 7.):
                    printer.toolhead.move([195., 195., 10., 0.], 10.)
                    self.on_frequency(freq)

        printer.tester.executor = executor = Executor()
        printer.connect()
        executor.run_test(["seq"], TestAxis("y"), GCmd())
        self.assertEqual(runs, [["seq"]])
        test = self.progress(printer).test
        self.assertEqual((test["axis"], [freq for _, freq in test["marks"]]), ("y", [5., 6., 7.]))
        self.assertIsNotNone(test["end"])


class NativeSweepTest(unittest.TestCase):
    """On Klipper 0.14 the module keeps its switch and acceleration limits on
    Klipper's own sweeping test."""

    def prepare(self, variables=None, cap=20000., profile=None, is_z=False, **params):
        printer = Printer(variables, toolhead=FakeToolHead(max_accel_cap=cap))
        printer.tester.generator = generator = NativeGenerator()
        if profile is not None:
            printer.objects["gcode_macro _vo_printer"] = types.SimpleNamespace(
                variables={"resonance_sweep_max_accel": profile})
        printer.connect()
        gcmd = GCmd(**params)
        generator.prepare_test(gcmd, is_z)
        return generator, gcmd

    def test_switch_and_limits(self) -> None:
        cases = [
            # (variables, cap, profile, is_z, params, accel_per_hz, period)
            (None, 30000., None, False, {}, 150., 1.2),
            ({"vo_resonance_sweep": 0}, 30000., None, False, {}, 150., 0.),
            ({"vo_resonance_sweep": 0}, 30000., None, False, {"SWEEPING_PERIOD": 1.2}, 150., 1.2),
            (None, 20000., None, False, {}, 147., 1.2),     # Plus 5
            (None, 20000., 13000., False, {}, 94., 1.2),    # Smart 5
            (None, 20000., 13000., True, {}, 15., 1.2),     # Z is left alone
        ]
        for variables, cap, profile, is_z, params, accel_per_hz, period in cases:
            with self.subTest(variables=variables, cap=cap, profile=profile, is_z=is_z, params=params):
                generator, _ = self.prepare(variables, cap, profile, is_z, **params)
                self.assertEqual(generator.vibration_generator.test_accel_per_hz, accel_per_hz)
                self.assertEqual(generator.test_sweeping_period, period)
        with self.assertRaisesRegex(CommandError, "above this printer's sweeping limit 13000"):
            self.prepare(profile=13000., ACCEL_PER_HZ=150)
