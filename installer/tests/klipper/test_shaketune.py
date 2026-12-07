"""vo_shaketune (installer/klipper/extras/shaketune.py): Shake&Tune's tools on both Klippers.

Upstream Shake&Tune keeps every accelerometer sample in Klipper's process until a test ends, which stalled the host
(its issues 238 and 285), can set the toolhead's acceleration to 0 (issue 271), and leaves acceleration and input
shaping changed when a test fails. These tests run the tools through Valve Oil's Klipper's own resonance test executor
and through vo_resonance_sweep on QIDI's, and check what reaches the capture file, what the printer is left with, and
what is refused before any motion."""
from __future__ import annotations

import json
import math
import struct
import sys
import types
import unittest
from pathlib import Path

from installer.tests.helpers import REPO_ROOT, load_source, temp_path
from installer.tests.klipper_fakes import CommandError, Reactor, load_extra

shaketune = load_extra("shaketune")

SAMPLE_RATE = 400.


def _klipper_executor():
    """Valve Oil's Klipper's ResonanceTestExecutor, from the repository's v0.14 tree."""
    package = types.ModuleType("extras")
    package.__path__ = []
    module = load_source("extras.resonance_tester", REPO_ROOT / "klipper/klippy/extras/resonance_tester.py",
                         stand_ins={"extras": package, "extras.shaper_calibrate": types.ModuleType("shaper_calibrate")})
    return module.ResonanceTestExecutor


class QidiMove:
    def calc_junction(self, prev_move):
        return "qidi"


class QidiToolHeadClass:
    def cmd_M204(self, gcmd):
        return "qidi"


def _resonance_sweep():
    """vo_resonance_sweep with stand-ins for the QIDI code it checks, as test_resonance_sweep loads it."""
    package = types.ModuleType("extras")
    package.__path__ = []
    package.resonance_tester = types.SimpleNamespace(VibrationPulseTest=object, ResonanceTester=object)
    package.shaper_calibrate = types.SimpleNamespace(CalibrationData=object, MIN_FREQ=5.)
    return load_extra("resonance_sweep", "extras.vo_resonance_sweep", stand_ins={
        "toolhead": types.SimpleNamespace(Move=QidiMove, ToolHead=QidiToolHeadClass), "extras": package})


ResonanceTestExecutor = _klipper_executor()
resonance_sweep = _resonance_sweep()


class GCmd:
    error = CommandError

    def __init__(self, **params):
        self.params = {k: str(v) for k, v in params.items()}
        self.messages = []

    def get(self, name, default=None):
        return self.params.get(name, default)

    def _number(self, kind, name, default, minval=None, maxval=None, above=None):
        if name not in self.params:
            if default is None:
                return None
            value = default
        else:
            value = kind(self.params[name])
        if minval is not None and value < minval or above is not None and value <= above \
                or maxval is not None and value > maxval:
            raise CommandError("Error on '%s': out of range" % name)
        return value

    def get_float(self, name, default=None, **kw):
        if name not in self.params and default is None and not kw.pop("_optional", True):
            raise CommandError("missing " + name)
        return self._number(float, name, default, **kw)

    def get_int(self, name, default=None, **kw):
        return self._number(int, name, default, **kw)

    def respond_info(self, msg):
        self.messages.append(msg)


