from __future__ import annotations

import collections
import copy
import importlib.util
import json
import random
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from installer.tests.helpers import REPO_ROOT
from installer.tests.klipper_fakes import load_extra


klipper_health = load_extra("klipper_health")
printer_warnings = load_extra("printer_warnings")

NEVER = 9999999999999999.


class Timer:
    def __init__(self, callback, waketime):
        self.callback = callback
        self.waketime = waketime


class Reactor:
    """Klipper's timer list semantics."""

    NEVER = NEVER

    def __init__(self):
        self._timers = []

    def register_timer(self, callback, waketime=NEVER):
        timer = Timer(callback, waketime)
        self._timers = self._timers + [timer]
        return timer

    def unregister_timer(self, timer):
        timers = list(self._timers)
        timers.pop(timers.index(timer))
        self._timers = timers


class BoxExtras:
    """The shape of QIDI's load-cell checks: each check registers a new
    timer and keeps only the latest."""

    def __init__(self, reactor):
        self.reactor = reactor
        self.read_wei_timer = None
        self.init_probe_data_advance_timer = None
        self.heating_timers = {}

    def _read_wei_timer(self, eventtime):
        return NEVER

    def _init_probe_data_advance(self, eventtime):
        return NEVER

    def detect_filament_loaded(self):
        if self.read_wei_timer is not None:
            self.read_wei_timer.waketime = NEVER
        self.read_wei_timer = self.reactor.register_timer(self._read_wei_timer, 0.)
        self.read_wei_timer.waketime = NEVER

    def auto_detect_filament_advance(self, finish=True):
        self.init_probe_data_advance_timer = self.reactor.register_timer(
            self._init_probe_data_advance, 0.)
        if finish:
            self.init_probe_data_advance_timer.waketime = NEVER
            self.init_probe_data_advance_timer = None


class FinishedTimerCleanupTest(unittest.TestCase):
    def cleanup(self, reactor):
        health = object.__new__(klipper_health.KlipperHealth)
        health.reactor = reactor
        health.removed = 0
        return health.cleanup()

    def test_removes_only_timers_qidi_can_no_longer_run(self) -> None:
        reactor = Reactor()
        live = reactor.register_timer(lambda eventtime: eventtime + 1., 0.)
        stopped = reactor.register_timer(lambda eventtime: NEVER, NEVER)
        extras = BoxExtras(reactor)
        for _ in range(3):
            extras.auto_detect_filament_advance()
            extras.detect_filament_loaded()
            extras.detect_filament_loaded()
        held = extras.read_wei_timer
        # A baseline still sampling is live and held.
        extras.auto_detect_filament_advance(finish=False)
        sampling = extras.init_probe_data_advance_timer
        # A stopped timer QIDI keeps in a container stays too.
        extras.heating_timers["box1"] = reactor.register_timer(extras._read_wei_timer, NEVER)

        self.assertEqual(self.cleanup(reactor), 8)

        self.assertEqual(
            set(map(id, reactor._timers)),
            {id(live), id(stopped), id(held), id(sampling), id(extras.heating_timers["box1"])})
        self.assertEqual(self.cleanup(reactor), 0)

    def test_timer_count_stays_flat_across_loads(self) -> None:
        reactor = Reactor()
        extras = BoxExtras(reactor)
        counts = []
        for _ in range(50):
            extras.auto_detect_filament_advance()
            extras.detect_filament_loaded()
            extras.detect_filament_loaded()
            self.cleanup(reactor)
            counts.append(len(reactor._timers))
        self.assertEqual(set(counts), {1})


class BoxStatusCopyTest(unittest.TestCase):
    """QIDI's multi_color_controller deep-copies its flattened Box status on
    every get_status."""

    def controller(self):
        module = types.ModuleType("vo_test_multi_color_controller")
        module.copy = copy
        source = (
            "class MultiColorController:\n"
            "    def __init__(self):\n"
            "        self.flat = {'loaded_slot': 'slot3', 'box_count': 2, 'temp': 29.5, 'ok': True,\n"
            "                     'retry_step': None, 'box0_color_rgb_str': ['#FF0000'],\n"
            "                     'nested': {'drying': {'end_time': 0.0}, 'slots': [(1, 2), [3]]}}\n"
            "        self.extra = {}\n"
            "    def get_status(self, eventtime=None):\n"
            "        return {'box': copy.deepcopy(self.flat), 'extra': copy.deepcopy(self.extra)}\n"
        )
        exec(source, module.__dict__)
        sys.modules[module.__name__] = module
        self.addCleanup(sys.modules.pop, module.__name__)
        return module, module.MultiColorController()

    def test_status_is_the_same_independent_copy(self) -> None:
        module, controller = self.controller()
        stock = controller.get_status()

        self.assertTrue(klipper_health.lighten_status_copy(controller))
        self.assertTrue(klipper_health.lighten_status_copy(controller))
        status = controller.get_status()

        self.assertEqual(json.dumps(status, sort_keys=True), json.dumps(stock, sort_keys=True))
        self.assertEqual(type(status["box"]["nested"]["slots"][0]), tuple)
        Coord = collections.namedtuple("Coord", "x y z e")
        position = Coord(1., 2., 3., 0.)
        self.assertIs(klipper_health._deepcopy({"position": position})["position"], position)
        self.assertEqual(klipper_health._deepcopy({"p": Coord([1.], 2., 3., 0.)}),
                         copy.deepcopy({"p": Coord([1.], 2., 3., 0.)}))
        controller.flat["box0_color_rgb_str"][0] = "#00FF00"
        controller.flat["nested"]["drying"]["end_time"] = 5.0
        self.assertEqual(status["box"]["box0_color_rgb_str"], ["#FF0000"])
        self.assertEqual(status["box"]["nested"]["drying"]["end_time"], 0.0)
        self.assertIs(module.copy.copy, copy.copy)

    def test_copy_matches_deepcopy_and_enters_only_containers(self) -> None:
        rng = random.Random(7)

        def tree(depth):
            kind = rng.randrange(8 if depth < 4 else 4)
            if kind < 4:
                return ["text", 3, 2.5, None, True][rng.randrange(5)]
            if kind < 6:
                return {"k%d" % n: tree(depth + 1) for n in range(rng.randrange(6))}
            if kind < 7:
                return [tree(depth + 1) for _n in range(rng.randrange(6))]
            return tuple(tree(depth + 1) for _n in range(rng.randrange(4)))

        def containers(value):
            if isinstance(value, dict):
                return 1 + sum(containers(item) for item in value.values())
            if isinstance(value, (list, tuple)):
                return 1 + sum(containers(item) for item in value)
            return 0

        plain_copy = klipper_health._plain_copy
        for _n in range(200):
            status = {"box": tree(0), "slots": [tree(1), {"color": ["#FF0000"]}]}
            calls = []

            def counted(value):
                calls.append(value)
                return plain_copy(value)
            with mock.patch.object(klipper_health, "_plain_copy", counted):
                copied = klipper_health._deepcopy(status)

            self.assertEqual(copied, copy.deepcopy(status))
            self.assertEqual(json.dumps(copied), json.dumps(status))
            self.assertIsNot(copied["slots"][1]["color"], status["slots"][1]["color"])
            # Plain values are taken as they are, without a call each.
            self.assertEqual(len(calls), containers(status))

    def test_other_values_keep_deepcopy(self) -> None:
        _module, controller = self.controller()
        klipper_health.lighten_status_copy(controller)
        shared = [1]
        controller.extra = {"a": shared, "b": shared, "slots": {1, 2}}

        extra = controller.get_status()["extra"]

        self.assertEqual(extra["slots"], {1, 2})
        self.assertIs(extra["a"], extra["b"])
        self.assertIsNot(extra["a"], shared)

    def test_module_without_copy_is_left_alone(self) -> None:
        module, controller = self.controller()
        module.copy = types.ModuleType("copy")

        self.assertFalse(klipper_health.lighten_status_copy(controller))
        self.assertIsNot(getattr(module.copy, "deepcopy", None), klipper_health._deepcopy)


