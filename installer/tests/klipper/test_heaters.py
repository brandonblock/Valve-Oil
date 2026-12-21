"""Valve Oil's Klipper never takes a number that isn't finite as a heater target, a heater's output, or a move, and one
heaters.py gives each printer QIDI's soft start.

Every comparison with a NaN is false, so SET_HEATER_TEMPERATURE TARGET=nan passed each range check, the PID's clamp
turned it into full power, and verify_heater's error became a NaN that never reached its limit. The heater then stayed
at full power with nothing left to stop it but the sensor's own maximum."""
from __future__ import annotations

import configparser
import math
import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.klipper.test_step_underrun import toolhead
from installer.tests.klipper_fakes import NEVER, Reactor, load_extra

KLIPPY = REPO_ROOT / "klipper/klippy"
STOCK = REPO_ROOT / "installer/stock"
NAN, INF = float("nan"), float("inf")
NOT_FINITE = (NAN, INF, -INF)
# As G-code or a config can write them. 1e999 is past what a float holds, so it reads as infinity.
NOT_FINITE_TEXT = ("nan", "NaN", "-nan", "inf", "-inf", "infinity", "1e999", "9" * 400)

gcode = load_source("vo_test_heaters_gcode", KLIPPY / "gcode.py")
configfile = load_source("vo_test_heaters_configfile", KLIPPY / "configfile.py")
heaters = load_source("vo_test_heaters_heaters", KLIPPY / "extras/heaters.py")
verify_heater = load_source("vo_test_heaters_verify", KLIPPY / "extras/verify_heater.py")
gcode_move = load_source("vo_test_heaters_gcode_move", KLIPPY / "extras/gcode_move.py")
extruder = load_source("vo_test_heaters_extruder", KLIPPY / "kinematics/extruder.py",
                       stand_ins={"stepper": types.ModuleType("stepper"), "chelper": types.ModuleType("chelper")})
heater_limits = load_extra("heater_limits", "vo_test_heaters_limits")
accel_capture = load_extra("accel_capture", "vo_test_heaters_accel_capture")


def command(line):
    name, *words = line.split()
    dispatch = types.SimpleNamespace(respond_info=lambda msg, log=True: None, respond_raw=lambda msg: None)
    return gcode.GCodeCommand(dispatch, name, line, dict(word.split("=", 1) for word in words), False)


class Mcu:
    """The heater's board, whose print time is the reactor's clock."""

    def __init__(self):
        self.sent = []

    def get_mcu(self):
        return self

    def estimated_print_time(self, eventtime):
        return eventtime

    def set_pwm(self, print_time, value):
        self.sent.append((round(print_time, 3), value))

    def setup_cycle_time(self, cycle_time):
        pass

    def setup_max_duration(self, max_duration):
        pass


class Sensor:
    def setup_minmax(self, min_temp, max_temp):
        pass

    def setup_callback(self, callback):
        pass

    def get_report_time_delta(self):
        return .3