class ToolHead:
    """Print time advances with each move and dwell. Records every move with the acceleration it ran at."""

    def __init__(self, printer, max_accel_cap=None):
        self.printer = printer
        self.print_time = 10.
        self.position = [195., 195., 10., 0.]
        self.moves = []
        self.max_velocity, self.max_accel = 600., 20000.
        self.minimum_cruise_ratio, self.square_corner_velocity = .5, 8.
        self.homed_axes = "xyz"
        self.fail_after = None
        if max_accel_cap is not None:
            self.max_accel_cap = max_accel_cap
        self.lookahead = types.SimpleNamespace(get_last=lambda: None)

    def get_status(self, eventtime):
        return {"max_velocity": self.max_velocity, "max_accel": self.max_accel,
                "minimum_cruise_ratio": self.minimum_cruise_ratio,
                "square_corner_velocity": self.square_corner_velocity, "homed_axes": self.homed_axes,
                "axis_minimum": (0., 0., 0., 0.), "axis_maximum": (390., 390., 340., 0.)}

    def get_position(self):
        return list(self.position)

    def get_last_move_time(self):
        return self.print_time

    def move(self, newpos, speed):
        if self.fail_after is not None and len(self.moves) >= self.fail_after:
            raise CommandError("Move out of range")
        self.printer.chip.deliver(self.print_time)
        distance = math.dist(newpos[:3], self.position[:3])
        self.print_time += max(distance / max(speed, 1.), .001)
        self.position = list(newpos)
        self.moves.append((tuple(newpos), speed, self.max_accel))

    def manual_move(self, coord, speed):
        self.move([c if c is not None else p for c, p in zip(coord, self.position)] + self.position[len(coord):],
                  speed)

    def dwell(self, delay):
        self.print_time += delay

    def wait_moves(self):
        self.printer.chip.deliver(self.print_time)

    def set_max_velocities(self, max_velocity, max_accel, square_corner_velocity, min_cruise_ratio):
        if max_accel is not None:
            self.max_accel = max_accel

    def limit_next_junction_speed(self, speed):
        pass

    def cmd_M204(self, params):
        self.max_accel = min(params["S"], getattr(self, "max_accel_cap", params["S"]))


class Chip:
    """An accelerometer streaming SAMPLE_RATE samples a second of print time, in batches."""

    def __init__(self, printer, bulk=True):
        self.printer = printer
        self.name = "lis2dw"
        self.clients = []
        self.helpers = []
        self.next_time = None
        if bulk:
            self.batch_bulk = types.SimpleNamespace(add_client=self._add_client)

    def _add_client(self, callback):
        self.clients.append(callback)
        if self.next_time is None:
            self.next_time = self.printer.toolhead.print_time

    def start_internal_client(self):
        helper = types.SimpleNamespace(msgs=[], is_finished=False)
        self.helpers.append(helper)
        self.next_time = self.printer.toolhead.print_time
        return helper

    @property
    def running(self):
        return bool(self.clients) or any(not h.is_finished for h in self.helpers)

    def deliver(self, until):
        if not self.running or self.next_time is None:
            return
        data = []
        while self.next_time <= until:
            t = self.next_time
            data.append((t, 1000. * math.sin(t * 2 * math.pi * 40.), 0., 9800.))
            self.next_time += 1. / SAMPLE_RATE
        if not data:
            return
        msg = {"data": data}
        for callback in list(self.clients):
            if not callback(msg):
                self.clients.remove(callback)
        for helper in self.helpers:
            if not helper.is_finished:
                helper.msgs.append(msg)
        if not self.running:
            self.next_time = None


class TestReactor(Reactor):
    def __init__(self, printer):
        super().__init__()
        self.printer = printer
        self.on_pause = self._advance

    def unregister_timer(self, timer):
        self.timers.remove(timer)

    def _advance(self, waketime):
        self.now = max(self.now, waketime)
        # The toolhead runs ahead of the clock by the time it has queued; samples come in half-second batches.
        self.printer.chip.deliver(self.printer.toolhead.print_time + .5)
        for timer in list(self.timers):
            if timer.waketime <= self.now:
                timer.waketime = timer.callback(self.now)


class InputShaper:
    def __init__(self):
        self.enabled = True
        self.calls = []

    def disable_shaping(self):
        self.enabled = False
        self.calls.append("disable")

    def enable_shaping(self):
        self.enabled = True
        self.calls.append("enable")


class ConfigFile:
    def __init__(self, kinematics):
        self.status_raw_config = {"printer": {"kinematics": kinematics},
                                  "lis2dw": {"axes_map": "y,z,-x"},
                                  "stepper_x": {"microsteps": "16", "rotation_distance": "40"}}
        self.saved = {}

    def get_status(self, eventtime):
        return {"config": self.status_raw_config, "settings": {"printer": {}}}

    def set(self, section, option, value):
        self.saved[(section, option)] = value