class LoadCellProbeSyncFailureTest(unittest.TestCase):
    """QIDI's load-cell probe (extras/air) raises "WEIGHT sensor error" for
    any failed endstop sync, the timeout included."""

    def setUp(self) -> None:
        class MCU:
            def __init__(self, name, freq):
                self.name = name
                self.freq = freq

            def get_name(self):
                return self.name

            def seconds_to_clock(self, time):
                return int(time * self.freq)

        class MCU_trsync:
            """The shape of Klipper's MCU_trsync."""

            REASON_ENDSTOP_HIT = 1
            REASON_HOST_REQUEST = 2
            REASON_PAST_END_TIME = 3
            REASON_COMMS_TIMEOUT = 4

            def __init__(self, mcu):
                self.mcu = mcu
                self.reason = None

            def get_mcu(self):
                return self.mcu

            def start(self, print_time, report_offset, trigger_completion, expire_timeout):
                pass

            def _handle_trsync_state(self, params):
                pass

            def stop(self):
                return self.reason

        saved = (MCU_trsync.start, MCU_trsync._handle_trsync_state, MCU_trsync.stop)
        self.assertTrue(klipper_health._wrap_trsync(MCU_trsync))
        self.assertTrue(klipper_health._wrap_trsync(MCU_trsync))
        self.assertIsNot(MCU_trsync.stop, saved[2])
        self.thr = MCU_trsync(MCU("THR", 72000000))
        self.mcu = MCU_trsync(MCU("mcu", 168000000))
        trsyncs = [self.thr, self.mcu]

        class WeighEndstopWrapper:
            def __init__(self):
                self._dispatch = types.SimpleNamespace(_trsyncs=trsyncs)
                self.error = None

            def home_wait(self, home_end_time):
                for trsync in self._dispatch._trsyncs:
                    trsync.stop()
                if self.error:
                    raise RuntimeError(self.error)
                return home_end_time

        air = types.ModuleType("extras.air")
        air.WeighEndstopWrapper = WeighEndstopWrapper
        sys.modules["extras.air"] = air
        self.addCleanup(sys.modules.pop, "extras.air")

        health = object.__new__(klipper_health.KlipperHealth)
        health.printer = types.SimpleNamespace(lookup_object=lambda name, default=None: default)
        health.reactor = Reactor()
        health.reactor.monotonic = lambda: 20.
        health.samples = collections.deque([(10., 1., 0.002), (15., 2.5, 0.040)])
        health.sync_summary = None
        health.command_stalls = []
        self.health = health
        self.messages = []
        health.gcode = types.SimpleNamespace(respond_info=self.messages.append)
        klipper_health._current[0] = health
        self.addCleanup(klipper_health._current.__setitem__, 0, None)
        health._connect()
        self.endstop = WeighEndstopWrapper()

    @staticmethod
    def report(trsync, receive_time, clock, can_trigger=1, reason=0):
        trsync._handle_trsync_state({
            "#receive_time": receive_time, "clock": clock & 0xffffffff,
            "can_trigger": can_trigger, "trigger_reason": reason})

    def test_sync_failure_reports_context_and_keeps_the_error(self) -> None:
        self.assertEqual(self.endstop.home_wait(3.), 3.)
        self.endstop.error = "WEIGHT sensor error"

        with self.assertRaisesRegex(RuntimeError, "^WEIGHT sensor error$"):
            self.endstop.home_wait(3.)

        self.assertEqual(len(self.messages), 1)
        self.assertIn('"WEIGHT sensor error"', self.messages[0])
        self.assertIn("on THR and mcu", self.messages[0])
        self.assertIn("30% busy", self.messages[0])
        self.assertIn("40 ms late", self.messages[0])

    def test_a_load_cell_error_is_not_called_a_sync_failure(self) -> None:
        # Valve Oil's THR firmware ends the probe with the reason after Klipper's timeout.
        self.thr.start(100., 0., None, 0.050)
        self.thr.reason, self.mcu.reason = 5, 2
        self.endstop.error = "WEIGHT sensor error"

        with self.assertRaisesRegex(RuntimeError, "^WEIGHT sensor error$"):
            self.endstop.home_wait(3.)

        self.assertIn("the load cell gave no usable readings", self.messages[0])
        self.assertIn('"WEIGHT sensor error") on THR.', self.messages[0])
        self.assertNotIn("sync", self.messages[0])

    def test_sync_failure_names_the_board_that_timed_out_and_report_gaps(self) -> None:
        # THR sends one report 20 ms after the last, across its 32-bit clock
        # wrap, and its next reaches Klipper 52 ms after that one; the
        # mainboard's sync times out meanwhile.
        for trsync in (self.thr, self.mcu):
            trsync.start(100., 0., None, 0.050)
        thr_clock = 2**32 - 2 * 1080000
        for sent_ms, receive_time in ((0, 5.000), (15, 5.015), (35, 5.035), (50, 5.087)):
            self.report(self.thr, receive_time, thr_clock + sent_ms * 72000)
        for i in range(5):
            self.report(self.mcu, 5.005 + i * 0.015, 900000000 + i * 2520000)
        self.report(self.mcu, 5.076, 900000000 + 5 * 2520000 - 1680000,
                    can_trigger=0, reason=4)
        self.report(self.thr, 5.088, 0, can_trigger=0, reason=2)
        self.mcu.reason, self.thr.reason = 4, 2
        self.endstop.error = "WEIGHT sensor error"

        with self.assertLogs(level="INFO") as logs, \
                self.assertRaisesRegex(RuntimeError, "^WEIGHT sensor error$"):
            self.endstop.home_wait(3.)

        message = self.messages[0]
        self.assertIn("The sync timed out on mcu (50 ms limit).", message)
        self.assertIn("THR sent them up to 20 ms apart and Klipper read them up to 52 ms apart", message)
        self.assertIn("mcu sent them up to 15 ms apart and Klipper read them up to 15 ms apart", message)
        detail = "\n".join(logs.output)
        self.assertIn("THR (5 reports, result 2)", detail)
        self.assertIn("reason=4", detail)

    def timed_boards(self) -> None:
        """Give both boards a clock that reads host time and a link with
        stats, as Klipper's MCU has."""
        for trsync in (self.thr, self.mcu):
            mcu = trsync.mcu
            freq = mcu.freq
            mcu._clocksync = types.SimpleNamespace(
                estimate_clock_systime=lambda clock, freq=freq: clock / freq,
                clock32_to_clock64=lambda clock: clock)
            mcu.print_time_to_clock = lambda print_time, freq=freq: int(print_time * freq)
            mcu.retransmits = 9
            mcu._serial = types.SimpleNamespace(
                stats=lambda eventtime, mcu=mcu: "bytes_retransmit=%d bytes_invalid=0" % mcu.retransmits)

    def run_sync(self, mcu_delays, thr_result=1):
        """One sync from host time 5 s: THR reports every 15 ms and Klipper
        reads each 2 ms later; the mainboard reports 5 ms after THR, each
        read after its delay in mcu_delays."""
        for trsync in (self.thr, self.mcu):
            trsync.start(5., 0., None, 0.050)
        events = []
        for i in range(len(mcu_delays)):
            events.append((5.002 + i * .015, self.thr, 5. + i * .015))
            events.append((5.005 + i * .015 + mcu_delays[i], self.mcu, 5.005 + i * .015))
        for receive_time, trsync, sent in sorted(events, key=lambda e: e[0]):
            self.report(trsync, receive_time, int(sent * trsync.mcu.freq))
        end = max(e[0] for e in events) + .001
        if thr_result == 4:
            self.report(self.thr, end, int(end * 72000000), can_trigger=0, reason=4)
        self.thr.reason, self.mcu.reason = thr_result, 2

    def test_failed_sync_shows_how_late_the_renewing_reports_came(self) -> None:
        # The mainboard's fourth report reaches Klipper 45 ms after it was
        # sent, 10 ms after THR's deadline, which only the mainboard's
        # reports renew; the mainboard retransmits twice meanwhile.
        self.timed_boards()
        self.thr.mcu.retransmits = 9
        self.run_sync([.002, .002, .002, .045], thr_result=4)
        self.mcu.mcu.retransmits = 11
        self.endstop.error = "WEIGHT sensor error"

        with self.assertLogs(level="INFO") as logs, \
                self.assertRaisesRegex(RuntimeError, "^WEIGHT sensor error$"):
            self.endstop.home_wait(3.)

        message = self.messages[0]
        self.assertIn("as little as -10.0 ms on THR (from mcu's reports)", message)
        self.assertIn("45.0 ms (mcu)", message)
        self.assertIn("mcu: 2 retransmit", message)
        detail = "\n".join(logs.output)
        self.assertIn("THR spare -10.0 ms from mcu", detail)

    def test_passing_syncs_are_logged_once_homing_pauses(self) -> None:
        self.timed_boards()
        for _ in range(3):
            self.run_sync([.002, .002, .002, .002])
            self.endstop.home_wait(3.)
        self.assertIsNotNone(self.health.sync_summary)
        health = self.health
        health._waketime = health._next_cleanup = health._next_report = 1e9
        last = health.sync_summary["last"]

        with self.assertNoLogs(level="INFO"):
            health._sample(last + 1.)
        with self.assertLogs(level="INFO") as logs:
            health._sample(last + klipper_health.SYNC_SUMMARY_IDLE)

        self.assertEqual(len(logs.output), 1)
        self.assertIn("3 endstop syncs", logs.output[0])
        self.assertIn("THR spare 28.0 ms from mcu", logs.output[0])
        self.assertIn("mcu spare 33.0 ms from THR", logs.output[0])
        self.assertEqual(self.messages, [])
        self.assertIsNone(health.sync_summary)

    def test_a_failed_sync_logs_thread_preemptions_and_interrupts_during_it(self) -> None:
        proc = {
            "/proc/self/task/100/status": "Name:\tpython3\nvoluntary_ctxt_switches:\t900\nnonvoluntary_ctxt_switches:\t40\n",
            "/proc/self/task/101/status": "Name:\tpython3\nnonvoluntary_ctxt_switches:\t7",
            "/proc/interrupts": ("           CPU0       CPU1\n 21:       6000          0     GICv2  ttyS1\n"
                                 " 30:        100        200     GICv2  ehci_hcd:usb1\n 40:  5  5  GICv2  eth0\n"),
            "/proc/softirqs": "                    CPU0       CPU1\n      TIMER:      10      20\n     NET_RX:       1       1\n",
        }
        klipper_health._system_snapshot.__defaults__[0][:] = [None, None]
        with mock.patch.object(klipper_health, "_read", lambda path: proc.get(path)), \
                mock.patch.object(klipper_health.os, "listdir", lambda path: ["100", "101"]):
            self.timed_boards()
            self.run_sync([.002, .002, .002, .045], thr_result=4)
            proc["/proc/self/task/100/status"] = proc["/proc/self/task/100/status"].replace("40", "52")
            proc["/proc/interrupts"] = proc["/proc/interrupts"].replace("6000", "6090").replace("200 ", "203 ")
            proc["/proc/softirqs"] = proc["/proc/softirqs"].replace("20\n", "26\n")
            klipper_health._system_snapshot.__defaults__[0][:] = [None, None]
            self.endstop.error = "WEIGHT sensor error"
            with self.assertLogs(level="INFO") as logs, self.assertRaises(RuntimeError):
                self.endstop.home_wait(3.)
        detail = "\n".join(logs.output)
        self.assertIn("Klipper threads preempted: main +0, others 100:+12", detail)
        self.assertIn("interrupts per CPU: ehci_hcd:usb1 0/3, ttyS1 90/0", detail)
        self.assertIn("softirqs per CPU: TIMER 0/6", detail)

    def test_sync_figures_follow_klippers_renewals_for_any_number_of_boards(self) -> None:
        # A two-Box Box feed's sync has thousands of reports, worked through in Klipper's main loop when it ends, so
        # the figures take shortcuts; they have to give what renewing each board as Klipper's serial code does gives.
        source = REPO_ROOT / "klipper/klippy/clocksync.py"
        spec = importlib.util.spec_from_file_location("vo_test_clocksync", source)
        clocksync = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(clocksync)
        reactor = types.SimpleNamespace(register_timer=lambda callback, waketime=None: None)
        rng = random.Random(1)

        def board(name, freq, timeout, start):
            clock = clocksync.ClockSync(reactor)
            clock.mcu_freq = freq
            clock.last_clock = int(rng.uniform(1, 9) * 2**32) + rng.randrange(freq)
            clock.clock_est = (start - 1., float(clock.last_clock), float(freq))
            mcu = types.SimpleNamespace(_clocksync=clock, _serial=None, get_name=lambda: name)
            trsync = types.SimpleNamespace(get_mcu=lambda: mcu)
            trsync._vo_sync = {"start": start, "timeout": timeout, "link": {}, "timing": []}
            return name, trsync

        def renewals(trsyncs):
            """Every board's deadline renewed at each report from the other boards' latest send times."""
            figures, events, status, timeouts = {}, [], {}, {}
            for name, trsync in trsyncs:
                sync, clock = trsync._vo_sync, trsync.get_mcu()._clocksync
                figures[name] = {"spare": None, "from": None, "delay": None, "link": {}}
                status[name], timeouts[name] = sync["start"], sync["timeout"]
                for receive_time, report_clock, can_trigger, _reason in sync["timing"]:
                    if not can_trigger:
                        events.append((receive_time, name, None))
                        continue
                    sent = clock.estimate_clock_systime(clock.clock32_to_clock64(report_clock))
                    events.append((receive_time, name, sent))
                    delay = receive_time - sent
                    if figures[name]["delay"] is None or delay > figures[name]["delay"]:
                        figures[name]["delay"] = delay
            events.sort(key=lambda event: event[0])
            expire = {name: status[name] + timeouts[name] for name in status}
            for receive_time, sender, sent in events:
                if sent is None:
                    break
                status[sender] = sent
                for name in expire:
                    earliest, source = min([(status[o], o) for o in status if o != name] or [(status[name], name)])
                    renewed = earliest + timeouts[name]
                    if renewed - expire[name] < klipper_health.MIN_EXTEND * timeouts[name]:
                        continue
                    spare = expire[name] - receive_time
                    if figures[name]["spare"] is None or spare < figures[name]["spare"]:
                        figures[name]["spare"], figures[name]["from"] = spare, source
                    expire[name] = renewed
            return figures

        for count in (1, 2, 2, 2, 3):
            for _ in range(30):
                start = rng.uniform(100., 1000.)
                timeout = rng.choice((0.025, 0.050, 0.250))
                trsyncs = [board(name, freq, timeout, start) for name, freq in
                           zip(("mcu_box1", "mcu_box2", "THR"), (72000000, 64000000, 168000000))][:count]
                for _name, trsync in trsyncs:
                    clock = trsync.get_mcu()._clocksync
                    sent = start
                    for _ in range(rng.randrange(0, 400)):
                        sent += timeout * .3 * rng.uniform(.5, 1.5)
                        report = (sent + rng.uniform(0., timeout * 1.2), (clock.last_clock + int(
                            (sent - start + 1.) * clock.mcu_freq)) & 0xffffffff, 1, 0)
                        trsync._vo_sync["timing"].append(report)
                    if rng.random() < .3:
                        trsync._vo_sync["timing"].append((sent + timeout, 0, 0, 4))
                expected = renewals(trsyncs)
                self.assertTrue(all(klipper_health._klippers_clocksync(t.get_mcu()._clocksync) for _n, t in trsyncs))
                self.assertEqual(klipper_health.sync_timing(trsyncs), expected)

    def test_other_probe_errors_are_not_reported(self) -> None:
        self.endstop.error = "Probe triggered prior to movement"

        with self.assertRaises(RuntimeError):
            self.endstop.home_wait(3.)

        self.assertEqual(self.messages, [])


