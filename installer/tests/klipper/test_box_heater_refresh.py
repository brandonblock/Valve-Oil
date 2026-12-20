from __future__ import annotations

import unittest

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.klipper_fakes import NEVER, Reactor, load_extra


box_heater_refresh = load_extra("box_heater_refresh", "extras.vo_box_heater_refresh")
# Valve Oil's Klipper's heaters: QIDI's heater and PID control on upstream Klipper 0.14.
klippy_heaters = load_source("vo_test_klippy_heaters", REPO_ROOT / "klipper/klippy/extras/heaters.py")


class Pwm:
    """Klipper's MCU_pwm keeps its cycle time and limit until the MCU is configured. Valve Oil's Klipper gives
    every heater upstream's 3 s limit."""

    def __init__(self):
        self.cycle_time = 0.1
        self.max_duration = 3.0

    def setup_cycle_time(self, cycle_time, hardware_pwm=False):
        self.cycle_time = cycle_time

    def setup_max_duration(self, max_duration):
        self.max_duration = max_duration


class Heater:
    def __init__(self, pwm_delay=0.8):
        self.mcu_pwm = Pwm()
        self.pwm_delay = pwm_delay


class Heaters:
    def __init__(self, heaters):
        self.heaters = heaters


class SaveVariables:
    def __init__(self, variables):
        self.allVariables = variables


class Printer:
    def __init__(self, objects):
        self.objects = objects
        self.handlers = {}

    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def send_event(self, event):
        for callback in self.handlers.get(event, []):
            callback()


class Config:
    def __init__(self, printer):
        self.printer = printer

    def get_printer(self):
        return self.printer


def configure_mcus(variables, *, box_pwm_delay=0.8):
    """Starts Klippy up to MCU configuration and returns each heater's MCU pin."""
    heaters = {
        "heater_bed": Heater(),
        "chamber": Heater(),
        "heater_box1": Heater(box_pwm_delay),
        "heater_box2": Heater(box_pwm_delay),
    }
    objects = {"heaters": Heaters(heaters)}
    if variables is not None:
        objects["save_variables"] = SaveVariables(variables)
    printer = Printer(objects)
    box_heater_refresh.load_config(Config(printer))
    printer.send_event("klippy:mcu_identify")
    return {name: heater.mcu_pwm for name, heater in heaters.items()}


def mcu_cycle_times(variables, *, box_pwm_delay=0.8):
    return {name: pwm.cycle_time for name, pwm in configure_mcus(variables, box_pwm_delay=box_pwm_delay).items()}


class BoxHeaterLimitTests(unittest.TestCase):
    def test_box_heaters_get_qidis_five_second_limit(self):
        for variables in (None, {"vo_box_heater_pwm_cycle_time": 0.02}):
            with self.subTest(variables=variables):
                limits = {name: pwm.max_duration for name, pwm in configure_mcus(variables).items()}
                self.assertEqual(limits, {"heater_bed": 3.0, "chamber": 3.0, "heater_box1": 5.0, "heater_box2": 5.0})

    def test_unexpected_heater_layout_is_left_alone(self):
        heater = Heater()
        heater.mcu_pwm = object()
        printer = Printer({"heaters": Heaters({"heater_box1": heater})})
        box_heater_refresh.load_config(Config(printer))
        with self.assertLogs(level="WARNING"):
            printer.send_event("klippy:mcu_identify")


class BoxHeaterCycleTimeTests(unittest.TestCase):
    def test_saved_cycle_time_reaches_only_box_heaters(self):
        for value in (0.0167, "0.02", 0.01, 0.1):
            with self.subTest(value=value):
                times = mcu_cycle_times({"vo_box_heater_pwm_cycle_time": value})
                self.assertEqual(times["heater_box1"], float(value))
                self.assertEqual(times["heater_box2"], float(value))
                self.assertEqual(times["heater_bed"], 0.1)
                self.assertEqual(times["chamber"], 0.1)

    def test_box_heaters_keep_stock_cycle_time_without_a_usable_setting(self):
        for variables in (None, {}, {"vo_box_heater_pwm_cycle_time": 0.005},
                          {"vo_box_heater_pwm_cycle_time": 0.5},
                          {"vo_box_heater_pwm_cycle_time": 0},
                          {"vo_box_heater_pwm_cycle_time": True},
                          {"vo_box_heater_pwm_cycle_time": "fast"},
                          {"vo_box_heater_pwm_cycle_time": float("nan")}):
            with self.subTest(variables=variables):
                times = mcu_cycle_times(variables)
                self.assertEqual(set(times.values()), {0.1})

    def test_cycle_time_stays_within_the_sensor_report_time(self):
        times = mcu_cycle_times({"vo_box_heater_pwm_cycle_time": 0.05}, box_pwm_delay=0.02)
        self.assertEqual(times["heater_box1"], 0.1)