class Process:
    """vo-services shaketune analyze: writes the result JSON when it ends."""

    def __init__(self, printer, argv, stderr, **kw):
        self.argv = argv
        self.returncode = None
        self.polls = 0
        self.behaviour = printer.analyzer
        self.killed = False
        printer.analyses.append(argv)
        capture = Path(argv[3])
        printer.captures.append(capture.read_bytes())
        if self.behaviour == "fail":
            stderr.write(b"progress\nThe capture has no end record\n")

    def poll(self):
        self.polls += 1
        if self.behaviour == "hang" or self.polls < 3:
            return None
        if self.returncode is None:
            if self.behaviour == "fail":
                self.returncode = 1
            else:
                Path(self.argv[4]).write_text(json.dumps({
                    "format": "vo-shaketune-result", "version": 1, "summary": ["Recommended shaper: mzv @ 52.4 Hz"],
                    "warnings": [], "data": {}}), encoding="utf-8")
                self.returncode = 0
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self):
        return self.returncode


class Printer:
    def __init__(self, *, klipper="v0.14", kinematics="corexy", bulk=True, max_accel_cap=None, options=None,
                 objects=None, recognized=True):
        self.config_dir = temp_path("vo-shaketune-")
        self.reactor = TestReactor(self)
        self.toolhead = ToolHead(self, max_accel_cap)
        self.chip = Chip(self, bulk)
        self.input_shaper = InputShaper()
        self.configfile = ConfigFile(kinematics)
        self.scripts = []
        self.commands = {}
        self.handlers = {}
        self.analyzer = "ok"
        self.analyses = []
        self.captures = []
        self.processes = []
        self.gcode = types.SimpleNamespace(
            register_command=self._register, run_script_from_command=self._script, respond_info=lambda m: None,
            create_gcode_command=lambda cmd, line, params: params, ready_gcode_handlers={}, base_gcode_handlers={})
        self.objects = {"toolhead": self.toolhead, "gcode": self.gcode, "configfile": self.configfile,
                        "input_shaper": self.input_shaper, "lis2dw": self.chip}
        self.command_error = CommandError
        if klipper == "v0.14":
            config = types.SimpleNamespace(get_printer=lambda: self)
            self.objects["resonance_tester"] = types.SimpleNamespace(
                generator=types.SimpleNamespace(
                    vibration_generator=types.SimpleNamespace(min_freq=5., max_freq=133.33, accel_per_hz=150.),
                    sweeping_accel=400., sweeping_period=1.2),
                executor=ResonanceTestExecutor(config), probe_points=[(195., 195., 10.)],
                accel_chip_names=[("xy", "lis2dw")])
        elif klipper == "qidi":
            stock = types.SimpleNamespace(min_freq=5., max_freq=133.33, accel_per_hz=150., hz_per_sec=1.,
                                          get_start_test_points=lambda: [(195., 195., 10.)])
            test = resonance_sweep.SweepingTest(self, stock) if recognized else stock
            if not recognized:
                stock.accel_per_hz = 150.
            self.objects["resonance_tester"] = types.SimpleNamespace(test=test, accel_chip_names=[("xy", "lis2dw")])
        self.objects.update(objects or {})
        self.module = shaketune.ShakeTune(Config(self, dict({"analyzer": "/fake/vo-services"}, **(options or {}))))
        self.module.popen = lambda argv, **kw: self._process(argv, **kw)
        self.objects["vo_shaketune"] = self.module
        self.handlers["klippy:connect"]()

    def _process(self, argv, **kw):
        process = Process(self, argv, **kw)
        self.processes.append(process)
        return process

    def _register(self, name, handler, desc=None):
        self.commands[name] = handler
        self.gcode.ready_gcode_handlers[name] = handler

    def _script(self, script):
        self.scripts.append(script)
        words = script.split()
        if words[0] == "SET_VELOCITY_LIMIT":
            for word in words[1:]:
                key, value = word.split("=")
                attr = {"VELOCITY": "max_velocity", "ACCEL": "max_accel", "MINIMUM_CRUISE_RATIO":
                        "minimum_cruise_ratio", "SQUARE_CORNER_VELOCITY": "square_corner_velocity"}[key]
                setattr(self.toolhead, attr, float(value))

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return {"config_file": str(self.config_dir / "printer.cfg")}

    def register_event_handler(self, event, callback):
        self.handlers[event] = callback

    def run(self, command, **params):
        gcmd = GCmd(**params)
        self.commands[command](gcmd)
        return gcmd

    def files(self, tool):
        folder = self.config_dir / "vo_shaketune" / tool
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