class LateCommandTest(unittest.TestCase):
    """Commands sent with their MCU clock already past, which QIDI's
    mainboard reports only as "Timer too close"."""

    FREQ = 168000000

    def setUp(self) -> None:
        test = self
        self.now = [100.]
        self.sent = []

        class CommandWrapper:
            def __init__(self, msgformat):
                self.msgformat = msgformat

            def send(self, data=(), minclock=0, reqclock=0):
                test.sent.append((self.msgformat.split()[0], list(data), minclock))

        class MCU:
            """The shape of Klipper's MCU."""

            def __init__(self):
                reactor = types.SimpleNamespace(monotonic=lambda: test.now[0])
                self._clocksync = types.SimpleNamespace(
                    get_clock=lambda eventtime: int(eventtime * test.FREQ))
                self.get_printer = lambda: types.SimpleNamespace(get_reactor=lambda: reactor)

            def get_name(self):
                return "mcu"

            def seconds_to_clock(self, time):
                return int(time * test.FREQ)

            def lookup_command(self, msgformat, cq=None):
                return CommandWrapper(msgformat)

            def lookup_query_command(self, msgformat, respformat, oid=None, cq=None, is_async=False):
                return CommandWrapper(msgformat)

        self.assertTrue(klipper_health._watch_late_commands(MCU))
        self.assertTrue(klipper_health._watch_late_commands(MCU))
        self.mcu = MCU()
        health = object.__new__(klipper_health.KlipperHealth)
        health.reactor = types.SimpleNamespace(monotonic=lambda: test.now[0])
        health.late_commands = {}
        klipper_health._current[0] = health
        self.addCleanup(klipper_health._current.__setitem__, 0, None)
        self.pin = self.mcu.lookup_command("queue_digital_out oid=%c clock=%u on_ticks=%u")

    def clock(self, seconds):
        return int(seconds * self.FREQ)

    def set_enable(self, clock, minclock=0):
        # A caller whose name the report should show.
        self.pin.send([3, clock, 1], minclock=minclock, reqclock=clock)

    def test_late_commands_name_the_command_and_caller(self) -> None:
        cases = (
            (self.clock(99.862), 0, "queue_digital_out on 'mcu' 138.0 ms late when sent"),
            # Past only in the MCU's 32-bit clock, as a truncated clock is.
            (self.clock(99.97) & 0xffffffff, 0, "30.0 ms late"),
            # Ahead of the MCU, but held behind the pin's change 40 ms later.
            (self.clock(100.02), self.clock(100.06), "40.0 ms late"),
            (self.clock(100.003), 0, "only 3.0 ms ahead"),
            # So far ahead that the MCU's 32-bit clock reads it as past.
            (self.clock(113.5), 0, "MCU command too far ahead: queue_digital_out on 'mcu' "
                                   "13500.0 ms ahead, beyond the 12782.6 ms its clock reaches"),
        )
        for clock, minclock, expected in cases:
            with self.subTest(expected=expected):
                klipper_health._current[0].late_commands.clear()
                with self.assertLogs(level="WARNING") as logs:
                    self.set_enable(clock, minclock)
                self.assertIn(expected, logs.output[0])
                self.assertIn("test_klipper_health.py", logs.output[0])
                self.assertIn(" set_enable < ", logs.output[0])
                self.assertEqual(self.sent[-1], ("queue_digital_out", [3, clock, 1], minclock))

    def test_commands_on_time_or_without_a_clock_are_not_reported(self) -> None:
        trsync = self.mcu.lookup_command(
            "trsync_start oid=%c report_clock=%u report_ticks=%u expire_reason=%c")
        stop = self.mcu.lookup_command(
            "endstop_home oid=%c clock=%u sample_ticks=%u sample_count=%c rest_ticks=%u "
            "pin_value=%c trsync_oid=%c trigger_reason=%c")
        plain = self.mcu.lookup_command("set_digital_out pin=%u value=%c")

        with self.assertNoLogs(level="WARNING"):
            self.set_enable(self.clock(100.02), self.clock(100.))
            # The pin's last change 14 s back, more than the MCU's 32-bit
            # clock spans half of.
            self.set_enable(self.clock(100.3), self.clock(86.))
            trsync.send([1, self.clock(100.05), 1000, 4])
            stop.send([1, 0, 0, 0, 0, 0, 0, 0])
            plain.send([5, 1])

        self.assertEqual(len(self.sent), 5)

    def test_reports_are_rate_limited_and_count_the_rest(self) -> None:
        with self.assertLogs(level="WARNING") as logs:
            for step in range(5):
                self.now[0] = 100. + step
                self.set_enable(self.clock(self.now[0] - .1))
            self.now[0] = 110.5
            self.set_enable(self.clock(self.now[0] - .1))

        self.assertEqual(len(logs.output), 2)
        self.assertIn("(4 more since the last report)", logs.output[1])
        self.assertEqual(len(self.sent), 6)


