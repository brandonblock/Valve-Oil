"""Valve Oil's Klipper never takes a NaN as a heater target, a heater's output, or a move, and one heaters.py gives each
printer QIDI's soft start.

Every comparison with a NaN is false, so SET_HEATER_TEMPERATURE TARGET=nan passed each range check, the PID's clamp
turned it into full power, and verify_heater's error became a NaN that never reached its limit. The heater then stayed
at full power with nothing left to stop it but the sensor's own maximum.

Infinity compares as a number does, so the limits already hold it, and refusing it could end a print that ran before."""
from __future__ import annotations

import configparser
import math
import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.klipper.test_step_underrun import toolhead
from installer.tests.klipper_fakes import NEVER, Reactor, load_extra, load_heaters

KLIPPY = REPO_ROOT / "klipper/klippy"
STOCK = REPO_ROOT / "installer/stock"
NAN, INF = float("nan"), float("inf")
NOT_FINITE = (NAN, INF, -INF)
# As G-code or a config can write them. 1e999 is past what a float holds, so it reads as infinity.
NAN_TEXT = ("nan", "NaN", "-nan")
INFINITE_TEXT = ("inf", "-inf", "infinity", "1e999", "9" * 400)

gcode = load_source("vo_test_heaters_gcode", KLIPPY / "gcode.py")
configfile = load_source("vo_test_heaters_configfile", KLIPPY / "configfile.py")
heaters, control_mpc = load_heaters("vo_test_heaters_heaters")
verify_heater = load_source("vo_test_heaters_verify", KLIPPY / "extras/verify_heater.py")
gcode_move = load_source("vo_test_heaters_gcode_move", KLIPPY / "extras/gcode_move.py")
extruder = load_source("vo_test_heaters_extruder", KLIPPY / "kinematics/extruder.py",
                       stand_ins={"stepper": types.ModuleType("stepper"), "chelper": types.ModuleType("chelper")})
heater_limits = load_extra("heater_limits", "vo_test_heaters_limits")
bed_mesh = load_source("vo_test_heaters_extras.bed_mesh", KLIPPY / "extras/bed_mesh.py", stand_ins={
    "vo_test_heaters_extras": types.SimpleNamespace(probe=None),
    "vo_test_heaters_extras.probe": types.ModuleType("probe")})
resonance_tester = load_source("vo_test_heaters_extras.resonance_tester", KLIPPY / "extras/resonance_tester.py",
                               stand_ins={
    "chelper": types.ModuleType("chelper"), "vo_klippy": types.ModuleType("vo_klippy"), "toolhead": toolhead,
    "vo_test_heaters_extras": types.SimpleNamespace(shaper_calibrate=None),
    "vo_test_heaters_extras.shaper_calibrate": types.ModuleType("shaper_calibrate")})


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

    def __init__(self, section="extruder", stock="qidi-max4-defaults/firmwares/01.01.07.01", check=None,
                 options=None):
        self.reactor, self.mcu = Reactor(), Mcu()
        self.shutdowns, self.console, self.events = [], [], []
        self.objects = {
            "heater_bed": types.SimpleNamespace(heater_bed_state=2),
            "toolhead": types.SimpleNamespace(get_position=lambda: [0., 0., 0., 0.],
                                              register_lookahead_callback=lambda callback: None),
            "pins": types.SimpleNamespace(setup_pin=lambda kind, pin: self.mcu),
            "gcode": types.SimpleNamespace(register_mux_command=lambda *args, **kwargs: None,
                                           respond_info=self.console.append),
            "configfile": types.SimpleNamespace(runtime_warning=self.console.append),
        }
        stock_config = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(";", "#"))
        stock_config.read(STOCK / stock / "config/printer.cfg", encoding="utf-8")
        self.stepper_z = configfile.ConfigWrapper(self, stock_config, {}, "stepper_z")
        stock_config.read_dict({section: options or {}})
        self.config = configfile.ConfigWrapper(self, stock_config, {}, section)
        self.heater = heaters.Heater(self.config, Sensor())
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


