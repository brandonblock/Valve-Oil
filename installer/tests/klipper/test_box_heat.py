"""vo_box_heat: QIDI's Box drying commands as Box heat that turns off after a time."""
from __future__ import annotations

import time
import types
import unittest

from installer.tests.klipper.test_box_slots import Config, GCode, Printer
from installer.tests.klipper_fakes import NEVER, CommandError, load_extra

HOUR = 3600.


class Heater:
    """Klipper's Heater: the target, with its range check."""

    def __init__(self, max_temp=100.):
        self.target, self.max_temp = 0., max_temp

    def set_temp(self, degrees):
        if degrees and degrees > self.max_temp:
            raise CommandError("Requested temperature (%.1f) out of range" % degrees)
        self.target = degrees

    def get_temp(self, eventtime):
        return 30., self.target


class Heaters:
    def __init__(self, count):
        self.heaters = {"heater_box%d" % number: Heater() for number in range(1, count + 1)}
        self.heaters["chamber"] = Heater()

    def lookup_heater(self, name):
        return self.heaters[name]

    def set_temperature(self, heater, temp, wait=False):
        heater.set_temp(temp)


class Boxes:
    """A printer with USB QIDI Boxes and the commands QIDI's firmware registers, each recording that it ran and then
    doing `effect`."""

    def __init__(self, count=2, *, commands=("BOX_START_DRYING", "BOX_STOP_DRYING"), box_extras=True, effect=None):
        self.gcode = GCode()
        self.qidi = []

        def qidi(gcmd, name):
            self.qidi.append(name)
            if effect is not None:
                effect(self, name)
        for name in commands:
            self.gcode.register_command(name, lambda gcmd, name=name: qidi(gcmd, name))
        self.heaters = Heaters(count)
        objects = {"gcode": self.gcode, "heaters": self.heaters}
        if box_extras:
            objects["box_extras"] = types.SimpleNamespace(get_status=lambda eventtime: {})
        self.printer = Printer(objects)
        self.reactor = self.printer.reactor
        self.module = load_extra("box_heat")
        self.heat = self.module.load_config(Config(self.printer))
        self.printer.send_event("klippy:ready")

    def target(self, box):
        return self.heaters.heaters["heater_box%d" % box].target

    def set_target(self, box, degrees):
        self.heaters.heaters["heater_box%d" % box].set_temp(degrees)

    def end_times(self):
        return self.heat.get_status(self.reactor.now)["end_times"]

    def advance(self, seconds):
        """Moves the clock on, running the module's timers whenever they're due, a second at a time."""
        until = self.reactor.now + seconds
        while self.reactor.now < until:
            self.reactor.now = min(until, self.reactor.now + 1.)
            for timer in self.reactor.timers:
                if timer.waketime <= self.reactor.now:
                    timer.waketime = timer.callback(self.reactor.now)