class LateEventReportTest(unittest.TestCase):
    def test_each_report_from_a_board_reaches_the_console_from_klippers_main_thread(self) -> None:
        # Klipper's own message format and the texts the THR's source sends.
        source = (REPO_ROOT / "firmware/thr-open/qidi_thr.c").read_text()
        formats = re.findall(r'output\("([^"]+ events=%u worst_late_us=%u)"', source)
        self.assertEqual(len(formats), 2)
        logged, handlers, queued, messages = [], {}, [], []
        serial = types.SimpleNamespace(handle_output=logged.append,
                                       register_response=lambda handler, name: handlers.update({name: handler}))
        health = object.__new__(klipper_health.KlipperHealth)
        health.reactor = types.SimpleNamespace(register_async_callback=queued.append)
        health.gcode = types.SimpleNamespace(respond_info=messages.append)
        health._watch_output("THR", serial)
        health._watch_output("mcu", None)
        texts = [formats[0] % (1, 850), formats[1] % (3, 4210), "Timer too close"]
        for text in texts:
            handlers["#output"]({"#name": "#output", "#msg": text})

        self.assertEqual([params["#msg"] for params in logged], texts)
        self.assertEqual(messages, [])
        for callback in queued:
            callback(1.)
        self.assertEqual(messages, ["THR ran 1 timed event late, by up to 0.8 ms, and carried on.",
                                    "THR ran 3 timed events late, by up to 4.2 ms, and carried on."])