class Printer:
    """One heater from a printer's stock config, on Klipper's own Heater, control, and heater check."""

    command_error = gcode.CommandError
    config_error = configparser.Error

    def __init__(self, section="extruder", stock="qidi-max4-defaults/firmwares/01.01.07.01", check=None):
        self.reactor, self.mcu = Reactor(), Mcu()
        self.shutdowns, self.console, self.events = [], [], []
        self.objects = {
            "heater_bed": types.SimpleNamespace(heater_bed_state=2),
            "toolhead": types.SimpleNamespace(get_position=lambda: [0., 0., 0., 0.],
                                              register_lookahead_callback=lambda callback: None),
            "pins": types.SimpleNamespace(setup_pin=lambda kind, pin: self.mcu),
            "gcode": types.SimpleNamespace(register_mux_command=lambda *args, **kwargs: None,
                                           respond_info=self.console.append),
        }
        stock_config = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(";", "#"))
        stock_config.read(STOCK / stock / "config/printer.cfg", encoding="utf-8")
        self.heater = heaters.Heater(configfile.ConfigWrapper(self, stock_config, {}, section), Sensor())
        self.name = self.heater.short_name
        self.pheaters = self.objects["heaters"] = types.SimpleNamespace(
            heaters={self.name: self.heater}, lookup_heater=lambda name: self.pheaters.heaters[name],
            set_temperature=lambda heater, temp, wait=False: heater.set_temp(temp))
        check_config = configparser.RawConfigParser()
        check_config.read_dict({f"verify_heater {self.name}": check or {}})
        self.check = verify_heater.HeaterCheck(
            configfile.ConfigWrapper(self, check_config, {}, f"verify_heater {self.name}"))
        self.check.handle_connect()

    def get_printer(self):
        return self

    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return {}

    def load_object(self, config, name):
        pass

    def register_event_handler(self, event, callback):
        pass

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def is_shutdown(self):
        return bool(self.shutdowns)

    def invoke_shutdown(self, msg):
        self.shutdowns.append(msg)

    def read(self, temp):
        """The sensor's next reading, 0.3 s after the last."""
        self.reactor.now = round(self.reactor.now + .3, 3)
        self.heater.stats(self.reactor.now)
        self.heater.temperature_callback(self.reactor.now, temp)

    def outputs(self, temps):
        """What the control gives the heater for each reading, whether or not it's sent to the board."""
        given, set_pwm = [], self.heater.set_pwm
        self.heater.set_pwm = lambda read_time, value: given.append(round(value, 4)) or set_pwm(read_time, value)
        for temp in temps:
            self.read(temp)
        self.heater.set_pwm = set_pwm
        return given