# A Box heater as config/box.cfg's box_config builds it.
BOX_HEATER = {"pid_Kp": 63.418, "pid_Ki": 1.342, "pid_Kd": 749.125, "min_temp": -100., "max_temp": 100.,
              "target_max_temp": 90.}
# How far the Box MCU's print time is ahead of the host's clock.
PRINT_OFFSET = 1000.
ROOM = 25.
STEP = 0.05


class BoxMcu:
    def estimated_print_time(self, eventtime):
        return eventtime + PRINT_OFFSET


class BoxPin:
    """The Box heater's MCU pin: each output Klipper sends, as (print time, value)."""

    def __init__(self):
        self.mcu = BoxMcu()
        self.sent = []

    def get_mcu(self):
        return self.mcu

    def setup_cycle_time(self, cycle_time, hardware_pwm=False):
        pass

    def setup_max_duration(self, max_duration):
        self.max_duration = max_duration

    def set_pwm(self, print_time, value):
        self.sent.append((print_time, value))

    def value_at(self, print_time):
        value = 0.
        for when, sent in self.sent:
            if when <= print_time:
                value = sent
        return value


class Aht20:
    """QIDI's AHT20_F (aht20_f.so, compiled) as far as Valve Oil reaches it: a reactor timer, sample_timer, that
    reads the Box air and hands the reading to the heater. The Box's serial history shows a read about every 0.75 s
    (openspec/observations/qidi-box/link-failures.md). fail makes a read raise, as one does once a Box running the
    shutdown-fix firmware refuses I2C reads."""

    REPORT_TIME = .75

    def __init__(self, box):
        self.box = box
        self.reads = []
        self.fail = False
        self.sample_timer = box.reactor.register_timer(self._sample, box.reactor.NOW)

    def setup_minmax(self, min_temp, max_temp):
        pass

    def setup_callback(self, callback):
        self.callback = callback

    def get_report_time_delta(self):
        return self.REPORT_TIME

    def _sample(self, eventtime):
        if self.fail:
            raise RuntimeError("i2c read refused")
        self.reads.append(eventtime)
        self.callback(eventtime + PRINT_OFFSET, self.box.air)
        return eventtime + self.REPORT_TIME


class BoxHeaterConfig:
    def __init__(self, printer):
        self.printer = printer

    def get_printer(self):
        return self.printer

    def get_name(self):
        return "heater_generic heater_box1"

    def get(self, key, default=None):
        return "mcu_box1:PA3"

    def getfloat(self, key, default=None, **limits):
        return BOX_HEATER.get(key, default)

    def getboolean(self, key, default=None):
        return default

    def getchoice(self, key, choices):
        return choices["pid"]


class Ntc:
    """One of the Box heating plate's NTC sensors, a Klipper temperature_sensor, as far as Valve Oil reads it."""

    def __init__(self, temperature=ROOM):
        self.temperature = temperature

    def get_status(self, eventtime):
        return {"temperature": round(self.temperature, 2)}