class CommandStallTest(unittest.TestCase):
    """A board that keeps sending its own reports but stops taking Klipper's
    commands, as the Max 4 THR did while probing in issue #412."""

    def setUp(self) -> None:
        test = self
        self.counters = {"send_seq": 100, "receive_seq": 100,
                         "bytes_read": 5000, "bytes_retransmit": 9}
        self.now = [1000.]
        self.fresh_reads = []

        class Serial:
            def stats(self, eventtime):
                test.fresh_reads.append(eventtime)
                return " ".join("%s=%d" % item for item in test.counters.items()) \
                    + " srtt=0.001 rto=0.025"

        class MCU:
            def __init__(self, name, serial):
                self.name = name
                self._serial = serial

            def get_name(self):
                return self.name

            def is_fileoutput(self):
                return False

        class StatsMCU(MCU):
            """Klipper's MCU, whose stats pass parses the serial counters into a new last_stats every second."""

            def get_status(self, eventtime=None):
                return {"mcu_version": "v0.14", "last_stats": test.last_stats}

        if self.klippers_stats:
            self.last_stats = None
            mcus = [("mcu", MCU("mcu", None)), ("mcu THR", StatsMCU("THR", Serial()))]
        else:
            mcus = [("mcu", MCU("mcu", None)), ("mcu THR", MCU("THR", Serial()))]
        self.handlers = {}
        health = object.__new__(klipper_health.KlipperHealth)
        health.printer = types.SimpleNamespace(
            lookup_objects=lambda module=None: mcus if module == "mcu" else [])
        health.reactor = Reactor()
        health.reactor.monotonic = lambda: test.now[0]
        health.samples = collections.deque(maxlen=klipper_health.HISTORY)
        health.sync_summary = None
        health.removed = 0
        self.messages = []
        health.gcode = types.SimpleNamespace(respond_info=self.messages.append)
        health._ready()
        # The minute's main-loop report isn't what these tests watch.
        health._next_report = float("inf")
        self.health = health

    klippers_stats = False

    def tick(self, seconds=1., sent=0, acked=0, read=40, resent=0):
        self.now[0] += seconds
        self.counters["send_seq"] += sent
        self.counters["receive_seq"] += acked
        self.counters["bytes_read"] += read
        self.counters["bytes_retransmit"] += resent
        if self.klippers_stats:
            self.last_stats = dict(self.counters, srtt=0.001, rto=0.025)
        self.health._sample(self.now[0])

    def test_boards_without_a_serial_link_are_not_watched(self) -> None:
        self.assertEqual([stall.name for stall in self.health.command_stalls], ["THR"])

    def test_commands_answered_in_time_are_not_reported(self) -> None:
        with self.assertNoLogs(level="WARNING"):
            for _ in range(10):
                # Commands still in flight at each reading, acknowledged by
                # the next one.
                self.tick(sent=8, acked=7)
                self.tick(sent=3, acked=4)
            # Nothing sent for a while.
            for _ in range(5):
                self.tick()
        self.assertEqual(self.messages, [])

    def test_a_stall_is_reported_when_it_starts_and_ends(self) -> None:
        self.tick(sent=5, acked=5)
        with self.assertLogs(level="WARNING") as logs:
            # 12 commands go unacknowledged while the board sends reports.
            self.tick(sent=12)
            for _ in range(40):
                self.tick(sent=1, resent=133)
            self.tick(acked=53, resent=55)

        self.assertEqual(len(self.messages), 2)
        self.assertEqual(
            self.messages[0],
            "THR has taken no commands from Klipper for 3 s, though it still "
            "sends its own reports. Commands to it, heater changes included, "
            "wait until it takes them again.")
        self.assertRegex(
            self.messages[1],
            r"^THR took no commands from Klipper for about 42 s, from "
            r"\d\d:\d\d:\d\d; Klipper resent 5375 bytes to it meanwhile\. ")
        self.assertEqual(len(logs.output), 2)
        self.assertIn("vo_klipper_health: THR took no commands", logs.output[1])

    def test_a_board_that_sends_nothing_either_says_so(self) -> None:
        self.tick(sent=2)
        self.tick(read=0)
        self.tick(read=0)
        self.tick(read=0)
        self.assertIn("for 3 s and has sent nothing.", self.messages[0])

    def test_shutdown_during_a_stall_names_it(self) -> None:
        self.tick(sent=4, acked=4)
        for _ in range(29):
            self.tick(sent=1, resent=133)
        self.now[0] += 0.4
        self.messages.clear()

        with self.assertLogs(level="WARNING"):
            self.health._shutdown()

        self.assertEqual(len(self.messages), 1)
        self.assertRegex(
            self.messages[0],
            r"^THR had taken no commands from Klipper for 29 s, from "
            r"\d\d:\d\d:\d\d, when Klipper shut down; Klipper resent 3857 bytes")
        # The board taking commands again after the shutdown is reported too.
        self.tick(acked=29)
        self.assertIn("THR took no commands from Klipper for about 30 s", self.messages[1])

    def test_shutdown_without_a_stall_says_nothing(self) -> None:
        self.tick(sent=4, acked=3)
        self.tick(sent=1)
        self.health._shutdown()
        self.assertEqual(self.messages, [])

    def lose(self, gap, resent=(183,)):
        """A burst of resends over consecutive readings, after `gap` quiet
        seconds, as the THR of issue #544 lost commands."""
        for _ in range(int(gap)):
            self.tick(sent=27, acked=27)
        for count in resent:
            self.tick(sent=27, acked=27, resent=count)

    def test_resends_now_and_then_are_not_reported(self) -> None:
        self.tick(sent=5, acked=5)
        with self.assertNoLogs(level="WARNING"):
            for _ in range(6):
                # Two bursts in any 10 minutes.
                self.lose(400, resent=(56, 182))
        self.assertEqual(self.messages, [])

    def test_a_lossy_link_is_reported_and_repeated_hourly(self) -> None:
        self.tick(sent=5, acked=5)
        self.lose(60, resent=(44,))
        self.lose(200, resent=(99, 36))
        with self.assertLogs(level="WARNING") as logs:
            self.lose(200, resent=(48, 16))
        self.assertEqual(len(self.messages), 1)
        self.assertTrue(self.messages[0].startswith(
            "Klipper had to resend commands to THR 3 times in the last 10 "
            "minutes, and 3 times since Klipper started. A healthy board "
            "needs no resends."), self.messages[0])
        self.assertIn("vo_klipper_health: Klipper had to resend commands to "
                      "THR 3 times", logs.output[0])

        # Still lossy: nothing more until an hour after the first report.
        for _ in range(17):
            self.lose(200)
        self.assertEqual(len(self.messages), 1)
        self.lose(200)
        self.assertEqual(len(self.messages), 2)
        self.assertIn("THR 3 times in the last 10 minutes, and 21 times "
                      "since Klipper started", self.messages[1])

    def test_a_stall_alone_is_not_a_lossy_link(self) -> None:
        self.tick(sent=5, acked=5)
        self.tick(sent=12)
        # Klipper's resends come further apart as it backs off.
        for second in range(41):
            self.tick(sent=1, resent=143 if second % 5 == 0 else 0)
        self.tick(acked=53, resent=143)
        self.assertEqual(len(self.messages), 2)
        self.assertTrue(self.messages[1].startswith("THR took no commands"))
        self.assertEqual(self.health.lossy_links(), [])

    def printer_warnings(self, print_state):
        """vo_printer_warnings reading this module, with print_stats in `print_state`."""
        objects = {"vo_klipper_health": self.health,
                   "print_stats": types.SimpleNamespace(state=print_state)}
        printer = types.SimpleNamespace(
            get_printer=lambda: printer, get_start_args=lambda: {},
            register_event_handler=lambda event, handler: None,
            lookup_object=lambda name, default=None: objects.get(name, default))
        return printer_warnings.PrinterWarnings(printer)

    def lossy_warnings(self, warnings):
        return [warning for warning in warnings.get_status(self.now[0])["warnings"]
                if warning["id"].startswith("lossy_link_")]

    def test_a_lossy_link_is_a_printer_warning_until_an_hour_without_resends(self) -> None:
        warnings = self.printer_warnings("printing")
        self.tick(sent=5, acked=5)
        self.lose(60, resent=(44,))
        self.lose(200, resent=(99, 36))
        self.assertEqual(self.lossy_warnings(warnings), [])
        self.lose(200, resent=(48, 16))
        warning, = self.lossy_warnings(warnings)
        self.assertEqual(warning, {
            "id": "lossy_link_thr",
            "level": "warning",
            "title": "The connection to THR keeps losing Klipper's commands.",
            "message": "A longer loss can stop a print. Turn the printer off and reseat the board's cable at both ends. "
                       "Where screws hold a plug, loosen them, push the plug fully in, and tighten them again. If it "
                       "keeps happening, replace the cable or contact QIDI support.",
        })
        self.assertTrue(self.messages[0].endswith(
            "Turn the printer off and reseat the board's cable at both ends. Where screws hold a plug, loosen them, "
            "push the plug fully in, and tighten them again. If it keeps happening, replace the cable or contact QIDI "
            "support."), self.messages[0])

        # Losses now and then keep it, through a pause and between prints, though they come too far apart to report
        # again.
        for state in ("paused", "complete", "standby"):
            warnings = self.printer_warnings(state)
            self.lose(1500, resent=(30,))
            self.assertEqual([w["id"] for w in self.lossy_warnings(warnings)], ["lossy_link_thr"])
        self.assertEqual(len(self.messages), 1)

        # An hour from the last resend, it goes.
        self.lose(klipper_health.LINK_LOSS_REPEAT - 1, resent=())
        self.assertEqual(len(self.lossy_warnings(warnings)), 1)
        self.tick(sent=27, acked=27)
        self.assertEqual(self.lossy_warnings(warnings), [])
        self.assertEqual(self.health.lossy_links(), [])

        # A link that turns lossy again is reported again, and warned about again.
        for _ in range(3):
            self.lose(100, resent=(52,))
        self.assertEqual(len(self.messages), 2)
        self.assertEqual(self.health.lossy_links(), ["THR"])

    def test_resends_during_a_stall_keep_a_lossy_link_warned(self) -> None:
        self.tick(sent=5, acked=5)
        for _ in range(3):
            self.lose(100, resent=(60,))
        self.lose(klipper_health.LINK_LOSS_REPEAT - 60, resent=())
        self.tick(sent=12)
        for _ in range(10):
            self.tick(sent=1, resent=133)
        self.tick(acked=23)
        self.lose(klipper_health.LINK_LOSS_REPEAT - 60, resent=())
        self.assertEqual(self.health.lossy_links(), ["THR"])

    def test_a_klipper_restart_clears_a_lossy_link(self) -> None:
        self.tick(sent=5, acked=5)
        for _ in range(3):
            self.lose(100, resent=(60,))
        self.assertEqual(self.health.lossy_links(), ["THR"])
        # A RESTART or FIRMWARE_RESTART makes Klipper ready again.
        self.health._ready()
        self.assertEqual(self.health.lossy_links(), [])
        self.assertEqual(self.lossy_warnings(self.printer_warnings("standby")), [])