class NonFiniteTargetTest(unittest.TestCase):
    def test_a_command_with_a_value_that_is_not_finite_is_an_ordinary_error(self) -> None:
        printer = Printer()
        printer.heater.set_temp(200.)
        for text in NOT_FINITE_TEXT:
            with self.subTest(text=text[:12]):
                with self.assertRaises(gcode.CommandError):
                    printer.heater.cmd_SET_HEATER_TEMPERATURE(command(f"SET_HEATER_TEMPERATURE TARGET={text}"))
                with self.assertRaises(gcode.CommandError):
                    command(f"M221 S={text}").get_float("S", 100., above=0.)
        self.assertEqual(printer.heater.target_temp, 200.)
        self.assertFalse(printer.is_shutdown())

    def test_defaults_that_are_not_finite_still_work(self) -> None:
        """TEMPERATURE_WAIT's MINIMUM and MAXIMUM default to infinities in Klipper's code."""
        self.assertEqual(command("TEMPERATURE_WAIT").get_float("MAXIMUM", INF, above=-INF), INF)
        section = configparser.RawConfigParser()
        section.read_dict({"part": {}})
        config = configfile.ConfigWrapper(None, section, {}, "part")
        self.assertEqual(config.getfloat("limit", INF), INF)
        self.assertEqual(config.getfloatlist("limits", (INF,)), (INF,))

    def test_the_config_refuses_a_nan_and_takes_infinity_within_an_options_limits(self) -> None:
        """An operator can have an option set to inf, so an update that refused it would stop a printer that starts.
        A NaN is refused with its option named, and an option's own limits still refuse infinity."""
        def config(text):
            section = configparser.RawConfigParser()
            section.read_dict({"part": {"one": text, "list": f"1.0, {text}"}})
            return configfile.ConfigWrapper(None, section, {}, "part")

        for text in NOT_FINITE_TEXT:
            with self.subTest(text=text[:12]):
                part, value = config(text), float(text)
                if math.isnan(value):
                    for option, get in (("one", part.getfloat), ("list", part.getfloatlist)):
                        with self.assertRaisesRegex(configparser.Error, f"'{option}' in section 'part'"):
                            get(option)
                    continue
                self.assertEqual(part.getfloat("one"), value)
                self.assertEqual(part.getfloat("one", **({"minval": 0.} if value > 0. else {"maxval": 0.})), value)
                self.assertEqual(part.getfloatlist("list"), (1., value))
                for limits in ({"minval": 0., "maxval": 100.}, {"above": 0., "below": 100.}):
                    with self.assertRaisesRegex(configparser.Error, "'one' in section 'part' must"):
                        part.getfloat("one", **limits)

    def test_a_measurement_puts_back_an_infinite_speed_limit_from_the_config(self) -> None:
        """SET_VELOCITY_LIMIT refuses infinity, and refusing it would lose the other limits sent with it."""
        head = object.__new__(toolhead.ToolHead)
        head.max_velocity, head.max_accel, head.max_accel_cap = INF, 10000., 20000.
        head.square_corner_velocity, head.min_cruise_ratio = 5., .5
        head.get_status = lambda eventtime: {"max_velocity": head.max_velocity, "max_accel": head.max_accel,
                                             "minimum_cruise_ratio": head.min_cruise_ratio,
                                             "square_corner_velocity": head.square_corner_velocity}

        def run_script(script):
            gcmd = command(script)
            head.set_max_velocities(*[gcmd.get_float(name, None) for name in (
                "VELOCITY", "ACCEL", "SQUARE_CORNER_VELOCITY", "MINIMUM_CRUISE_RATIO")])

        printer = Printer()
        printer.objects.update(toolhead=head, gcode=types.SimpleNamespace(run_script_from_command=run_script))
        limits = accel_capture.Limits(printer, False, "test")
        limits.set(500., scv=1.)
        head.set_max_velocities(100., None, None, None)
        limits.restore()
        self.assertEqual((head.max_velocity, head.max_accel, head.square_corner_velocity, head.min_cruise_ratio),
                         (INF, 10000., 5., .5))

    def test_code_setting_a_target_that_is_not_finite_is_refused(self) -> None:
        """QIDI's modules and Valve Oil's call set_temp themselves, through the limit when the heater has one."""
        printer = Printer()
        limited = heater_limits.Limit(printer, "extruder", 370., printer.heater.set_temp)
        passed_on = []
        for set_temp in (printer.heater.set_temp, limited,
                         heater_limits.Limit(printer, "extruder", 370., passed_on.append)):
            for value in NOT_FINITE:
                with self.assertRaises(gcode.CommandError):
                    set_temp(value)
        self.assertEqual((printer.heater.target_temp, passed_on), (0., []))
        limited(200.)
        self.assertEqual(printer.heater.target_temp, 200.)
        limited(400.)
        self.assertEqual(printer.heater.target_temp, 370.)
        # PID_CALIBRATE moves the target itself.
        for value in NOT_FINITE:
            printer.heater.alter_target(value)
            self.assertEqual(printer.heater.target_temp, 0.)


class NonFiniteControlTest(unittest.TestCase):
    def test_a_target_that_is_not_a_number_turns_the_heater_off(self) -> None:
        printer = Printer()
        printer.heater.set_temp(200.)
        printer.read(25.)
        self.assertEqual(printer.mcu.sent[-1][1], 1.)
        printer.heater.target_temp = NAN  # as a module that skips set_temp would
        printer.read(25.)
        self.assertEqual(printer.mcu.sent[-1][1], 0.)

    def test_a_reading_that_is_not_finite_turns_the_heater_off_until_the_next(self) -> None:
        for control in ("pid", "watermark"):
            for value in NOT_FINITE:
                with self.subTest(control=control, reading=value):
                    printer = Printer()
                    if control == "watermark":
                        heater = printer.heater
                        heater.control = heaters.ControlBangBang(
                            heater, types.SimpleNamespace(getfloat=lambda name, default, above=None: default))
                    printer.heater.set_temp(200.)
                    printer.read(100.)
                    self.assertEqual(printer.mcu.sent[-1][1], 1.)
                    printer.read(value)
                    self.assertEqual(printer.mcu.sent[-1][1], 0.)
                    self.assertTrue(math.isfinite(printer.heater.get_temp(printer.reactor.now)[0]))
                    printer.read(100.)
                    self.assertEqual(printer.mcu.sent[-1][1], 1.)

    def test_the_pid_itself_gives_no_power_for_a_nan(self) -> None:
        printer = Printer()
        for temp, target in ((25., NAN), (NAN, 200.), (NAN, NAN)):
            given = []
            control = heaters.ControlPID(
                types.SimpleNamespace(name="extruder", open_5s_limit=False, get_max_power=lambda: 1.,
                                      get_smooth_time=lambda: 1., set_pwm=lambda read_time, value: given.append(value)),
                types.SimpleNamespace(get_printer=lambda: printer, getfloat=lambda name: 20.))
            control.temperature_update(.3, temp, target)
            self.assertEqual(given, [0.])


