"""A print scheduled to start at a set time (vo_print_schedule): it starts at its time with the choices made for it,
any print that starts first drops it, it survives a Klipper restart but never starts late, and a schedule dropped
without the operator leaves a notice saying why."""
from __future__ import annotations

import ast
import os
import tempfile
import time
import types
import unittest

from installer.tests.klipper_fakes import CommandError, Reactor, load_extra

print_schedule = load_extra("print_schedule")
print_choice = load_extra("print_choice")

DAY = 24 * 3600.


class _Command:
    """VO_PRINT_SCHEDULE's parameters as Klipper reads them."""

    def __init__(self, **params):
        self.params = {name: str(value) for name, value in params.items()}
        self.info = []

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_int(self, name, default=None, minval=None, maxval=None):
        if name not in self.params:
            return default
        value = int(self.params[name])
        if (minval is not None and value < minval) or (maxval is not None and value > maxval):
            raise CommandError("%s out of range" % name)
        return value

    def get_float(self, name, default=None):
        if name not in self.params:
            if default is None:
                raise CommandError("Error on '%s': missing %s" % (name, name))
            return default
        return float(self.params[name])

    def error(self, message):
        return CommandError(message)

    def respond_info(self, message):
        self.info.append(message)


class _SaveVariables:
    def __init__(self, variables=None):
        self.allVariables = dict(variables or {})

    def cmd_SAVE_VARIABLE(self, gcmd):
        self.allVariables[gcmd.params["VARIABLE"]] = ast.literal_eval(gcmd.params["VALUE"])


class _PrintStats:
    def __init__(self):
        self.state = "standby"

    def get_status(self, eventtime):
        return {"state": self.state}


class _Printer:
    """The printer objects vo_print_schedule reads, with print_stats sending its state event as Klipper's does."""

    def __init__(self, reactor, gcodes, variables=None):
        self.reactor = reactor
        self.events = {}
        self.commands = {}
        self.scripts = []
        self.refusal = None
        self.shutdown = False
        self.raw = []
        self.print_stats = _PrintStats()
        self.save_variables = _SaveVariables(variables)
        self.gcode = types.SimpleNamespace(
            register_command=lambda name, func, desc=None: self.commands.__setitem__(name, func),
            create_gcode_command=lambda command, line, params: types.SimpleNamespace(params=params),
            run_script=self.run_script, respond_raw=self.raw.append)
        self.objects = {
            "gcode": self.gcode, "print_stats": self.print_stats, "save_variables": self.save_variables,
            "virtual_sdcard": types.SimpleNamespace(sdcard_dirname=gcodes),
            "bed_mesh": types.SimpleNamespace(get_status=lambda eventtime: {"profiles": {"cold plate": {}}}),
            "output_pin polar_cooler": object(),
        }
        self.objects["vo_print_choice"] = print_choice.load_config(types.SimpleNamespace(get_printer=lambda: self))

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def register_event_handler(self, event, handler):
        self.events.setdefault(event, []).append(handler)

    def send_event(self, event, *args):
        for handler in self.events.get(event, []):
            handler(*args)

    def is_shutdown(self):
        return self.shutdown

    def set_state(self, state):
        old, self.print_stats.state = self.print_stats.state, state
        self.send_event("print_stats:printer_stats_changed", old, state)

    def run_script(self, script):
        self.scripts.append(script)
        if self.refusal and "SDCARD_PRINT_FILE" in script:
            raise CommandError(self.refusal)
        if "SDCARD_PRINT_FILE" in script:
            self.set_state("printing")


