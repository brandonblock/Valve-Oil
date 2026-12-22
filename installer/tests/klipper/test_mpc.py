"""Valve Oil's Klipper runs the nozzle on a model of the hotend (control_mpc.py) once MPC_CALIBRATE has measured it.

The hotend here is a heater block, metal around it that warms behind it and that the filament cools, and a sensor
that trails the block, cooled by the air and the part fan. Its values fit the Smart 5's heat-up to 210 C and the on and off swings after
it to 0.4 C and 0.1 C. With QIDI's PID it overshoots 210 C by 1.6 C, and the printer by 1.5 C."""
from __future__ import annotations

import configparser
import math
import random
import types
import unittest

from installer.runtime.saved_calibration import MPC_OPTIONS
from installer.tests.helpers import load_source
from installer.tests.klipper.test_heaters import KLIPPY, NAN, Printer, configfile, control_mpc, heaters
from installer.tests.klipper_fakes import CommandError

mpc_calibrate = load_source("vo_test_mpc_extras.mpc_calibrate", KLIPPY / "extras/mpc_calibrate.py", stand_ins={
    "vo_test_mpc_extras": types.SimpleNamespace(control_mpc=control_mpc),
    "vo_test_mpc_extras.control_mpc": control_mpc})
SMART5 = "qidi-smart5-defaults/firmwares/01.01.02.01"
FILAMENT_AREA = math.pi * .875 ** 2
SAVED = {"control": "mpc", "heater_power": "50.0", "heater_power_drop": "0.00245", "block_heat_capacity": "5.15",
         "metal_heat_capacity": "5.81", "metal_transfer": "1.27", "sensor_responsiveness": "1.38",
         "ambient_transfer": "0.09", "fan_ambient_transfer": "0.09, 0.1035, 0.117"}