class CommandStallFromKlippersStatsTest(CommandStallTest):
    """The same, with the counters Klipper's own stats pass has parsed each second rather than parsing them again."""

    klippers_stats = True

    def tearDown(self) -> None:
        # Only a shutdown reads the counters at once.
        if "shutdown" not in self._testMethodName:
            self.assertEqual(self.fresh_reads, [])

    def test_a_reading_klipper_has_not_renewed_counts_once(self) -> None:
        # The stats pass and this sample both run once a second; a sample that comes first sees last second's counters
        # again, which must not end a run of resends and start another.
        self.tick(sent=5, acked=5)
        for _ in range(3):
            # Two seconds of resends, with a sample between them that finds the stats pass hasn't run yet.
            self.tick(sent=27, acked=27, resent=56)
            self.now[0] += .5
            self.health._sample(self.now[0])
            self.tick(seconds=.5, sent=27, acked=27, resent=56)
            self.tick(sent=27, acked=27)
        self.assertEqual(self.health.command_stalls[0].loss.total, 3)
        self.assertEqual(len(self.messages), 1)


if __name__ == "__main__":
    unittest.main()


def _check_fd_activity():
    """The reactor's wait, as the main thread sits in it while the loop is idle."""
    return sys._getframe()


def render_macro():
    """A stand-in for whatever holds the main loop."""
    return sys._getframe()


