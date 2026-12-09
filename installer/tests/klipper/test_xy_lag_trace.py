"""The development X/Y lag tracer (scripts/xy_lag_trace/) measures how far the Max 4's closed-loop motors lag while
moving, which sets how soon the step-loss monitor re-reads a motor, and can hold Klipper's main loop to force a step
underrun. It sends the drivers only the position-error query."""
from __future__ import annotations

import types
import unittest
from unittest import mock

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.klipper_fakes import CommandError, Reactor

trace = load_source("dev_xy_lag_trace", REPO_ROOT / "scripts" / "xy_lag_trace" / "dev_xy_lag_trace.py")
ADDRS = {"x": 1, "y": 3}


def reply(addr, value):
    frame = [0xfb, addr, 0x39] + list(value.to_bytes(4, "big", signed=True))
    return bytes(frame + [sum(frame) & 0xff])


class Move:
    def __init__(self, print_time, move_t, start_v, accel):
        self.print_time, self.move_t, self.start_v, self.accel = print_time, move_t, start_v, accel


class GCmd:
    error = CommandError

    def __init__(self, **params):
        self.params = params
        self.messages = []

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_float(self, name, default=None, **kwargs):
        value = self.params.get(name, default)
        return None if value is None else float(value)

    def respond_info(self, message):
        self.messages.append(message)