class Hotend(Printer):
    POWER, DROP, CAPACITY, RESPONSE, TRANSFER, FAN_TRANSFER = 50., .00245, 5.15, 1.38, .09, .027
    METAL_CAPACITY, METAL_TRANSFER = 5.81, 1.27

    def __init__(self, options=None, stock=SMART5, stray=0.):
        super().__init__(stock=stock, options=options)
        self.warm(25.)
        self.fan, self.flow, self.stray = 0., (lambda t: 0.), stray
        self.fed, self.warm_since, self.random = [(100., 0.)], self.reactor.now, random.Random(1)
        self.pheaters.abort_epoch, self.saved = 0, {}
        self.objects["toolhead"].get_last_move_time = lambda: 0.
        self.objects["extruder"] = types.SimpleNamespace(filament_area=FILAMENT_AREA, find_past_position=self.position)
        self.objects[control_mpc.PART_FAN] = types.SimpleNamespace(
            fan=types.SimpleNamespace(set_speed=lambda speed: setattr(self, "fan", speed)),
            get_status=lambda eventtime: {"speed": self.fan})
        self.objects["configfile"].set = self.save
        self.reactor.on_pause = self.pause
        self.log = []

    def warm(self, temp):
        self.block = self.metal = self.wall = self.sensor = temp

    def save(self, section, option, value):
        assert section == "extruder", section
        self.saved[option] = value

    def position(self, time):
        """The extruder's position from its queued steps, which reach past now."""
        while self.fed[-1][0] <= time:
            last, position = self.fed[-1]
            self.fed.append((last + .05, position + self.flow(last) * .05 / FILAMENT_AREA))
        return self.fed[max(0, min(len(self.fed) - 1, round((time - 100.) / .05)))][1]

    def tick(self):
        """0.3 s of the hotend, then a reading. An output applies one report time after its reading."""
        time = self.reactor.now
        duty = next((value for sent, value in reversed(self.mcu.sent) if sent <= time + .01), 0.)
        for _ in range(30):
            transfer = self.TRANSFER + self.FAN_TRANSFER * self.fan
            filament = (self.metal - 25.) * self.flow(time) * control_mpc.FILAMENT_HEAT
            power = self.POWER * math.exp(-self.DROP * (self.block - 200.))
            metal = (self.block - self.metal) * self.METAL_TRANSFER
            self.block += (duty * power - (self.block - 25.) * transfer - metal) * .01 / self.CAPACITY
            self.metal += (metal - filament) * .01 / self.METAL_CAPACITY
            gain = 1. - math.exp(-self.RESPONSE * .01)
            self.wall += (self.block - self.wall) * gain
            self.sensor += (self.wall - self.sensor) * gain
            time += .01
        temp = self.sensor + self.random.gauss(0., .1)
        if self.random.random() < self.stray:
            temp += self.random.choice((-4., 4.))
        self.read(math.floor(temp * 4. + .5) / 4.)
        while self.reactor.callbacks:
            self.reactor.callbacks.pop(0)(self.reactor.now)
        self.log.append((self.sensor - self.heater.target_temp, self.heater.last_pwm_value))

    def run(self, seconds, target=None):
        if target is not None:
            self.heater.set_temp(target)
        start = len(self.log)
        for _ in range(round(seconds / .3)):
            self.tick()
        return self.log[start:]

    def pause(self, waketime):
        # Short waits add up to the next reading
        self.waited = getattr(self, "waited", 0.) + max(.001, waketime - self.reactor.now)
        while self.waited >= .3:
            self.waited -= .3
            self.tick()

    def calibrate(self, **params):
        self.tick()

        def number(name, default=None, **limits):
            value = params.get(name, default)
            if value < limits["minval"] or value > limits["maxval"]:
                raise CommandError(name)
            return value
        command = types.SimpleNamespace(get=lambda name: "extruder", get_float=number, get_int=number,
                                        respond_info=self.console.append, error=CommandError)
        # As Klipper loads it: a config section of its own name, which printer.cfg doesn't have, and the commands
        # once every heater is there
        commands, handlers = {}, {}
        self.objects["gcode"].register_mux_command = (
            lambda name, key, value, function, desc=None: commands.__setitem__((name, key, value), function))
        self.register_event_handler = handlers.__setitem__
        self.pheaters.get_all_heaters = lambda: ["heater_bed", "extruder"]
        self.pheaters.heaters["heater_bed"] = types.SimpleNamespace(is_hotend=False)
        mpc_calibrate.load_config(configfile.ConfigWrapper(self, configparser.RawConfigParser(), {}, "mpc_calibrate"))
        handlers["klippy:connect"]()
        assert list(commands) == [("MPC_CALIBRATE", "HEATER", "extruder")], commands
        commands["MPC_CALIBRATE", "HEATER", "extruder"](command)


def swing(log):
    return max(abs(error) for error, _ in log)