class BoxHeatTests(unittest.TestCase):
    def test_drying_start_heats_the_box_until_its_time_runs_out(self):
        boxes = Boxes()
        boxes.gcode.run_script("BOX_START_DRYING BOX=2 TEMP=50 TIME=8")
        self.assertEqual((boxes.target(1), boxes.target(2)), (0., 50.))
        end = boxes.end_times()[1]
        self.assertEqual(boxes.end_times()[0], None)
        self.assertAlmostEqual(end, time.time() + 8 * HOUR, delta=5)
        self.assertEqual(boxes.qidi, [])
        boxes.advance(8 * HOUR - 2)
        self.assertEqual((boxes.target(2), boxes.end_times()), (50., [None, end]))
        boxes.advance(3)
        self.assertEqual((boxes.target(2), boxes.end_times()), (0., [None, None]))
        self.assertIn("Box 2's heat turned off as its time ran out.", boxes.gcode.responses)
        # Nothing left to time, so the timer sleeps.
        self.assertEqual({timer.waketime for timer in boxes.reactor.timers}, {NEVER})

    def test_a_target_of_0_from_any_command_ends_the_timer_and_another_target_keeps_it(self):
        boxes = Boxes()
        boxes.gcode.run_script("BOX_START_DRYING BOX=1 TEMP=50 TIME=4")
        end = boxes.end_times()[0]
        boxes.set_target(1, 60.)
        boxes.advance(10)
        self.assertEqual((boxes.target(1), boxes.end_times()[0]), (60., end))
        boxes.set_target(1, 0.)
        boxes.advance(2)
        self.assertEqual(boxes.end_times()[0], None)
        # Heat set again without a time doesn't bring the old time back, and never turns off by itself.
        boxes.set_target(1, 45.)
        boxes.advance(5 * HOUR)
        self.assertEqual((boxes.target(1), boxes.end_times()[0]), (45., None))

    def test_a_start_on_a_timed_box_replaces_its_target_and_end(self):
        boxes = Boxes()
        boxes.gcode.run_script("BOX_START_DRYING BOX=1 TEMP=50 TIME=4")
        boxes.advance(HOUR)
        boxes.gcode.run_script("BOX_START_DRYING BOX=1 TEMP=55 TIME=2")
        self.assertEqual(boxes.target(1), 55.)
        self.assertAlmostEqual(boxes.end_times()[0], time.time() + 2 * HOUR, delta=5)
        boxes.advance(2 * HOUR + 2)
        self.assertEqual((boxes.target(1), boxes.end_times()[0]), (0., None))

    def test_drying_stop_turns_the_heat_off_and_ends_the_timer(self):
        for stop in ("BOX_STOP_DRYING", "DISABLE_BOX_DRY"):
            with self.subTest(stop):
                boxes = Boxes(commands=("BOX_START_DRYING", "BOX_STOP_DRYING", "ENABLE_BOX_DRY", "DISABLE_BOX_DRY"))
                boxes.gcode.run_script("ENABLE_BOX_DRY BOX=1 TEMP=50 END_TIME=4")
                boxes.gcode.run_script("BOX_START_DRYING BOX=2 TEMP=45 TIME=4")
                boxes.gcode.run_script(stop + " BOX=1")
                self.assertEqual((boxes.target(1), boxes.target(2)), (0., 45.))
                self.assertEqual(boxes.end_times()[0], None)
                self.assertIsNotNone(boxes.end_times()[1])
                self.assertEqual(boxes.qidi, [])

    def test_the_max_4_s_01_01_06_start_takes_its_hours_from_end_time_with_qidis_8_by_default(self):
        for line, hours in (("ENABLE_BOX_DRY BOX=1 TEMP=50 END_TIME=30", 30), ("ENABLE_BOX_DRY BOX=1 TEMP=50", 8)):
            with self.subTest(line):
                boxes = Boxes(commands=("ENABLE_BOX_DRY", "DISABLE_BOX_DRY"))
                boxes.gcode.run_script(line)
                self.assertAlmostEqual(boxes.end_times()[0], time.time() + hours * HOUR, delta=5)
                self.assertEqual(boxes.qidi, [])

    def test_print_end_disable_box_heater_and_the_idle_timeout_keep_timed_boxes_heating(self):
        """QIDI's PRINT_END and _KM_IDLE_TIMEOUT run TURN_OFF_HEATERS, and DISABLE_BOX_HEATER turns off Boxes a print
        heated. Here each turns every Box heater off between two waits, and PRINT_END runs DISABLE_BOX_HEATER first,
        as Valve Oil's print end does."""
        keep = ("PRINT_END", "DISABLE_BOX_HEATER", "_KM_IDLE_TIMEOUT")

        def all_off(boxes, name):
            if name == "PRINT_END":
                boxes.gcode.run_script("DISABLE_BOX_HEATER")
            boxes.advance(5)
            for heater in boxes.heaters.heaters.values():
                heater.set_temp(0.)
            boxes.advance(5)

        for command in keep:
            with self.subTest(command):
                boxes = Boxes(commands=("BOX_START_DRYING", "BOX_STOP_DRYING") + keep, effect=all_off)
                boxes.gcode.run_script("BOX_START_DRYING BOX=1 TEMP=50 TIME=4")
                end = boxes.end_times()[0]
                boxes.set_target(2, 45.)
                boxes.gcode.run_script(command)
                self.assertIn(command, boxes.qidi)
                boxes.advance(5)
                self.assertEqual((boxes.target(1), boxes.target(2)), (50., 0.))
                self.assertEqual(boxes.end_times(), [end, None])
                # Turned off any other way, it ends.
                boxes.set_target(1, 0.)
                boxes.advance(2)
                self.assertEqual(boxes.end_times(), [None, None])

    def test_a_time_that_runs_out_during_print_end_stays_off(self):
        def wait(boxes, name):
            boxes.advance(HOUR)
            for heater in boxes.heaters.heaters.values():
                heater.set_temp(0.)

        boxes = Boxes(commands=("BOX_START_DRYING", "PRINT_END"), effect=wait)
        boxes.gcode.run_script("BOX_START_DRYING BOX=1 TEMP=50 TIME=1")
        boxes.gcode.run_script("PRINT_END")
        self.assertEqual((boxes.target(1), boxes.end_times()[0]), (0., None))

    def test_out_of_range_starts_change_nothing(self):
        for line in ("BOX_START_DRYING BOX=3 TEMP=50 TIME=4", "BOX_START_DRYING BOX=0 TEMP=50 TIME=4",
                     "BOX_START_DRYING BOX=1 TEMP=0 TIME=4", "BOX_START_DRYING BOX=1 TEMP=120 TIME=4",
                     "BOX_START_DRYING BOX=1 TEMP=50 TIME=0",
                     "BOX_START_DRYING BOX=1 TEMP=50"):
            with self.subTest(line):
                boxes = Boxes()
                with self.assertRaises(CommandError):
                    boxes.gcode.run_script(line)
                self.assertEqual((boxes.target(1), boxes.end_times()), (0., [None, None]))

    def test_only_the_drying_commands_the_firmware_has_are_taken(self):
        boxes = Boxes(commands=("BOX_START_DRYING", "BOX_STOP_DRYING"))
        self.assertNotIn("ENABLE_BOX_DRY", boxes.gcode.commands)
        self.assertNotIn("DISABLE_BOX_DRY", boxes.gcode.commands)

    def test_without_a_qidi_box_qidis_commands_stay(self):
        boxes = Boxes(box_extras=False)
        boxes.gcode.run_script("BOX_START_DRYING BOX=1 TEMP=50 TIME=4")
        self.assertEqual(boxes.qidi, ["BOX_START_DRYING"])
        self.assertEqual(boxes.end_times(), [])


if __name__ == "__main__":
    unittest.main()