class NonFiniteVerifyTest(unittest.TestCase):
    def run_check(self, printer, seconds):
        for _ in range(seconds):
            printer.reactor.now += 1.
            if printer.check.check_event(printer.reactor.now) == NEVER:
                return

    def test_a_temperature_or_target_that_is_not_finite_is_a_fault(self) -> None:
        for temp, target in ((NAN, 200.), (200., NAN), (INF, 200.), (200., INF), (NAN, 0.)):
            with self.subTest(temp=temp, target=target):
                printer = Printer()
                printer.heater.get_temp = lambda eventtime: (temp, target)
                self.run_check(printer, 1)
                self.assertEqual(len(printer.shutdowns), 1)
                self.assertIn("Heater extruder has an invalid temperature or target", printer.shutdowns[0])

    def test_a_sensor_that_stops_giving_finite_readings_is_a_fault(self) -> None:
        printer = Printer()
        printer.heater.set_temp(200.)
        for _ in range(20):
            printer.read(200.)
            printer.check.check_event(printer.reactor.now)
        self.assertFalse(printer.is_shutdown())
        for _ in range(40):
            printer.read(NAN)
            if printer.check.check_event(printer.reactor.now) == NEVER:
                break
        self.assertIn("not heating at expected rate", printer.shutdowns[0])

    def test_a_box_heater_ends_its_heat_and_never_stops_the_printer(self) -> None:
        printer = Printer(check={"is_box_heater": "True"})
        printer.heater.set_temp(60.)
        printer.heater.target_temp = NAN
        self.run_check(printer, 3)
        self.assertEqual(printer.shutdowns, [])
        self.assertEqual(printer.heater.target_temp, 0.)
        self.assertEqual(len([line for line in printer.console if "QDE_005_001" in line]), 1)


class NonFiniteMoveTest(unittest.TestCase):
    def g1(self, **params):
        """A G1 from X10 Y10 Z10 with these words, and what reached the toolhead."""
        moves = []
        move = object.__new__(gcode_move.GCodeMove)
        move.axis_map = {"X": 0, "Y": 1, "Z": 2, "E": 3}
        move.absolute_coord, move.allow_absolute_extrude, move.extrude_factor = True, False, 1.
        move.base_position, move.last_position = [0.] * 4, [10., 10., 10., 0.]
        move.speed, move.speed_factor, move.toolhead = 25., 1. / 60., None
        move.move_with_transform = lambda pos, speed: moves.append((list(pos), speed))
        gcmd = command("G1")
        gcmd.get_command_parameters().update(params)
        move.cmd_G1(gcmd)
        return moves

    def test_a_g1_word_that_is_not_finite_is_an_ordinary_error(self) -> None:
        self.assertEqual(self.g1(X="12", E=".5", F="600"), [([12., 10., 10., .5], 10.)])
        for word in "XYZEF":
            for text in NOT_FINITE_TEXT:
                with self.subTest(word=word, text=text[:12]), self.assertRaises(gcode.CommandError):
                    self.g1(**{"X": "12", "E": ".5", word: text})

    def test_a_move_that_is_not_finite_never_reaches_the_lookahead(self) -> None:
        """Every move is a toolhead Move, whichever module makes it. An infinite one is past every axis limit, so the
        kinematics refuse it; no limit refuses a NaN."""
        head = types.SimpleNamespace(max_accel=10000., junction_deviation=.01, max_velocity=600., mcr_pseudo_accel=5000.,
                                     printer=types.SimpleNamespace(command_error=gcode.CommandError))
        for size in (4, 5):
            start = [10.] * size
            for axis in range(size):
                if axis >= 3 and size == 4:
                    continue
                end = list(start)
                end[axis] = NAN
                with self.subTest(axes=size, axis=axis), self.assertRaises(gcode.CommandError):
                    toolhead.Move(head, start, end, 100.)
            end = start[:3] + [NAN] * (size - 3)
            with self.assertRaises(gcode.CommandError):
                toolhead.Move(head, start, end, 100.)
        # Extrusion along with X, Y, or Z is the extruder's to check.
        part = object.__new__(extruder.PrinterExtruder)
        part.heater = types.SimpleNamespace(can_extrude=True)
        part.printer = head.printer
        part.max_e_dist, part.max_extrude_ratio = 1000., 200.
        part.max_e_velocity, part.max_e_accel = 5000., 5000.
        part.nozzle_diameter, part.filament_area = .4, 2.4
        for axis in range(3):
            for value in NOT_FINITE:
                end = [10., 10., 10., value]
                end[axis] = 20.
                with self.subTest(axis=axis, value=value), self.assertRaises(gcode.CommandError):
                    part.check_move(toolhead.Move(head, [10., 10., 10., 0.], end, 100.), 3)
            end = [10., 10., 10., .5]
            end[axis] = 20.
            part.check_move(toolhead.Move(head, [10., 10., 10., 0.], end, 100.), 3)