class ControlTest(unittest.TestCase):
    def test_flow_and_fan_changes_move_the_nozzle_less_than_with_pid(self) -> None:
        swings = {}
        for name, options in (("pid", None), ("mpc", SAVED)):
            hotend = Hotend(options)
            hotend.run(240., 220.)
            start = hotend.reactor.now
            hotend.flow = lambda t, start=start: 22. if t >= start and int((t - start) / 20.) % 2 == 0 else 3.
            hotend.fed = hotend.fed[:1]
            flow = swing(hotend.run(200.))
            hotend.flow = lambda t: 0.
            hotend.run(60.)
            hotend.fan = 1.
            swings[name] = (flow, swing(hotend.run(60.)))
        self.assertLess(swings["mpc"][0], .9)
        self.assertLess(swings["mpc"][0], swings["pid"][0])
        self.assertLess(swings["mpc"][1], swings["pid"][1])

    def test_a_heat_up_and_a_step_up_barely_overshoot(self) -> None:
        hotend = Hotend(SAVED)
        self.assertLess(max(error for error, _ in hotend.run(120., 220.)), 1.)
        self.assertLess(max(error for error, _ in hotend.run(60., 250.)), 1.)

    def test_a_stray_reading_does_not_swing_the_heater(self) -> None:
        # The Smart 5's thermistor reads up to 5 C off about once in 70 readings, which PID answers with 0 or full power.
        ranges = {}
        for name, options in (("pid", None), ("mpc", SAVED)):
            hotend = Hotend(options, stock=SMART5, stray=.014)
            hotend.run(240., 220.)
            powers = [power for _, power in hotend.run(300.)]
            ranges[name] = max(powers) - min(powers)
        self.assertGreater(ranges["pid"], .7)
        self.assertLess(ranges["mpc"], .7)

    def test_a_different_heater_power_still_holds_the_target(self) -> None:
        for power in (40., 65.):
            with self.subTest(power=power):
                hotend = Hotend(SAVED)
                hotend.POWER = power
                hotend.run(300., 220.)
                self.assertLess(swing(hotend.run(120.)), 1.)

    def test_the_heater_is_off_without_a_target_or_with_a_nan(self) -> None:
        hotend = Hotend(SAVED)
        hotend.run(30., 220.)
        self.assertEqual({power for _, power in hotend.run(3., 0.)[1:]}, {0.})
        hotend.run(30., 220.)
        hotend.heater.target_temp = NAN
        hotend.tick()
        self.assertEqual(hotend.heater.last_pwm_value, 0.)

    def test_the_model_starts_over_after_a_gap_in_the_readings(self) -> None:
        hotend = Hotend(SAVED)
        hotend.run(120., 220.)
        hotend.reactor.now += 30.
        hotend.read(150.)
        control = hotend.heater.control
        self.assertEqual((control.block_temp, control.metal_temp, control.wall_temp, control.sensor_temp), (150.,) * 4)

    def test_the_smart_5_keeps_its_soft_start(self) -> None:
        hotend = Hotend(SAVED, stock=SMART5)
        hotend.run(3.)
        powers = [power for _, power in hotend.run(9., 220.)]
        self.assertEqual((max(powers[:16]), powers[-1]), (.5, 1.))


class ConfigTest(unittest.TestCase):
    def test_pid_runs_the_nozzle_until_the_model_is_complete(self) -> None:
        for option in control_mpc.OPTIONS:
            with self.subTest(missing=option):
                hotend = Hotend({name: value for name, value in SAVED.items() if name != option})
                self.assertIsInstance(hotend.heater.control, heaters.ControlPID)
                self.assertEqual(hotend.console, ["The nozzle runs on PID until MPC_CALIBRATE has measured it"])

    def test_a_saved_model_stays_valid_config_with_pid_in_use(self) -> None:
        # Klipper refuses to start on an option nothing reads, and PID_CALIBRATE leaves the model in the section.
        hotend = Hotend({**SAVED, "control": "pid"})
        self.assertIsInstance(hotend.heater.control, heaters.ControlPID)
        read = {option for section, option in hotend.config.access_tracking if section == "extruder"}
        self.assertLessEqual(set(SAVED) | {"pid_kp", "pid_ki", "pid_kd"}, read)
        read = Hotend(SAVED).config.access_tracking
        self.assertLessEqual({("extruder", name) for name in ("pid_kp", "pid_ki", "pid_kd")}, set(read))

    def test_an_uninstall_removes_every_option(self) -> None:
        # QIDI's Klipper doesn't start on an option it doesn't know.
        hotend = Hotend()
        hotend.calibrate()
        self.assertEqual(set(MPC_OPTIONS), set(hotend.saved) - {"control"})
        self.assertLessEqual(set(control_mpc.OPTIONS), set(MPC_OPTIONS))

    def test_only_the_hotend_takes_mpc(self) -> None:
        for section in ("heater_bed", "heater_generic chamber"):
            with self.subTest(section=section), self.assertRaises(configfile.error):
                Printer(section, options={"control": "mpc"})