class LoopReactor:
    def __init__(self, last):
        self._recent_eventtime = last

    def monotonic(self):
        return 0.


class LoopBlockWatcherTest(unittest.TestCase):
    """A field Max 4's X/Y motors slipped right after Klipper's main loop was held for 0.71 s by the G-code reader,
    which let the motion queue run dry (issue #454; 26.11.29.1, 2026-11-30). Klipper's "Reactor busy" line named only
    the callback, so the main thread's stack is sampled during a block and logged with it."""

    def watcher(self, last=10.):
        self.reactor = LoopReactor(last)
        self.frame = render_macro()
        self.logged = []
        return klipper_health.LoopBlockWatcher(
            self.reactor, 1, frames=lambda: {1: self.frame}, log=self.logged.append)

    def run_block(self, watcher, start, end, step=0.02, frame=None):
        now = start
        while now < end - 1e-9:
            if frame is not None:
                self.frame = frame
            watcher.check(now)
            now += step

    def test_a_long_block_is_logged_with_the_stack_it_spent_its_time_in(self) -> None:
        watcher = self.watcher()
        self.run_block(watcher, 10.02, 10.72)
        self.assertEqual(self.logged, [])
        self.reactor._recent_eventtime = 10.72
        watcher.check(10.73)
        self.assertEqual(len(self.logged), 1)
        message = self.logged[0]
        self.assertIn("blocked for 0.72 s", message)
        self.assertIn("100% in test_klipper_health.py:", message)
        self.assertIn(" render_macro < ", message)

    def test_short_blocks_and_idle_waits_are_not_logged(self) -> None:
        watcher = self.watcher()
        self.run_block(watcher, 10.02, 10.3)
        self.reactor._recent_eventtime = 10.3
        watcher.check(10.31)
        # A sleep of up to a second between timers, with the loop's last pass still at its start.
        self.run_block(watcher, 10.32, 11.3, frame=_check_fd_activity())
        self.reactor._recent_eventtime = 11.3
        watcher.check(11.31)
        self.assertEqual(self.logged, [])

    def test_a_block_that_ends_in_a_sleep_ends_at_its_last_busy_sample(self) -> None:
        watcher = self.watcher()
        self.run_block(watcher, 10.02, 10.5)
        self.run_block(watcher, 10.5, 11.2, frame=_check_fd_activity())
        self.reactor._recent_eventtime = 11.2
        watcher.check(11.21)
        self.assertEqual(len(self.logged), 1)
        self.assertIn("blocked for at least 0.48 s", self.logged[0])

    def test_reports_are_rate_limited_and_count_the_rest(self) -> None:
        watcher = self.watcher()
        for start in (10., 12., 14., 30.):
            self.reactor._recent_eventtime = start
            self.frame = render_macro()
            self.run_block(watcher, start + 0.02, start + 0.62)
            self.reactor._recent_eventtime = start + 0.62
            watcher.check(start + 0.63)
        self.assertEqual(len(self.logged), 2)
        self.assertIn("(2 more since the last report)", self.logged[1])

    def test_blocks_of_a_tenth_of_a_second_or_more_are_kept_for_slip_reports(self) -> None:
        watcher = self.watcher()
        # 0.06 s is never sampled; 0.2 s and 0.7 s are, and only 0.7 s is logged.
        for start, end in ((10., 10.06), (11., 11.2), (12., 12.7)):
            self.reactor._recent_eventtime = start
            self.run_block(watcher, start + 0.02, end)
            self.reactor._recent_eventtime = end
            watcher.check(end + 0.01)
        self.assertEqual(len(self.logged), 1)
        self.assertEqual([(end, round(duration, 2)) for end, duration in watcher.history],
                         [(11.2, 0.2), (12.7, 0.7)])

    def test_the_watcher_wakes_only_as_often_as_a_block_could_need_sampling(self) -> None:
        # The watcher runs for as long as Klipper does, idle included; on the Smart 5 it took 0.78% of a core idle.
        watcher = self.watcher()
        taken = []
        watcher.frames = lambda: taken.append(1) or {1: self.frame}
        # A loop that goes round often is looked at next when its current pass would reach 0.1 s.
        self.assertAlmostEqual(watcher.check(10.03), 0.07)
        # Asleep in one pass for a second, its stack is taken once, and a pass after it is looked at again.
        self.frame = _check_fd_activity()
        for step in range(1, 20):
            self.assertEqual(watcher.check(10.1 + step * .05), klipper_health.BLOCK_CHECK_INTERVAL)
        self.assertEqual(len(taken), 1)
        self.reactor._recent_eventtime = 11.1
        self.frame = render_macro()
        self.run_block(watcher, 11.2, 11.8)
        self.reactor._recent_eventtime = 11.8
        watcher.check(11.81)
        self.assertEqual(len(self.logged), 1)
        self.assertIn("blocked for 0.70 s", self.logged[0])

    def test_a_klipper_that_does_not_note_its_loop_passes_is_not_watched(self) -> None:
        self.assertFalse(klipper_health.LoopBlockWatcher.supported(Reactor()))
        self.assertTrue(klipper_health.LoopBlockWatcher.supported(LoopReactor(1.)))


class Move:
    def __init__(self, print_time, move_t, x_r=0., y_r=0., z_r=0., start_v=100., accel=0.):
        self.print_time, self.move_t = print_time, move_t
        self.start_v, self.accel = start_v, accel
        self.x_r, self.y_r, self.z_r = x_r, y_r, z_r


class DumpTrapQ:
    """motion_report's trapq dump: real moves overlapping [start, end)."""

    def __init__(self, moves):
        self.moves = moves

    def extract_trapq(self, start, end):
        moves = [m for m in self.moves if m.print_time + m.move_t > start and m.print_time < end]
        return moves, None