class Printer:
    def __init__(self, monitor=0, moves=()):
        self.reactor = Reactor()
        self.handlers = {}
        self.commands = {}
        self.sent = []
        self.moves = list(moves)
        cl = types.SimpleNamespace(name2addr=dict(ADDRS), send_command=lambda addr, msg: self.sent.append(bytes(msg)))
        dump = types.SimpleNamespace(extract_trapq=lambda start, end: (self.moves, None))
        self.toolhead = types.SimpleNamespace(get_status=lambda eventtime: {"homed_axes": "xyz"},
                                              wait_moves=lambda: None)
        self.objects = {
            "gcode": types.SimpleNamespace(register_command=lambda name, fn, desc=None:
                                           self.commands.__setitem__(name, fn)),
            "cl_interface": cl,
            "mcu": types.SimpleNamespace(estimated_print_time=lambda t: t),
            "toolhead": self.toolhead,
            "motion_report": types.SimpleNamespace(dtrapqs={"toolhead": dump}),
            "save_variables": types.SimpleNamespace(allVariables={"vo_step_loss_monitor": monitor}),
        }
        self.tracer = trace.load_config(types.SimpleNamespace(get_printer=lambda: self))
        for handler in self.handlers.get("klippy:ready", []):
            handler()

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def register_event_handler(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def poll_and_answer(self, value):
        timer = self.tracer.timer
        timer.waketime = timer.callback(self.reactor.now)
        addr = self.sent[-1][1]
        name = "x" if addr == ADDRS["x"] else "y"
        self.reactor.now += 0.01
        for handler in self.handlers["cl:" + name]:
            handler(reply(addr, value))
        return name


class XYLagTraceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(setattr, trace, "LOG", trace.LOG)
        trace.LOG = "/dev/null"

    def test_motion_at_reads_velocity_and_acceleration(self) -> None:
        moves = [Move(10., 0.1, 0., 20000.), Move(10.1, 0.2, 2000., 0.)]
        velocity, accel = trace.motion_at(moves, 10.05)
        self.assertAlmostEqual(velocity, 1000.)
        self.assertEqual(accel, 20000.)
        self.assertEqual(trace.motion_at(moves, 10.2), (2000., 0.))
        self.assertEqual(trace.motion_at(moves, 11.), (0., 0.))
        self.assertEqual([trace.bucket(a) for a in (0., 5000., -30000.)], [0., 2500., 25000.])

    def test_refuses_to_run_beside_the_step_loss_monitor(self) -> None:
        printer = Printer(monitor=1)
        with self.assertRaisesRegex(CommandError, "step-loss monitor off"):
            printer.commands["DEV_XY_LAG_TRACE"](GCmd(ACTION="START"))
        self.assertEqual(printer.sent, [])

    def test_trace_reports_the_largest_deviation_per_acceleration(self) -> None:
        printer = Printer()
        printer.commands["DEV_XY_LAG_TRACE"](GCmd(ACTION="START"))
        # Baselines at rest, then reads during a 20,000 mm/s^2 move.
        printer.poll_and_answer(1024)
        printer.poll_and_answer(-5)
        printer.moves = [Move(0., 1e9, 100., 20000.)]
        for value in (1024 + 300, -5 - 120, 1024 + 410, -5 + 90):
            printer.poll_and_answer(value)
        gcmd = GCmd(ACTION="STOP")
        printer.commands["DEV_XY_LAG_TRACE"](gcmd)
        summary = gcmd.messages[0]
        self.assertIn("stepper_x: largest deviation 410 counts (53% of the 768 slip threshold) over 2 reads", summary)
        self.assertIn("stepper_y: largest deviation 120 counts", summary)
        self.assertIn("accel >= 15000 mm/s^2: 2 reads, largest 410", summary)
        for frame in printer.sent:
            self.assertIn(frame, (bytes([0xfa, 1, 0x39, 0x34]), bytes([0xfa, 3, 0x39, 0x36])))

    def test_block_by_frequency_waits_for_the_next_test(self) -> None:
        printer = Printer()
        progress = types.SimpleNamespace(test={"marks": [(50., 120.)]})
        printer.objects["vo_resonance_sweep"] = types.SimpleNamespace(progress=progress)
        blocked = []
        printer.tracer._block = blocked.append
        printer.commands["DEV_BLOCK_LOOP"](GCmd(SECONDS=2.5, HZ=100))
        watch = printer.reactor.timers[-1]
        printer.reactor.now = 200.
        watch.callback(printer.reactor.now)
        self.assertEqual(blocked, [])
        progress.test = {"marks": [(201., 99.), (202., 100.)]}
        watch.callback(201.5)
        self.assertEqual(blocked, [])
        watch.callback(202.)
        self.assertEqual(blocked, [2.5])

    def test_klipper_statistics_can_poll_it(self) -> None:
        # Klipper's statistics module calls every loaded object's `stats` once a second.
        stats = getattr(Printer().tracer, "stats", None)
        self.assertTrue(stats is None or callable(stats))

    def test_late_step_generation_logs_the_lead_and_recent_blocks(self) -> None:
        printer = Printer()
        printer.reactor.now = 100.
        tracer = printer.tracer
        tracer.motion_queuing = types.SimpleNamespace(last_step_gen_time=100.2, need_step_gen_time=101.,
                                                      kin_flush_delay=0.001)
        tracer.health = types.SimpleNamespace(block_watcher=types.SimpleNamespace(history=[(90., 1.), (99.5, 0.6)]))
        with self.assertLogs(level="WARNING") as logs:
            tracer._late_step_gen(99.8, 99.96)
        self.assertIn("(160 ms)", logs.output[0])
        self.assertIn("steps=+0.200 asked=+1.000", logs.output[0])
        self.assertIn("length): 0.50 0.60", logs.output[0])

    def test_catch_ups_log_when_their_first_steps_went_out(self) -> None:
        printer = Printer()
        printer.reactor.now = 100.      # the boards' print time is the reactor's time here
        tracer = printer.tracer
        mq = types.SimpleNamespace(last_step_gen_time=90.)

        def gen_steps(*args):
            mq.last_step_gen_time = args[2]
            return 0
        mq.steppersyncmgr_gen_steps = gen_steps
        tracer.motion_queuing = mq
        tracer._time_catch_ups()
        clock = iter([0., .040, .045, .180, 1., 1.004, 2., 2.150])
        with mock.patch.object(trace.time, "monotonic", lambda: next(clock)), \
                self.assertLogs(level="WARNING") as logs:
            # A motion start 0.25 s ahead: the first part, then the rest
            tracer._sync_print_time(100., 100., 100.25)
            mq.steppersyncmgr_gen_steps(None, 100.65, 100.7, 0., 1)
            mq.steppersyncmgr_gen_steps(None, 102.15, 102.2, 0., 0)
            # A quarter-second batch isn't a catch-up
            mq.steppersyncmgr_gen_steps(None, 102.4, 102.45, 0., 0)
            # A catch-up in one call, as before the first part was sent on its own
            mq.last_step_gen_time = 100.4
            mq.steppersyncmgr_gen_steps(None, 102.15, 102.2, 0.)
        self.assertEqual(len(logs.output), 2)
        self.assertIn("catch-up: first steps due in 250 ms, sent after 40.0 ms (to +0.700 s), all sent after"
                      " 180.0 ms (to +2.200 s), 210 ms to spare", logs.output[0])
        self.assertIn("catch-up: first steps due in 400 ms, sent after 150.0 ms (to +2.200 s), all sent after"
                      " 150.0 ms (to +2.200 s), 250 ms to spare", logs.output[1])

    def test_block_needs_one_trigger(self) -> None:
        printer = Printer()
        with self.assertRaisesRegex(CommandError, "AFTER or HZ"):
            printer.commands["DEV_BLOCK_LOOP"](GCmd(SECONDS=1))


if __name__ == "__main__":
    unittest.main()