class CalibrateTest(unittest.TestCase):
    def test_it_measures_the_hotend_and_saves_it(self) -> None:
        for stray in (0., .014):
            with self.subTest(stray=stray):
                hotend = Hotend(stray=stray)
                hotend.warm(140.)
                hotend.fan = .4
                control = hotend.heater.control
                hotend.calibrate()
                saved = hotend.saved
                self.assertEqual((saved["control"], saved["heater_power"]), ("mpc", "50.0"))
                self.assertAlmostEqual(float(saved["block_heat_capacity"]), hotend.CAPACITY, delta=.8)
                self.assertAlmostEqual(float(saved["sensor_responsiveness"]), hotend.RESPONSE, delta=.15)
                for value, expected in zip(saved["fan_ambient_transfer"].split(","), (.09, .1035, .117), strict=True):
                    self.assertAlmostEqual(float(value), expected, delta=.005)
                self.assertIs(hotend.heater.control, control)
                self.assertEqual((hotend.heater.target_temp, hotend.fan), (0., .4))
                running = Hotend(saved)
                self.assertLess(max(error for error, _ in running.run(120., 220.)), 1.)
                self.assertLess(swing(running.run(120.)), .5)

    def test_the_heaters_power_comes_from_its_section(self) -> None:
        hotend = Hotend({"heater_power": "60"})
        hotend.calibrate()
        self.assertEqual(hotend.saved["heater_power"], "60.0")
        self.assertAlmostEqual(float(hotend.saved["block_heat_capacity"]), hotend.CAPACITY * 1.2, delta=1.)

    def test_it_measures_other_hotends(self) -> None:
        for case, values in (("no metal around the block", {"CAPACITY": 11., "METAL_TRANSFER": 0., "DROP": .0014}),
                             ("heavy and slow", {"CAPACITY": 8., "METAL_CAPACITY": 8., "RESPONSE": .9}),
                             ("a heater that weakens more", {"DROP": .0045}),
                             ("much metal around the block", {"METAL_CAPACITY": 12., "METAL_TRANSFER": .8})):
            with self.subTest(case):
                hotend = Hotend()
                vars(hotend).update(values)
                hotend.calibrate(TARGET=220.)
                running = Hotend(hotend.saved)
                vars(running).update(values)
                self.assertLess(max(error for error, _ in running.run(120., 220.)), 1.5)
                self.assertLess(swing(running.run(120.)), 1.)

    def test_it_takes_minutes_and_not_a_long_cool_down(self) -> None:
        for temp, seconds in ((25., 200.), (210., 300.)):
            with self.subTest(temp=temp):
                hotend = Hotend()
                hotend.warm(temp)
                start = hotend.reactor.now
                hotend.calibrate()
                self.assertLess(hotend.reactor.now - start, seconds)
                running = Hotend(hotend.saved)
                self.assertLess(max(error for error, _ in running.run(120., 220.)), 1.)

    def test_stopping_it_turns_the_heater_off_and_saves_nothing(self) -> None:
        hotend = Hotend()
        control = hotend.heater.control
        hotend.console = types.SimpleNamespace(append=lambda message: "heating to" in message and setattr(
            hotend.pheaters, "abort_epoch", 1))
        with self.assertRaisesRegex(CommandError.__mro__[1], "stopped"):
            hotend.calibrate()
        self.assertEqual((hotend.heater.target_temp, hotend.saved), (0., {}))
        self.assertIs(hotend.heater.control, control)

    def test_temperatures_it_cannot_match_are_not_saved(self) -> None:
        # Its heat goes into far more metal than a hotend has.
        hotend = Hotend()
        hotend.METAL_CAPACITY, hotend.METAL_TRANSFER = 60., .3
        with self.assertRaisesRegex(CommandError, "nothing was saved"):
            hotend.calibrate(TARGET=220.)
        self.assertEqual(hotend.saved, {})
        self.assertIsInstance(hotend.heater.control, heaters.ControlPID)

    def test_the_target_leaves_room_below_the_maximum(self) -> None:
        for target in (100., 350.):
            with self.subTest(target=target), self.assertRaises(CommandError):
                Hotend().calibrate(TARGET=target)


if __name__ == "__main__":
    unittest.main()