class Config:
    def __init__(self, printer, options):
        self.printer = printer
        self.options = options

    def get_printer(self):
        return self.printer

    def get(self, name, default=None):
        return self.options.get(name, default)

    def getint(self, name, default=None, **kw):
        return int(self.options[name]) if name in self.options else default

    def getfloat(self, name, default=None, **kw):
        return float(self.options[name]) if name in self.options else default

    def getboolean(self, name, default=None):
        return bool(self.options[name]) if name in self.options else default


def parse_capture(raw: bytes):
    """A .vost capture: (header, {measurement: [(t, x, y, z)]}, ended)."""
    offset = 0
    header = None
    measurements = {}
    ended = False
    while offset < len(raw):
        end = raw.index(b"\n", offset)
        record = json.loads(raw[offset:end])
        offset = end + 1
        if header is None:
            header = record
        elif record.get("end"):
            ended = True
        else:
            size = record["n"] * 32
            values = struct.unpack("<%dd" % (record["n"] * 4), raw[offset:offset + size])
            offset += size
            measurements.setdefault(record["m"], []).extend(
                tuple(values[i:i + 4]) for i in range(0, len(values), 4))
    return header, measurements, ended


class ShakeTuneToolsTest(unittest.TestCase):
    def assert_restored(self, printer):
        head = printer.toolhead
        self.assertEqual((head.max_velocity, head.max_accel, head.minimum_cruise_ratio, head.square_corner_velocity),
                         (600., 20000., .5, 8.))
        self.assertTrue(printer.input_shaper.enabled)
        self.assertFalse(printer.chip.running)

    def test_belts_on_valve_oils_klipper(self) -> None:
        printer = Printer()
        gcmd = printer.run("COMPARE_BELTS_RESPONSES", FREQ_START=5, FREQ_END=15)
        header, measurements, ended = parse_capture(printer.captures[0])
        self.assertEqual((header["format"], header["version"], header["tool"]), ("vo-shaketune-capture", 1, "belts"))
        self.assertEqual(header["params"]["kinematics"], "corexy")
        self.assertEqual(header["params"]["test_params"]["mode"], "SWEEPING")
        self.assertEqual(header["params"]["max_freq"], 200.)
        self.assertTrue(ended)
        self.assertEqual(list(measurements), ["A", "B"])
        # Each belt's samples are its own test's: B starts after A ends.
        self.assertLess(measurements["A"][-1][0], measurements["B"][0][0])
        self.assertTrue(all(sample[3] == 9800. for sample in measurements["A"]))
        # The toolhead is never set to acceleration 0.
        self.assertTrue(printer.toolhead.moves)
        self.assertGreater(min(accel for _, _, accel in printer.toolhead.moves), 0.)
        self.assert_restored(printer)
        name = printer.files("belts")
        self.assertEqual(len(name), 1)
        self.assertRegex(name[0], r"^\d{8}-\d{6}\.json$")
        self.assertEqual(printer.module.status["last_result"], "vo_shaketune/belts/" + name[0])
        self.assertEqual(printer.analyses[0][:3], ["/fake/vo-services", "shaketune", "analyze"])
        self.assertIn("Recommended shaper: mzv @ 52.4 Hz", gcmd.messages)
        self.assertFalse(printer.module.status["active"])

    def test_input_shaper_on_qidis_klipper(self) -> None:
        printer = Printer(klipper="qidi")
        sys.modules["extras.vo_resonance_sweep"] = resonance_sweep
        self.addCleanup(sys.modules.pop, "extras.vo_resonance_sweep", None)
        printer.run("AXES_SHAPER_CALIBRATION", FREQ_START=5, FREQ_END=12)
        self.assertEqual(printer.files("input_shaper"), sorted(printer.files("input_shaper")))
        self.assertEqual(len(printer.files("input_shaper")), 2)
        self.assertTrue(all(name.endswith(("-x.json", "-y.json")) for name in printer.files("input_shaper")))
        for raw, axis in zip(printer.captures, "xy"):
            header, measurements, _ = parse_capture(raw)
            self.assertEqual(header["params"]["axis"], axis)
            self.assertEqual(list(measurements), [axis.upper()])
        self.assertGreater(min(accel for _, _, accel in printer.toolhead.moves), 0.)
        self.assert_restored(printer)

    def test_qidi_code_vo_resonance_sweep_did_not_recognize_is_refused(self) -> None:
        printer = Printer(klipper="qidi", recognized=False)
        with self.assertRaisesRegex(CommandError, "didn't recognize QIDI's resonance test"):
            printer.run("COMPARE_BELTS_RESPONSES")
        self.assertEqual(printer.toolhead.moves, [])

    def test_refused_before_any_motion(self) -> None:
        cases = [
            ({}, "COMPARE_BELTS_RESPONSES", {}, "Home X, Y and Z"),
            ({"objects": {"resonance_tester": None}}, "AXES_SHAPER_CALIBRATION", {}, "resonance_tester"),
            ({"kinematics": "cartesian"}, "COMPARE_BELTS_RESPONSES", {}, "CoreXY or CoreXZ"),
            ({}, "AXES_SHAPER_CALIBRATION", {"ACCEL_CHIP": "adxl345"}, "isn't an accelerometer"),
            ({"max_accel_cap": 20000.}, "AXES_SHAPER_CALIBRATION", {"ACCEL_PER_HZ": 150}, "above max_accel 20000"),
            ({}, "CREATE_VIBRATIONS_PROFILE", {"MIN_SPEED": 50, "MAX_SPEED": 40}, "MIN_SPEED"),
        ]
        for kwargs, command, params, message in cases:
            with self.subTest(command=command, kwargs=kwargs, params=params):
                printer = Printer(**kwargs)
                if message.startswith("Home"):
                    printer.toolhead.homed_axes = "xy"
                with self.assertRaisesRegex(CommandError, message):
                    printer.run(command, **params)
                self.assertEqual(printer.toolhead.moves, [])
                self.assertEqual(printer.scripts, [])
                self.assertEqual(printer.files("input_shaper") + printer.files("belts"), [])

    def test_default_test_is_lowered_to_fit_max_accel(self) -> None:
        # The Plus 5: accel_per_hz 150 to 133.33 Hz plus the sweep needs 20400.
        printer = Printer(max_accel_cap=20000.)
        gcmd = printer.run("COMPARE_BELTS_RESPONSES")
        self.assertTrue(any("ACCEL_PER_HZ lowered from 150 to 147" in message for message in gcmd.messages))
        header, _, _ = parse_capture(printer.captures[0])
        self.assertEqual(header["params"]["test_params"]["accel_per_hz"], 147.)

    def test_failure_mid_test_restores_and_saves_nothing(self) -> None:
        printer = Printer()
        printer.toolhead.fail_after = 40
        with self.assertRaisesRegex(CommandError, "Move out of range"):
            printer.run("COMPARE_BELTS_RESPONSES", FREQ_START=5, FREQ_END=15)
        printer.chip.deliver(printer.toolhead.print_time + 1.)
        self.assert_restored(printer)
        self.assertEqual(printer.files("belts"), [])
        self.assertEqual(printer.analyses, [])
        self.assertIn("Move out of range", printer.module.status["last_error"])
        self.assertFalse(printer.module.status["active"])

    def test_analysis_failure_and_timeout(self) -> None:
        printer = Printer()
        printer.analyzer = "fail"
        with self.assertRaisesRegex(CommandError, "The analysis failed. The capture has no end record"):
            printer.run("COMPARE_BELTS_RESPONSES", FREQ_START=5, FREQ_END=15)
        self.assertEqual(printer.files("belts"), [])
        self.assert_restored(printer)
        printer.analyzer = "hang"
        with self.assertRaisesRegex(CommandError, "didn't finish within 30 s"):
            printer.module.settings["timeout"] = 30.
            printer.run("COMPARE_BELTS_RESPONSES", FREQ_START=5, FREQ_END=15)
        self.assertTrue(printer.processes[-1].killed)
        self.assertEqual(printer.files("belts"), [])

    def test_raw_data_kept_only_when_asked(self) -> None:
        printer = Printer(options={"keep_raw_data": True})
        printer.run("COMPARE_BELTS_RESPONSES", FREQ_START=5, FREQ_END=15)
        names = printer.files("belts")
        self.assertEqual([Path(name).suffix for name in names], [".json", ".vost"])
        self.assertEqual(Path(names[0]).stem, Path(names[1]).stem)

    def test_results_are_pruned_per_tool(self) -> None:
        printer = Printer(options={"number_of_results_to_keep": 2})
        printer.run("EXCITATE_AXIS_AT_FREQ", CREATE_GRAPH=1, DURATION=1)
        for _ in range(3):
            printer.run("COMPARE_BELTS_RESPONSES", FREQ_START=5, FREQ_END=8)
        self.assertEqual(len(printer.files("belts")), 2)
        self.assertEqual(len(printer.files("static_freq")), 1)

    def test_accelerometer_without_bulk_helper(self) -> None:
        printer = Printer(bulk=False)
        printer.run("AXES_MAP_CALIBRATION")
        header, measurements, ended = parse_capture(printer.captures[0])
        self.assertEqual(list(measurements), ["axesmap_X", "axesmap_Y", "axesmap_Z"])
        self.assertEqual(header["params"]["current_axes_map"], "y,z,-x")
        self.assertTrue(ended)
        helper = printer.chip.helpers[0]
        self.assertTrue(helper.is_finished)
        self.assertEqual(helper.msgs, [])
        self.assertEqual(printer.reactor.timers, [])
        self.assert_restored(printer)

    def test_vibrations_profile(self) -> None:
        printer = Printer()
        printer.run("CREATE_VIBRATIONS_PROFILE", MIN_SPEED=20, MAX_SPEED=30, SPEED_INCREMENT=5)
        header, measurements, _ = parse_capture(printer.captures[0])
        self.assertEqual(header["params"]["speeds"], [20., 25., 30.])
        self.assertEqual(header["params"]["main_angles"], [45, 135])
        self.assertEqual(header["params"]["motors"], [])  # no TMC sections, as the Max 4's closed loop
        self.assertEqual(header["params"]["max_freq"], 1000.)
        self.assertEqual(list(measurements)[:2], ["vib_an45_00sp20_00", "vib_an45_00sp25_00"])
        self.assertEqual(len(measurements), 6)
        # Shaping stays on, as upstream measures with the printer's own shaper.
        self.assertEqual(printer.input_shaper.calls, [])
        self.assertIn("SQUARE_CORNER_VELOCITY=5.000", " ".join(printer.scripts))
        self.assert_restored(printer)

    def test_excitation_without_graph_records_nothing(self) -> None:
        printer = Printer()
        gcmd = printer.run("EXCITATE_AXIS_AT_FREQ", FREQUENCY=30, DURATION=2, AXIS="a", X_POS=100, Y_POS=120)
        self.assertEqual(printer.toolhead.moves[0][0][:2], (100., 120.))
        self.assertEqual(printer.analyses, [])
        self.assertIn("Excitation done.", gcmd.messages)
        self.assert_restored(printer)

    def test_apply_offers_the_shaper_for_saving(self) -> None:
        printer = Printer()
        printer.run("VO_SHAKETUNE_APPLY", AXIS="y", SHAPER="MZV", FREQ=48.25, DAMPING=.08)
        self.assertEqual(printer.scripts, ["SET_INPUT_SHAPER SHAPER_TYPE_Y=mzv SHAPER_FREQ_Y=48.2 DAMPING_RATIO_Y=0.080"])
        self.assertEqual(printer.configfile.saved, {("input_shaper", "shaper_type_y"): "mzv",
                                                    ("input_shaper", "shaper_freq_y"): "48.2",
                                                    ("input_shaper", "damping_ratio_y"): "0.080"})
        with self.assertRaisesRegex(CommandError, "SHAPER must be one of"):
            printer.run("VO_SHAKETUNE_APPLY", AXIS="x", SHAPER="bogus", FREQ=40)


class UpstreamShakeTuneTest(unittest.TestCase):
    def test_upstream_shaketune_keeps_its_commands(self) -> None:
        upstream = types.SimpleNamespace()
        printer = Printer(objects={"shaketune": upstream})
        self.assertEqual(list(printer.commands), ["VO_SHAKETUNE_APPLY"])


if __name__ == "__main__":
    unittest.main()