class StepUnderrunTest(unittest.TestCase):
    """A main-loop block longer than the steps sent leaves the boards without steps, and QIDI's mainboard runs the late
    ones at once, which slipped the Max 4's X/Y motors (issue #454). Valve Oil's Klipper hands each step generation
    that starts behind the boards to vo_klipper_health, which reports it only if the toolhead or an extruder moved."""

    def setUp(self) -> None:
        test = self
        self.now = [500.]
        self.dumps = {"toolhead": DumpTrapQ([]), "extruder": DumpTrapQ([]), "manual_stepper belt": DumpTrapQ([])}
        self.events = []
        health = object.__new__(klipper_health.KlipperHealth)
        health.printer = types.SimpleNamespace(
            lookup_object=lambda name, default=None: (
                types.SimpleNamespace(dtrapqs=test.dumps) if name == "motion_report" else default),
            send_event=lambda event, *params: test.events.append((event,) + params))
        health.reactor = types.SimpleNamespace(monotonic=lambda: test.now[0])
        self.messages = []
        health.gcode = types.SimpleNamespace(respond_info=self.messages.append)
        health.underruns = collections.deque(maxlen=klipper_health.EVENT_HISTORY_COUNT)
        health.last_underrun_report = None
        health.underruns_skipped = 0
        self.health = health

    def test_moves_in_the_late_span_are_an_underrun(self) -> None:
        # Steps ran out at 99.5; the loop came back with the boards at 100.0, mid X/Y move and mid extrusion.
        self.dumps["toolhead"].moves = [Move(99.0, 0.8, x_r=0.6, y_r=0.8)]
        self.dumps["extruder"].moves = [Move(99.0, 0.8)]
        with self.assertLogs(level="WARNING") as logs:
            self.health._late_step_gen(99.5, 100.)
        self.assertEqual(len(self.messages), 1)
        self.assertIn("ran out of steps while X, Y and the extruder were moving", self.messages[0])
        self.assertIn("The next steps were 500 ms late", self.messages[0])
        self.assertIn("vo_klipper_health: Klipper's main loop was held", logs.output[0])
        self.assertEqual(self.events, [("vo_klipper_health:underrun", 500., 0.5, ("X", "Y", "the extruder"))])

    def test_lateness_counts_from_the_first_late_move(self) -> None:
        # A dwell until 99.8, then a Z move.
        self.dumps["toolhead"].moves = [Move(99.8, 0.5, z_r=1.)]
        with self.assertLogs(level="WARNING"):
            self.health._late_step_gen(99.5, 100.)
        self.assertIn("while Z was moving. The next steps were 200 ms late", self.messages[0])

    def test_no_moves_in_the_span_is_no_underrun(self) -> None:
        # Motion starting after the toolhead was still, or after a dwell, starts after the span, and a stepper other
        # than the toolhead's and extruders' isn't counted.
        self.dumps["toolhead"].moves = [Move(90., 2.), Move(100.25, 0.4, x_r=1.)]
        self.dumps["manual_stepper belt"].moves = [Move(99., 2.)]
        with self.assertNoLogs(level="WARNING"):
            self.health._late_step_gen(95., 100.)
        self.assertEqual((self.messages, self.events, list(self.health.underruns)), ([], [], []))

    def test_history_markers_and_extrude_only_moves_are_no_underrun(self) -> None:
        # QIDI's homing runs SET_KINEMATIC_POSITION, which leaves a marker with no speed in the trapq history; the
        # history also keeps null moves. Both showed as underruns with no axis at the start of every home. An
        # extrude-only move has no X/Y/Z ratio on the toolhead's queue, and the extruder's queue reports it.
        self.dumps["toolhead"].moves = [
            Move(99.6, 0., start_v=0.), Move(99.0, 0.8, start_v=0.), Move(99.2, 0.5, start_v=20.)]
        with self.assertNoLogs(level="WARNING"):
            self.health._late_step_gen(98.5, 100.)
        self.assertEqual((self.messages, self.events), ([], []))

    def test_reports_are_rate_limited_and_count_the_rest(self) -> None:
        self.dumps["toolhead"].moves = [Move(0., 1000., x_r=1.)]
        with self.assertLogs(level="WARNING"):
            for when in (500., 503., 506., 512.):
                self.now[0] = when
                self.health._late_step_gen(when - 0.5, when)
        self.assertEqual(len(self.messages), 2)
        self.assertIn("(2 more since the last report)", self.messages[1])
        self.assertEqual(len(self.events), 4)
        self.assertEqual([event[0] for event in self.health.underruns], [500., 503., 506., 512.])

    def test_recent_events_returns_blocks_and_underruns_in_the_window(self) -> None:
        self.dumps["toolhead"].moves = [Move(0., 1000., x_r=1.)]
        with self.assertLogs(level="WARNING"):
            self.health._late_step_gen(499.5, 500.)
        self.health.block_watcher = None
        blocks, underruns = self.health.recent_events(495., 501.)
        self.assertIsNone(blocks)
        self.assertEqual(underruns, [(500., 0.5, ("X",))])
        self.health.block_watcher = types.SimpleNamespace(history=collections.deque([(490., 0.3), (499.9, 2.4)]))
        self.assertEqual(self.health.recent_events(495., 501.), ([(499.9, 2.4)], [(500., 0.5, ("X",))]))
        self.assertEqual(self.health.recent_events(501., 510.), ([], []))


class MemoryLockTest(unittest.TestCase):
    def setUp(self) -> None:
        klipper_health._memory_lock.clear()
        self.addCleanup(klipper_health._memory_lock.clear)
        self.calls = []

    def proc(self) -> str:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        folder = Path(directory.name)
        (folder / "smaps_rollup").write_text("Rss: 57000 kB\nLocked:  52100 kB\n")
        (folder / "status").write_text("VmLck:\t588232 kB\nVmRSS:\t57280 kB\n")
        return str(folder)

    def test_locks_current_and_future_memory_on_fault_once_per_process(self) -> None:
        proc = self.proc()
        with self.assertLogs(level="INFO") as logs:
            klipper_health.lock_memory(self.calls.append, proc)
            # A RESTART loads the module's config again in the same process.
            klipper_health.lock_memory(self.calls.append, proc)
        self.assertEqual(self.calls, [klipper_health.MCL_CURRENT | klipper_health.MCL_FUTURE
                                      | klipper_health.MCL_ONFAULT])
        self.assertEqual(len(logs.output), 2)
        self.assertIn("memory locked in RAM, 52100 kB of 57280 kB resident", logs.output[0])

    def test_a_failed_lock_is_logged_and_klipper_carries_on(self) -> None:
        def refuse(flags):
            self.calls.append(flags)
            raise OSError(12, "Cannot allocate memory")
        with self.assertLogs(level="INFO") as logs:
            klipper_health.lock_memory(refuse, self.proc())
            klipper_health.lock_memory(refuse, self.proc())
        self.assertEqual(len(self.calls), 1)
        self.assertIn("memory not locked ([Errno 12] Cannot allocate memory, locked-memory limit", logs.output[0])
        self.assertIn("Klipper runs unlocked", logs.output[1])