class BoxPrinter:
    """Klipper with one Box: Valve Oil's Klipper's heater on the Box's AHT20, its MCU pin, and air that the heater
    warms and the room cools. Full power holds the air 60 C above the room. With plate_gain, the heating plate
    settles at the air plus plate_gain times the output, and its two NTCs follow the plate, the second a few degrees
    cooler, so they keep rising for a while after the output drops. On the Box measured on 2026-12-19 the plate read
    about 48 C above the air at full power."""

    PLATE_TIME = 60.
    NTC_TIME = 30.

    def __init__(self, *, refresh=True, plate_gain=None):
        self.reactor = Reactor()
        self.shutdown = False
        self.air = ROOM
        self.pin = BoxPin()
        self.handlers = {}
        self.objects = {"pins": self, "gcode": self, "toolhead": self}
        self.plate_gain = plate_gain
        self.ntcs = []
        self.plate = ROOM
        if plate_gain is not None:
            self.ntcs = [Ntc(), Ntc()]
            self.objects["temperature_sensor heater_temp_a_box1"] = self.ntcs[0]
            self.objects["temperature_sensor heater_temp_b_box1"] = self.ntcs[1]
        self.sensor = Aht20(self)
        self.heater = klippy_heaters.Heater(BoxHeaterConfig(self), self.sensor)
        # Klipper's MCU stats each second let heaters heat while its main loop runs.
        self.heater.verify_mainthread_time = NEVER
        self.objects["heaters"] = Heaters({"heater_box1": self.heater})
        self.refresh = None
        if refresh:
            self.refresh = box_heater_refresh.load_config(Config(self))
            self.objects["vo_box_heater_refresh"] = self.refresh
            for event in ("klippy:mcu_identify", "klippy:connect", "klippy:ready"):
                for callback in self.handlers.get(event, []):
                    callback()

    # Klipper's printer, pins, G-code and toolhead, as far as the heater uses them.
    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return {}

    def is_shutdown(self):
        return self.shutdown

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def load_object(self, config, name):
        return None

    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)

    def setup_pin(self, kind, pin):
        return self.pin

    def register_mux_command(self, *args, **kwargs):
        pass

    def get_position(self):
        return [0., 0., 0., 0.]

    def run(self, seconds):
        """Runs the timers that come due and warms or cools the air, in steps of at most STEP."""
        reactor = self.reactor
        end = reactor.now + seconds
        while True:
            for timer in sorted(reactor.timers, key=lambda timer: timer.waketime):
                if timer.waketime <= reactor.now:
                    timer.waketime = NEVER
                    timer.waketime = timer.callback(reactor.now)
            if reactor.now >= end:
                return
            due = min([timer.waketime for timer in reactor.timers] + [reactor.now + STEP, end])
            power = self.pin.value_at(reactor.now + PRINT_OFFSET)
            self.air += (60. * power - (self.air - ROOM)) / 600. * (due - reactor.now)
            if self.plate_gain is not None:
                settled = self.air + self.plate_gain * power
                self.plate += (settled - self.plate) / self.PLATE_TIME * (due - reactor.now)
                for offset, ntc in zip((0., -3.), self.ntcs):
                    ntc.temperature += (self.plate + offset - ntc.temperature) / self.NTC_TIME * (due - reactor.now)
            reactor.now = due

    def reads_since(self, start):
        return [read for read in self.sensor.reads if read >= start]

    def temperature(self):
        return self.heater.get_temp(self.reactor.now)[0]


def gaps(times):
    return [round(later - earlier, 2) for earlier, later in zip(times, times[1:])]