class TargetTest(unittest.TestCase):
    def test_a_command_with_a_nan_is_an_ordinary_error(self) -> None:
        printer = Printer()
        printer.heater.set_temp(200.)
        for text in NAN_TEXT:
            with self.subTest(text=text):
                with self.assertRaisesRegex(gcode.CommandError, "unable to parse"):
                    printer.heater.cmd_SET_HEATER_TEMPERATURE(command(f"SET_HEATER_TEMPERATURE TARGET={text}"))
                with self.assertRaises(gcode.CommandError):
                    command(f"M221 S={text}").get_float("S", 100., above=0.)
                for coord in (f"{text},10", f"10,{text}"):
                    with self.assertRaises(gcode.CommandError):
                        bed_mesh.parse_gcmd_coord(command(f"BED_MESH_CALIBRATE MESH_MIN={coord}"), "MESH_MIN")
        self.assertEqual(printer.heater.target_temp, 200.)
        self.assertFalse(printer.is_shutdown())

    def test_a_resonance_test_along_no_direction_is_an_ordinary_error(self) -> None:
        """Infinity over infinity is a NaN, so an infinite component gives no direction to move in either."""
        for text in NAN_TEXT + INFINITE_TEXT:
            for axis in (f"{text},1", f"1,{text}", f"1,0,{text}"):
                with self.subTest(axis=axis[:12]), self.assertRaisesRegex(gcode.CommandError, "axis direction"):
                    resonance_tester._parse_axis(command("TEST_RESONANCES"), axis)
        self.assertEqual(resonance_tester._parse_axis(command("TEST_RESONANCES"), "0,2").get_dir(), [0., 1., 0.])

    def test_a_command_takes_infinity_within_its_own_limits(self) -> None:
        for text in INFINITE_TEXT:
            value = float(text)
            with self.subTest(text=text[:12]):
                gcmd = command(f"SET_VELOCITY_LIMIT ACCEL={text}")
                self.assertEqual(gcmd.get_float("ACCEL"), value)
                if value > 0.:
                    self.assertEqual(gcmd.get_float("ACCEL", None, above=0.), value)
                else:
                    with self.assertRaisesRegex(gcode.CommandError, "must be above"):
                        gcmd.get_float("ACCEL", None, above=0.)
                with self.assertRaisesRegex(gcode.CommandError, "must"):
                    gcmd.get_float("ACCEL", None, minval=0., below=1.)
                self.assertEqual(bed_mesh.parse_gcmd_coord(command(f"BED_MESH_CALIBRATE MESH_MIN={text},10"),
                                                           "MESH_MIN"), (value, 10.))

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

        for text in NAN_TEXT + INFINITE_TEXT:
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

    def test_code_setting_a_nan_target_is_refused(self) -> None:
        """QIDI's modules and Valve Oil's call set_temp themselves, through the limit when the heater has one."""
        printer = Printer()
        limited = heater_limits.Limit(printer, "extruder", 370., printer.heater.set_temp)
        passed_on = []
        for set_temp in (printer.heater.set_temp, limited,
                         heater_limits.Limit(printer, "extruder", 370., passed_on.append)):
            with self.assertRaises(gcode.CommandError):
                set_temp(NAN)
        self.assertEqual((printer.heater.target_temp, passed_on), (0., []))
        # PID_CALIBRATE moves the target itself.
        printer.heater.alter_target(200.)
        printer.heater.alter_target(NAN)
        self.assertEqual(printer.heater.target_temp, 0.)

    def test_an_infinite_target_meets_the_same_limits_as_any_other(self) -> None:
        printer = Printer()
        limited = heater_limits.Limit(printer, "extruder", 370., printer.heater.set_temp)
        for value in (400., INF):
            limited(200.)
            limited(value)
            self.assertEqual(printer.heater.target_temp, 370.)
        for value in (INF, -INF):
            with self.assertRaisesRegex(gcode.CommandError, "out of range"):
                printer.heater.set_temp(value)
        self.assertEqual(printer.heater.target_temp, 370.)
        printer.heater.alter_target(INF)
        self.assertEqual(printer.heater.target_temp, printer.heater.max_temp)

    def test_the_chambers_bed_request_with_an_infinite_offset_heats_the_bed_to_its_limit(self) -> None:
        """heat_with_heater_bed_tem_add can be inf in printer.cfg, and a print's chamber heat must not fail on it."""
        printer, bed = Printer("heater_generic chamber"), Printer("heater_bed").heater
        printer.pheaters.heaters["heater_bed"] = bed
        bed.set_temp = heater_limits.Limit(printer, "heater_bed", 120., bed.set_temp)
        printer.heater.heat_with_heater_bed, printer.heater.heat_with_heater_bed_tem_add = True, INF
        gcmd = command("SET_HEATER_TEMPERATURE TARGET=60")
        printer.heater.cmd_SET_HEATER_TEMPERATURE(gcmd)
        self.assertEqual((printer.heater.target_temp, bed.target_temp), (60., 120.))