class SoftStartTest(unittest.TestCase):
    """QIDI's soft start, with each printer's stock config, as its own Klipper's control gives it."""

    def test_the_chamber_starts_at_30_percent_each_time_its_output_leaves_0(self) -> None:
        printer = Printer("heater_generic chamber")
        printer.heater.set_temp(60.)
        # 5 s from the first output, which is 17 readings 0.3 s apart.
        self.assertEqual(printer.outputs([25.] * 20), [.3] * 17 + [1.] * 3)
        # Over the target the output falls to 0 with the target unchanged, and the soft start begins again.
        self.assertEqual(printer.outputs([62.] * 4 + [25.] * 20)[-20:], [.3] * 17 + [1.] * 3)

    def test_the_smart_5_nozzle_starts_at_half_power_each_time_its_target_leaves_0(self) -> None:
        printer = Printer(stock="qidi-smart5-defaults/firmwares/01.01.02.01")
        printer.outputs([25.] * 3)
        printer.heater.set_temp(220.)
        self.assertEqual(printer.outputs([25.] * 20), [.5] * 17 + [1.] * 3)
        # Neither a new target nor an output of 0 begins it again.
        printer.heater.set_temp(250.)
        self.assertEqual(printer.outputs([25.] * 3), [1.] * 3)
        self.assertEqual(printer.outputs([260.] * 4 + [100.] * 3), [0.] * 4 + [1.] * 3)
        printer.heater.set_temp(0.)
        self.assertEqual(printer.outputs([100.] * 2), [0.] * 2)
        printer.heater.set_temp(220.)
        self.assertEqual(printer.outputs([100.] * 20), [.5] * 17 + [1.] * 3)

    def test_every_other_heater_starts_at_its_full_power(self) -> None:
        for section, stock in (("extruder", "qidi-max4-defaults/firmwares/01.01.07.01"),
                               ("extruder", "qidi-plus5-defaults/firmwares/01.01.02.01"),
                               ("extruder", "qidi-q2-defaults/firmwares/01.01.03.04"),
                               ("heater_bed", "qidi-max4-defaults/firmwares/01.01.07.01"),
                               ("heater_bed", "qidi-smart5-defaults/firmwares/01.01.02.01")):
            with self.subTest(section=section, stock=stock):
                printer = Printer(section, stock)
                printer.heater.set_temp(70.)
                self.assertEqual(printer.outputs([25.] * 3), [printer.heater.max_power] * 3)


if __name__ == "__main__":
    unittest.main()