class BoxSensorReadTests(unittest.TestCase):
    """Each AHT20 read costs Klipper's main loop about 7 ms on the Max 4, so an off Box heater reads every 10 s."""

    def test_an_off_box_heater_reads_its_sensor_every_ten_seconds(self):
        printer = BoxPrinter()
        printer.run(60.)
        self.assertEqual(set(gaps(printer.sensor.reads)), {10.})
        self.assertEqual(printer.pin.sent, [])

    def test_a_target_reads_the_sensor_at_once_and_then_at_qidis_rate(self):
        """Heating can't wait out a 10 s gap: the heater's control and its checks need QIDI's rate."""
        printer = BoxPrinter()
        printer.run(24.)
        start = printer.reactor.now
        printer.heater.set_temp(50.)
        printer.run(5.)
        reads = printer.reads_since(start)
        self.assertLess(reads[0] - start, STEP + 1e-9)
        self.assertEqual(set(gaps(reads)), {.75})
        self.assertEqual(printer.pin.sent[0][1], 1.)

    def test_the_heater_keeps_qidis_rate_until_its_output_is_off(self):
        """After its target drops to 0, a heater still holds its output until the next read sends 0, and its MCU
        shuts the Box down if a held output gets no update within its limit."""
        for target, settle in ((50., 60.), (26., 1800.)):
            with self.subTest(target=target):
                # Near 26 C the output is low enough that Klipper holds it rather than send 0 until a resend is due.
                printer = BoxPrinter()
                printer.heater.set_temp(target)
                printer.run(settle)
                sent = len(printer.pin.sent)
                while len(printer.pin.sent) == sent:
                    printer.run(STEP)
                self.assertGreater(printer.heater.last_pwm_value, 0.)
                start = printer.reactor.now
                printer.heater.set_temp(0.)
                printer.run(40.)
                off = printer.pin.sent[-1][0] - PRINT_OFFSET - printer.sensor.REPORT_TIME
                self.assertEqual(printer.pin.sent[-1][1], 0.)
                self.assertLess(off - start, 2.)
                reads = printer.reads_since(start)
                held = [read for read in reads if read <= off]
                self.assertEqual(len(held), 2 if target == 26. else 1)
                self.assertEqual(set(gaps(held)), {.75} if len(held) > 1 else set())
                self.assertEqual(set(gaps([read for read in reads if read >= off])), {10.})
                self.assert_held_outputs_are_refreshed(printer)

    def test_the_box_temperature_holds_between_reads_while_off(self):
        """Klipper reads a heater as 0 C 7 s after its last reading. QIDI's Box fans and vo_box_circulation read
        it each second to run the fans while the Box air is warm."""
        printer = BoxPrinter()
        printer.air = 40.
        printer.run(29.9)
        self.assertGreater(printer.reactor.now - printer.sensor.reads[-1], 9.)
        self.assertAlmostEqual(printer.temperature(), 40., delta=.5)
        self.assertAlmostEqual(printer.heater.get_status(printer.reactor.now)["temperature"], 40., delta=.5)

    def test_a_box_heater_that_stops_reading_still_reads_0(self):
        """A lost sensor still reads 0 C, 10 s later than Klipper alone would."""
        printer = BoxPrinter()
        printer.air = 40.
        printer.run(1.)
        printer.reactor.timers.remove(printer.sensor.sample_timer)
        printer.run(17.5)
        self.assertEqual(printer.temperature(), 0.)

    def test_heating_from_off_starts_as_at_qidis_rate(self):
        """The first read after a 10 s gap hands the PID a 10 s time step. Its derivative is the slope over the gap,
        and its integral takes 10 s of the new error. With the air a few degrees below the target the output is full
        and Klipper keeps none of that integral. Closer, the integral starts up to 10 s of heating ahead, and here the
        Box overshoots at most 0.2 C more than at QIDI's rate (0.18 C from 3 C below a 30 C target)."""
        for room_offset, target in ((0., 50.), (23., 50.), (2., 30.), (5., 30.)):
            with self.subTest(target=target, air=ROOM + room_offset):
                traces = []
                for refresh in (False, True):
                    printer = BoxPrinter(refresh=refresh)
                    printer.air = ROOM + room_offset
                    # 9.9 s after the last of the slower reads.
                    printer.run(39.9)
                    start = len(printer.pin.sent)
                    printer.heater.set_temp(target)
                    peak = 0.
                    for _ in range(3600):
                        printer.run(1.)
                        peak = max(peak, printer.air)
                    traces.append((peak, printer.pin.sent[start][1], printer.air))
                    self.assert_held_outputs_are_refreshed(printer)
                (stock_peak, stock_first, stock_end), (peak, first, end) = traces
                self.assertAlmostEqual(first, stock_first, delta=.2)
                self.assertLess(peak - stock_peak, .2)
                self.assertAlmostEqual(end, stock_end, delta=.1)

    def test_shutdown_stops_reading_a_refusing_sensor(self):
        printer = BoxPrinter()
        printer.run(15.)
        printer.shutdown = True
        printer.sensor.fail = True
        with self.assertLogs(level="INFO"):
            printer.run(30.)
        self.assertEqual(printer.sensor.sample_timer.waketime, NEVER)
        printer.heater.set_temp(50.)
        self.assertEqual(printer.sensor.sample_timer.waketime, NEVER)

    def test_a_failed_read_before_shutdown_raises(self):
        printer = BoxPrinter()
        printer.run(1.)
        printer.sensor.fail = True
        with self.assertRaises(RuntimeError):
            printer.run(30.)

    def assert_held_outputs_are_refreshed(self, printer):
        for (when, value), (later, _) in zip(printer.pin.sent, printer.pin.sent[1:]):
            if value:
                self.assertLess(later - when, box_heater_refresh.BOX_HEAT_TIME)


