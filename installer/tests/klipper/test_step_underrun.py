"""Valve Oil's Klipper notices when it generates steps behind the boards' clocks.

QIDI's mainboards run steps that arrive late at once instead of shutting down, so a main-loop block longer than the
steps already sent ends in a burst that can slip the Max 4's X/Y motors (issue #454). motion_queuing hands each step
generation that starts behind the MCU to vo_klipper_health, which reports it as an underrun only if the toolhead or an
extruder had moves in that span."""
from __future__ import annotations

import contextlib
import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source

chelper = types.ModuleType("chelper")
motion_queuing = load_source(
    "vo_test_motion_queuing", REPO_ROOT / "klipper" / "klippy" / "extras" / "motion_queuing.py",
    stand_ins={"chelper": chelper})


class Reactor:
    NEVER = 9999999999999999.

    def __init__(self):
        self.now = 100.
        self.callbacks = []

    def monotonic(self):
        return self.now

    def register_callback(self, callback):
        self.callbacks.append(callback)

    def assert_no_pause(self):
        return contextlib.nullcontext()

    def run_callbacks(self):
        callbacks, self.callbacks = self.callbacks, []
        for callback in callbacks:
            callback(self.now)


class MCU:
    """Print time runs with the reactor's clock, offset by `lag`."""

    def __init__(self, reactor, lag=0.):
        self.reactor = reactor
        self.lag = lag

    def estimated_print_time(self, eventtime):
        return eventtime - self.lag


class Printer:
    def __init__(self):
        self.events = []

    def send_event(self, event, *params):
        self.events.append((event,) + params)


class LateStepGenerationTest(unittest.TestCase):
    def queuing(self, last_step_gen_time, can_pause=True):
        mq = object.__new__(motion_queuing.PrinterMotionQueuing)
        mq.printer = Printer()
        mq.reactor = Reactor()
        mq.mcu = MCU(mq.reactor)
        mq.can_pause = can_pause
        mq.flush_callbacks = []
        mq.trapqs = []
        mq.kin_flush_delay = motion_queuing.SDS_CHECK_TIME
        mq.clear_history_time = 0.
        mq.steppersyncmgr = None
        mq.steppersyncmgr_gen_steps = lambda *args: 0
        mq.trapq_finalize_moves = lambda *args: None
        mq.last_flush_time = last_step_gen_time
        mq.last_step_gen_time = last_step_gen_time
        return mq

    def test_steps_generated_behind_the_mcu_are_handed_on(self) -> None:
        # The steps sent ran out at print time 99.5, and the loop came back at 100.
        mq = self.queuing(99.5)
        mq._advance_flush_time(0., 102.2)
        self.assertEqual(mq.printer.events, [])
        mq.reactor.run_callbacks()
        self.assertEqual(mq.printer.events, [("vo_motion_queuing:late_step_gen", 99.5, 100.)])
        self.assertEqual(mq.last_step_gen_time, 102.2)

    def test_steps_generated_ahead_of_the_mcu_are_not(self) -> None:
        mq = self.queuing(101.)
        mq._advance_flush_time(0., 102.2)
        mq.reactor.run_callbacks()
        self.assertEqual(mq.printer.events, [])
        self.assertEqual(mq.reactor.callbacks, [])

    def test_a_flush_that_generates_nothing_new_is_not_checked(self) -> None:
        mq = self.queuing(99.5)
        mq._advance_flush_time(99.)
        mq.reactor.run_callbacks()
        self.assertEqual(mq.printer.events, [])

    def test_batch_mode_and_shutdown_are_not_checked(self) -> None:
        mq = self.queuing(99.5, can_pause=False)
        mq._advance_flush_time(0., 102.2)
        mq.reactor.run_callbacks()
        self.assertEqual(mq.printer.events, [])


class CatchUpTest(unittest.TestCase):
    """After a main-loop block the step lead is short. Step generation tops it back up in one go instead of a quarter
    second per turn, since other work can hold the loop longer than that between turns: on the Max 4 an accelerometer's
    backlog after a 1.5 s block during a resonance test held it for about 0.47 s at a time, and a 0.25 s batch per turn
    drained the lead from +0.65 s until the boards ran out."""

    def flush(self, lead, planned=3.6):
        mq = LateStepGenerationTest.queuing(None, 100. + lead)
        mq.need_step_gen_time = mq.need_flush_time = 100. + planned
        mq.do_kick_flush_timer = False
        mq._flush_handler(mq.reactor.now)
        return mq.last_step_gen_time - 100.

    def test_a_short_lead_is_topped_up_at_once(self) -> None:
        self.assertAlmostEqual(self.flush(0.65), motion_queuing.BGFLUSH_SG_HIGH_TIME)

    def test_a_lead_near_its_low_mark_is_batched_from_the_last(self) -> None:
        self.assertAlmostEqual(self.flush(1.8), 2.05)
        self.assertAlmostEqual(self.flush(1.95), 2.2)

    def test_no_more_than_the_planned_moves(self) -> None:
        self.assertAlmostEqual(self.flush(0.65, planned=1.), 1. - 2 * motion_queuing.SDS_CHECK_TIME)


if __name__ == "__main__":
    unittest.main()