class PrintScheduleTest(unittest.TestCase):
    def setUp(self):
        self.clock = 1_800_000_000.
        print_schedule.time = types.SimpleNamespace(
            time=lambda: self.clock, strftime=time.strftime, localtime=time.localtime)
        self.addCleanup(setattr, print_schedule, "time", time)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.gcodes = folder.name
        os.makedirs(os.path.join(self.gcodes, "parts"))
        for name in ("cube.gcode", "parts/my \"cube\".gcode", "other.gcode"):
            with open(os.path.join(self.gcodes, name), "w"):
                pass
        self.reactor = Reactor()
        self.boot()

    def boot(self, variables=None):
        """Klipper starting, with the variables saved before."""
        self.printer = _Printer(self.reactor, self.gcodes, variables)
        self.reactor.timers = []
        self.module = print_schedule.load_config(types.SimpleNamespace(get_printer=lambda: self.printer))
        self.printer.send_event("klippy:connect")
        self.printer.send_event("klippy:ready")

    def schedule(self, **params):
        gcmd = _Command(**params)
        self.printer.commands["VO_PRINT_SCHEDULE"](gcmd)
        return gcmd

    def advance(self, seconds):
        """Wall clock and Klipper's clock move on together, running each timer that comes due."""
        end = self.reactor.now + seconds
        while True:
            due = [timer for timer in self.reactor.timers if timer.waketime <= end]
            if not due:
                break
            timer = min(due, key=lambda t: t.waketime)
            step = max(0., timer.waketime - self.reactor.now)
            self.reactor.now += step
            self.clock += step
            timer.waketime = timer.callback(self.reactor.now)
        self.clock += end - self.reactor.now
        self.reactor.now = end

    def status(self):
        return self.module.get_status(self.reactor.now)

    def saved(self):
        return self.printer.save_variables.allVariables

    def test_the_print_starts_at_its_time_with_its_choices(self) -> None:
        gcmd = self.schedule(FILE="/parts/my \"cube\".gcode", AT=self.clock + 3600, SLOTS="1:16,0:3",
                             MESH_PROFILE="cold plate", POLAR_COOLER=0)
        self.assertIn("will start at", gcmd.info[0])
        self.assertEqual(self.status(), {"file": 'parts/my "cube".gcode', "at": self.clock + 3600, "notice": None})
        self.assertEqual(self.saved()["vo_print_schedule"]["slots"], {0: 3, 1: 16})
        self.advance(3599)
        self.assertEqual(self.printer.scripts, [])
        self.advance(2)
        self.assertEqual(self.printer.scripts, ["\n".join((
            "SAVE_VARIABLE VARIABLE=value_t0 VALUE=\"'slot3'\"",
            "SAVE_VARIABLE VARIABLE=value_t1 VALUE=\"'slot16'\"",
            'VO_PRINT_CHOICE FILE="parts/my \\"cube\\".gcode" MESH_PROFILE="cold plate" POLAR_COOLER=0',
            'SDCARD_PRINT_FILE FILENAME="parts/my \\"cube\\".gcode"'))])
        self.assertEqual(self.status(), {"file": "", "at": None, "notice": None})
        self.assertIsNone(self.saved()["vo_print_schedule"])

    def test_without_choices_only_the_file_starts(self) -> None:
        self.schedule(FILE="cube.gcode", AT=self.clock + 60)
        self.advance(61)
        self.assertEqual(self.printer.scripts, ['SDCARD_PRINT_FILE FILENAME="cube.gcode"'])

    def test_a_print_that_starts_first_drops_the_schedule(self) -> None:
        at = self.clock + 3600
        self.schedule(FILE="cube.gcode", AT=at)
        for first in ("printing", "extracting"):
            with self.subTest(first):
                self.printer.set_state(first)
                self.assertEqual(self.status(), {"file": "", "at": None, "notice": {
                    "file": "cube.gcode", "at": at, "reason": "print_started", "message": ""}})
                self.assertEqual(self.saved()["vo_print_schedule_notice"]["reason"], "print_started")
                self.printer.set_state("complete")
                self.advance(3700)
                self.assertEqual(self.printer.scripts, [])
                # The next print clears the notice.
                self.printer.set_state("printing")
                self.assertIsNone(self.status()["notice"])
                self.printer.set_state("complete")
                at = self.clock + 3600
                self.schedule(FILE="cube.gcode", AT=at)

    def test_a_resume_does_not_count_as_a_print_starting(self) -> None:
        self.printer.print_stats.state = "paused"
        self.module.schedule = {"file": "cube.gcode", "at": self.clock + 60, "slots": {}, "mesh_profile": None,
                                "polar_cooler": None}
        self.printer.set_state("printing")
        self.assertEqual(self.status()["file"], "cube.gcode")

    def test_a_schedule_the_printer_cannot_keep_is_refused(self) -> None:
        cases = (
            ("no file", {"AT": self.clock + 60}, "FILE="),
            ("missing file", {"FILE": "gone.gcode", "AT": self.clock + 60}, "No file named gone.gcode"),
            ("passed", {"FILE": "cube.gcode", "AT": self.clock - 1}, "has passed"),
            ("too far", {"FILE": "cube.gcode", "AT": self.clock + 7 * DAY + 1}, "7 days"),
            ("slots", {"FILE": "cube.gcode", "AT": self.clock + 60, "SLOTS": "0:17"}, "SLOTS"),
            ("mesh", {"FILE": "cube.gcode", "AT": self.clock + 60, "MESH_PROFILE": "gone"}, "No saved bed mesh"),
        )
        for label, params, message in cases:
            with self.subTest(label):
                with self.assertRaisesRegex(CommandError, message):
                    self.schedule(**params)
        for state in ("printing", "paused", "extracting"):
            with self.subTest(state):
                self.printer.print_stats.state = state
                with self.assertRaisesRegex(CommandError, "print is running"):
                    self.schedule(FILE="cube.gcode", AT=self.clock + 60)
        self.assertEqual(self.status()["file"], "")
        self.assertNotIn("vo_print_schedule", self.saved())

    def test_a_new_schedule_replaces_the_last_and_cancel_drops_it(self) -> None:
        self.schedule(FILE="cube.gcode", AT=self.clock + 60)
        self.schedule(FILE="other.gcode", AT=self.clock + 120)
        self.advance(100)
        self.assertEqual(self.printer.scripts, [])
        self.schedule(CANCEL=1)
        self.advance(1000)
        self.assertEqual(self.printer.scripts, [])
        self.assertEqual(self.status(), {"file": "", "at": None, "notice": None})
        self.assertIsNone(self.saved()["vo_print_schedule"])

    def test_it_survives_a_restart_and_starts_within_the_grace(self) -> None:
        self.schedule(FILE="cube.gcode", AT=self.clock + 3600)
        saved = dict(self.saved())
        self.clock += 3600 + print_schedule.GRACE - 60
        self.boot(saved)
        self.advance(0)
        self.assertEqual(self.printer.scripts, ['SDCARD_PRINT_FILE FILENAME="cube.gcode"'])

    def test_one_whose_time_passed_while_klipper_was_down_is_never_started(self) -> None:
        at = self.clock + 3600
        self.schedule(FILE="cube.gcode", AT=at)
        saved = dict(self.saved())
        self.clock += 3600 + print_schedule.GRACE + 1
        self.boot(saved)
        self.advance(3600)
        self.assertEqual(self.printer.scripts, [])
        self.assertEqual(self.status(), {"file": "", "at": None, "notice": {
            "file": "cube.gcode", "at": at, "reason": "missed", "message": ""}})
        # The notice survives a restart until it's dismissed.
        self.boot(dict(self.saved()))
        self.assertEqual(self.status()["notice"]["reason"], "missed")
        self.schedule(DISMISS=1)
        self.assertIsNone(self.status()["notice"])
        self.assertIsNone(self.saved()["vo_print_schedule_notice"])

    def test_a_refused_start_is_tried_again_then_dropped_with_klippers_message(self) -> None:
        at = self.clock + 60
        self.schedule(FILE="cube.gcode", AT=at, POLAR_COOLER=1)
        self.printer.refusal = "Filament is drying on the bed."
        self.advance(61)
        self.assertEqual(self.printer.scripts[-1], "VO_PRINT_CHOICE CLEAR=1")
        self.assertEqual(self.status()["file"], "cube.gcode")
        # The refusal ends within the grace: the print starts then.
        self.printer.refusal = None
        self.advance(print_schedule.RETRY)
        self.assertIn("SDCARD_PRINT_FILE", self.printer.scripts[-1])
        self.assertEqual(self.status(), {"file": "", "at": None, "notice": None})

        self.printer.set_state("complete")
        at = self.clock + 60
        self.schedule(FILE="cube.gcode", AT=at)
        self.printer.refusal = "Filament is drying on the bed."
        self.advance(60 + print_schedule.GRACE + print_schedule.RETRY)
        starts = [s for s in self.printer.scripts if "SDCARD_PRINT_FILE" in s]
        self.assertGreater(len(starts), 10)
        self.assertEqual(self.status()["notice"], {"file": "cube.gcode", "at": at, "reason": "failed",
                                                    "message": "Filament is drying on the bed."})
        self.assertIn("didn't start: Filament is drying on the bed.", self.printer.raw[-1])
        count = len(self.printer.scripts)
        self.advance(3600)
        self.assertEqual(len(self.printer.scripts), count)

    def test_klipper_stopped_at_the_time_waits_then_misses(self) -> None:
        at = self.clock + 60
        self.schedule(FILE="cube.gcode", AT=at)
        self.printer.shutdown = True
        self.advance(60 + print_schedule.GRACE + print_schedule.RETRY)
        self.assertEqual(self.printer.scripts, [])
        self.assertEqual(self.status()["notice"]["reason"], "missed")

    def test_a_clock_set_while_waiting_is_followed(self) -> None:
        self.schedule(FILE="cube.gcode", AT=self.clock + 6 * 3600)
        # The wall clock jumps forward five hours, as when the printer's clock is set.
        self.clock += 5 * 3600
        self.advance(print_schedule.LONGEST_WAIT)
        self.assertEqual(self.printer.scripts, [])
        self.advance(3600)
        self.assertEqual(len(self.printer.scripts), 1)


if __name__ == "__main__":
    unittest.main()