class BoxPlateLimitTests(unittest.TestCase):
    """The Box heater runs on the air, and its plate's NTCs shut the printer down at 130 C. Heating to 65 C takes the
    plate near that limit (2026-12-19: 92.7 C heating to 45 C, about 48 C above the air), so the plate's temperature
    holds the heater back from 110 C, to nothing at 120 C."""

    def heat(self, printer, target, seconds):
        printer.heater.set_temp(target)
        hottest = 0.
        for _ in range(int(seconds)):
            printer.run(1.)
            hottest = max([hottest] + [ntc.temperature for ntc in printer.ntcs])
        return hottest

    def test_a_cool_plate_changes_nothing(self):
        """Heating to 45 C with the measured plate never reaches 110 C, and the heater sends what it would without
        the plate's sensors."""
        sent = []
        for gain in (None, 48.):
            printer = BoxPrinter(plate_gain=gain)
            printer.run(30.)
            hottest = self.heat(printer, 45., 3600)
            sent.append(printer.pin.sent)
        self.assertLess(hottest, box_heater_refresh.NTC_SOFT)
        self.assertEqual(sent[0], sent[1])
        self.assertEqual(printer.objects["vo_box_heater_refresh"].printer_warnings(), [])

    def test_the_hotter_ntc_holds_the_output_back(self):
        """Full power up to 110 C, half at 115 C, nothing from 120 C, and full again once the plate cools."""
        printer = BoxPrinter(plate_gain=48.)
        printer.plate_gain = None  # the plate holds the temperatures set here
        printer.heater.set_temp(65.)
        for plate, most in ((100., 1.), (110., 1.), (115., .5), (120., 0.), (130., 0.), (105., 1.)):
            with self.subTest(plate=plate):
                printer.ntcs[0].temperature, printer.ntcs[1].temperature = plate - 20., plate
                printer.run(3.)
                self.assertAlmostEqual(printer.pin.value_at(printer.reactor.now + PRINT_OFFSET), most, places=6)

    def test_a_held_heater_warns_until_a_minute_after(self):
        printer = BoxPrinter(plate_gain=48.)
        refresh = printer.refresh
        printer.heater.set_temp(65.)
        printer.ntcs[0].temperature = box_heater_refresh.NTC_SOFT
        printer.plate_gain = None
        printer.run(5.)
        self.assertEqual(refresh.printer_warnings(), [])
        printer.ntcs[0].temperature = 115.
        printer.run(5.)
        warnings = refresh.printer_warnings()
        self.assertEqual([w["id"] for w in warnings], ["box_heater_held_box1"])
        self.assertIn("115 °C", warnings[0]["message"])
        printer.ntcs[0].temperature = 90.
        printer.run(30.)
        self.assertEqual(len(refresh.printer_warnings()), 1)
        printer.run(40.)
        self.assertEqual(refresh.printer_warnings(), [])

    def test_a_hot_running_plate_stays_below_the_shutdown_limit(self):
        """A Box whose plate runs 75 C above the air, as with its fan stalled, passes 130 C heating to 65 C without
        the limit, and stays below 120 C with it."""
        hottest = {}
        for refresh in (False, True):
            printer = BoxPrinter(refresh=refresh, plate_gain=75.)
            printer.run(30.)
            hottest[refresh] = self.heat(printer, 65., 7200)
        self.assertGreater(hottest[False], 130.)
        self.assertLess(hottest[True], box_heater_refresh.NTC_HARD)


if __name__ == "__main__":
    unittest.main()