class ControlTest(unittest.TestCase):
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


class VerifyTest(unittest.TestCase):
    def run_check(self, printer, seconds):
        for _ in range(seconds):
            printer.reactor.now += 1.
            if printer.check.check_event(printer.reactor.now) == NEVER:
                return

    def test_a_nan_temperature_or_target_is_a_fault(self) -> None:
        for temp, target in ((NAN, 200.), (200., NAN), (NAN, 0.)):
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


class MoveTest(unittest.TestCase):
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

    def test_a_nan_g1_word_is_an_ordinary_error(self) -> None:
        self.assertEqual(self.g1(X="12", E=".5", F="600"), [([12., 10., 10., .5], 10.)])
        for word in "XYZEF":
            for text in NAN_TEXT:
                with self.subTest(word=word, text=text), self.assertRaises(gcode.CommandError):
                    self.g1(**{"X": "12", "E": ".5", word: text})

    def test_an_infinite_g1_word_goes_on_to_the_same_limits_as_any_other(self) -> None:
        """The toolhead holds the speed to max_velocity, and the kinematics refuse the position unless the move is in
        an excluded part, which drops it."""
        self.assertEqual(self.g1(X="12", F="9" * 400), [([12., 10., 10., 0.], INF)])
        self.assertEqual(self.g1(X="9" * 400, Y="-" + "9" * 400), [([INF, -INF, 10., 0.], 25.)])

    def test_a_nan_move_never_reaches_the_lookahead(self) -> None:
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


class ChamberZLimitTest(unittest.TestCase):
    """The Q2's bed blocks the chamber heater's outlet below Z 230 (z_max_limit), so its chamber heater turns off
    there. A Z home starts from a position Klipper makes up, 1.5 times the axis away from the bed, which read as a low
    bed and turned the chamber off at each Z home of a print start (issue #898)."""
    Q2 = "qidi-q2-defaults/firmwares/01.01.03.04"

    def chamber_target(self, z, stock=Q2):
        printer = Printer("heater_generic chamber", stock)
        z_max = printer.stepper_z.getfloat("position_max")
        printer.objects["toolhead"] = types.SimpleNamespace(
            get_position=lambda: [130., 130., z(z_max), 0.],
            get_kinematics=lambda: types.SimpleNamespace(axes_max=gcode.Coord((275., 295., z_max))))
        printer.heater.set_temp(55.)
        printer.read(40.)
        return printer.heater.target_temp

    def test_a_low_bed_turns_the_q2s_chamber_off(self) -> None:
        for z, target in ((0., 55.), (217., 55.), (230., 55.), (230.1, 0.), (265., 0.)):
            with self.subTest(z=z):
                self.assertEqual(self.chamber_target(lambda z_max: z), target)

    def test_a_z_homes_made_up_start_leaves_the_chamber_on(self) -> None:
        for stock in (self.Q2, "qidi-max4-defaults/firmwares/01.01.07.01", "qidi-plus5-defaults/firmwares/01.01.02.01"):
            with self.subTest(stock=stock):
                self.assertEqual(self.chamber_target(lambda z_max: 1.5 * z_max, stock), 55.)


if __name__ == "__main__":
    unittest.main()
