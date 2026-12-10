"""Valve Oil's Klipper keeps its reactor's timers in a heap (klipper/klippy/reactor.py), and every timer must still run
in exactly the order Klipper's list scan ran them, at the same times, with the same wake times between them.

Klipper code depends on that order. A pause(NOW) in a timer callback resumes only after every other timer already due
has run. Upstream's toolhead yields that way so a long run of moves can't starve heaters and MCU traffic, and so do
Valve Oil's print-file yield (virtual_sdcard) and move slices (vo_klipper_fixes). An earlier heap prototype resumed
the yield first, and its check compared sorted timer logs, so it couldn't see that.

ListScanReactor below is the timer code as it was before the heap, upstream v0.14 with Valve Oil's local wake-time fold.
Each test runs the same script on both reactors with a fake clock and records, in firing order, every timer run (timer,
eventtime, the waketime it was due at), every resume of paused code, and the wake time and registered timers the main
loop sees each time it polls. The logs are compared unsorted. The randomized scenarios mix registering, unregistering
and rescheduling timers inside callbacks, NOW and NEVER, pauses, completions, mutexes, file and async callbacks,
callbacks that run long, and a callback's exception followed by Klipper's restart of the loop."""
from __future__ import annotations

import os
import random
import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.klipper.test_klipper_fixes import klipper_fixes

KLIPPY = REPO_ROOT / "klipper/klippy"


def _load_reactor():
    clock = types.SimpleNamespace(get_monotonic=lambda: 0.)
    chelper = types.ModuleType("chelper")
    chelper.get_ffi = lambda: (None, clock)
    # The reactor uses only util.set_nonblock; klippy's util.py changes multiprocessing's start method when imported.
    util = types.ModuleType("util")
    util.set_nonblock = lambda fd: os.set_blocking(fd, False)
    return load_source("vo_test_klippy_reactor", KLIPPY / "reactor.py", stand_ins={"chelper": chelper, "util": util})


reactor = _load_reactor()


class ListScanReactor(reactor.PollReactor):
    """The reactor's timer code before the heap, unchanged but for naming the module's ReactorTimer."""

    def update_timer(self, timer_handler, waketime):
        if timer_handler.timer_is_running:
            return
        timer_handler.waketime = waketime
        self._next_timer = min(self._next_timer, waketime)

    def register_timer(self, callback, waketime=reactor.PollReactor.NEVER):
        timer_handler = reactor.ReactorTimer(callback, waketime)
        timers = list(self._timers)
        timers.append(timer_handler)
        self._timers = timers
        self._next_timer = min(self._next_timer, waketime)
        return timer_handler

    def unregister_timer(self, timer_handler):
        timer_handler.waketime = self.NEVER
        timers = list(self._timers)
        timers.pop(timers.index(timer_handler))
        self._timers = timers

    def _check_timers(self, eventtime):
        never = self._next_timer = self.NEVER
        next_timer = never
        g_dispatch = self._g_dispatch
        for t in self._timers:
            waketime = t.waketime
            if eventtime >= waketime:
                t.waketime = never
                t.timer_is_running = True
                self._recent_callbacks.append(t.underlying_callback)
                t.waketime = waketime = t.callback(eventtime)
                t.timer_is_running = False
                if g_dispatch is not self._g_dispatch:
                    self._next_timer = min(self._next_timer, next_timer,
                                           waketime)
                    self._end_greenlet(g_dispatch)
                    return
            if waketime < next_timer:
                next_timer = waketime
        if next_timer < self._next_timer:
            self._next_timer = next_timer

    def pause(self, waketime):
        if self._g_dispatch is None:
            return self._sys_pause(waketime)
        if self._prevent_pause_count:
            self.verify_can_pause()
        g = reactor.greenlet.getcurrent()
        if g is not self._g_dispatch:
            return self._g_dispatch.switch(waketime)
        g.timer = self.register_timer(g.switch, waketime)
        if self._recent_callbacks:
            g.timer.underlying_callback = self._recent_callbacks[-1]
        self._next_timer = self.NOW
        if self._cached_dispatch_greenlets:
            g_next = self._cached_dispatch_greenlets.pop()
            eventtime = g_next.switch()
        else:
            eventtime = g.parent.switch()
        return eventtime


REACTORS = (ListScanReactor, reactor.PollReactor)
NOW, NEVER = reactor.PollReactor.NOW, reactor.PollReactor.NEVER
ReactorTimer = reactor.ReactorTimer


class Loop:
    """One reactor on a fake clock. Timers it creates are named in creation order and log each run as
    ("run", name, eventtime, the waketime it was due at); the main loop logs ("poll", timeout, next wake, registered
    timers) each time it would wait for files."""

    def __init__(self, reactor_class, start=1000.):
        self.now = start
        self.log = []
        self.count = 0
        self.fd_events = []
        self.pipes = []
        loop = self

        class TracedTimer(ReactorTimer):
            def __init__(self, callback, waketime):
                self._waketime = self.due = waketime
                ReactorTimer.__init__(self, callback, waketime)
                self.name = getattr(callback, "timer_name", None)
                if self.name is None:
                    # pause() and register_callback() timers
                    self.name = "anon%d" % loop.count
                    loop.count += 1

                def run(eventtime):
                    loop.log.append(("run", self.name, eventtime, self.due))
                    return callback(eventtime)
                self.callback = run

            @property
            def waketime(self):
                return self._waketime

            @waketime.setter
            def waketime(self, value):
                # Both reactors set NEVER just before a run; keep the time it was due at.
                self.due = self._waketime
                self._waketime = value

        reactor.ReactorTimer = TracedTimer
        self.reactor = reactor_class()
        self.reactor.monotonic = lambda: self.now
        self.reactor._check_fd_activity = self._poll
        self.reactor.set_idle_notifier(self._idle)
        self.reactor.set_latency_notifier(.5, self._latency)

    def _poll(self, timeout):
        r = self.reactor
        self.log.append(("poll", timeout, r._next_timer, [t.name for t in r._timers]))
        if len(self.log) > 400000:
            r.end()
        ready = r._poll.poll(0)
        if ready:
            return ready
        if self.fd_events and self.fd_events[0][0] <= self.now + timeout:
            when, fd = self.fd_events.pop(0)
            self.now = max(self.now, when) + 1e-6
            return [(fd, r._READ)]
        self.now += max(timeout, 1e-4)
        return []

    def _idle(self, eventtime, busy_since):
        self.log.append(("idle", eventtime, busy_since))
        return False

    def _latency(self, eventtime, prev_eventtime, callbacks):
        self.log.append(("latency", eventtime, prev_eventtime))

    def timer(self, name, callback, waketime=NEVER):
        callback.timer_name = name
        return self.reactor.register_timer(callback, waketime)

    def add_fd(self, callback, times):
        read_fd, write_fd = os.pipe()
        self.pipes += [read_fd, write_fd]
        self.reactor.register_fd(read_fd, callback)
        self.fd_events = sorted(self.fd_events + [(t, read_fd) for t in times])

    def run(self, until):
        r = self.reactor
        self.timer("end", lambda e: r.end() or NEVER, until)
        try:
            try:
                r.run()
            except Failure as e:
                # As Klipper's Printer.run() does, shut down through a callback and run the loop again
                self.log.append(("exception", str(e)))
                r.register_callback(lambda e: self.log.append(("shutdown", e)))
                r.run()
        finally:
            reactor.ReactorTimer = ReactorTimer
            r.finalize()
            for fd in self.pipes:
                os.close(fd)
        return self.log


class Failure(Exception):
    pass


def run_both(test, script, until=1010.):
    """Run script(loop) on both reactors and check they log the same; returns the heap reactor's log."""
    logs = []
    for reactor_class in REACTORS:
        loop = Loop(reactor_class)
        script(loop)
        logs.append(loop.run(until))
    reference, heap = logs
    if reference != heap:
        first = next(i for i, (a, b) in enumerate(zip(reference, heap + [None])) if a != b)
        test.fail("the heap reactor's log differs at entry %d of %d:\n  list scan: %r\n  heap:      %r\n  before: %r"
                  % (first, len(reference), reference[first], heap[first] if first < len(heap) else None,
                     reference[max(0, first - 4):first]))
    return heap


def runs(log):
    return [entry[1] for entry in log if entry[0] == "run"]


class TimerOrderTest(unittest.TestCase):
    def test_due_timers_run_in_registration_order_whatever_their_due_times(self):
        def script(loop):
            for name, due in (("a", 1000.3), ("b", 1000.1), ("c", 1000.2), ("d", 1000.15)):
                loop.timer(name, lambda e: NEVER, due)
            # When one long callback returns, all four are due in the same pass.
            loop.timer("long", lambda e: setattr(loop, "now", loop.now + 1.) or NEVER, 1000.05)
        log = run_both(self, script)
        self.assertEqual(runs(log)[:5], ["long", "a", "b", "c", "d"])

    def test_pause_now_resumes_after_every_timer_already_due(self):
        # Toolhead's yield (toolhead.py, "May be falling behind - yield to avoid starving other tasks"), Valve Oil's
        # print-file yield (virtual_sdcard) and move slices (vo_klipper_fixes) all pause until NOW from a timer.
        def script(loop):
            r = loop.reactor

            def work(eventtime):
                loop.log.append(("work", "first move"))
                r.pause(r.NOW)
                loop.log.append(("work", "after toolhead yield"))
                klipper_fixes._yield_slice(r)
                loop.log.append(("work", "after move slice"))
                return NEVER
            loop.timer("work", work, 1000.)
            for i in range(1, 6):
                loop.timer("timer%d" % i, lambda e: NEVER, 1000.5 + i * .01)
            loop.now = 1001.
        log = run_both(self, script)
        order = [e[1] for e in log if e[0] in ("run", "work") and e[1] != "end"]
        # anon0 is the paused callback's timer.
        self.assertEqual(order, ["work", "first move", "timer1", "timer2", "timer3", "timer4", "timer5", "anon0",
                                 "after toolhead yield", "anon0", "after move slice"])

    def test_timers_changed_from_a_callback(self):
        def script(loop):
            r = loop.reactor
            timers = {}

            def first(eventtime):
                if "new" in timers:
                    return NEVER
                r.update_timer(timers["later"], NOW)            # registered after, so it runs in this pass
                r.update_timer(timers["earlier"], NOW)          # registered before, so it runs next pass
                r.update_timer(timers["moved"], 1000.9)         # was due, now skipped
                r.unregister_timer(timers["dropped"])            # was due, now skipped
                r.unregister_timer(timers["rearmed"])            # unregistered, then due again, so it still runs
                r.update_timer(timers["rearmed"], NOW)
                timers["new"] = loop.timer("new", lambda e: NEVER, NOW)   # registered during the pass: next pass
                return eventtime                                 # due again, so it runs next pass
            timers["earlier"] = loop.timer("earlier", lambda e: NEVER)
            loop.timer("first", first, 1000.)
            for name in ("later", "moved", "dropped", "rearmed"):
                timers[name] = loop.timer(name, lambda e: NEVER, 1000. if name != "later" else NEVER)
            loop.now = 1000.01
        log = run_both(self, script)
        self.assertEqual(runs(log)[:6], ["first", "later", "rearmed", "earlier", "first", "new"])

    def test_wake_time_keeps_the_scans_early_wake(self):
        # The scan's minimum keeps a waketime it saw before a later callback moved that timer later, and the loop wakes
        # for it; the heap must report the same next wake.
        def script(loop):
            r = loop.reactor
            moved = loop.timer("moved", lambda e: NEVER, 1003.)
            loop.timer("mover", lambda e: r.update_timer(moved, 1005.) or NEVER, 1000.)
            loop.timer("pauser", lambda e: r.pause(e + .001) and NEVER, 1000.)
        log = run_both(self, script)
        polls = [e[2] for e in log if e[0] == "poll"]
        self.assertIn(1003., polls)
        self.assertIn(1005., polls)

    def test_timers_stay_listed_in_registration_order(self):
        # vo_klipper_health counts, names, and unregisters QIDI's finished timers from reactor._timers.
        def script(loop):
            r = loop.reactor
            made = [loop.timer("t%d" % i, lambda e: NEVER, 1000. + i) for i in range(5)]
            loop.timer("drop", lambda e: r.unregister_timer(made[2]) or NEVER, 1001.5)
        log = run_both(self, script)
        self.assertEqual([e for e in log if e[0] == "poll"][-1][3], ["t0", "t1", "t3", "t4", "drop", "end"])

    def test_randomized_scripts_run_identically(self):
        for seed in range(400):
            with self.subTest(seed=seed):
                run_both(self, lambda loop: RandomScript(loop, seed), until=1003.)


class RandomScript:
    """Timers, file handlers and callbacks that act at random, from one seeded generator consumed in the order the
    callbacks run, so both reactors make the same choices for as long as they run the same callbacks."""

    def __init__(self, loop, seed):
        self.loop = loop
        self.r = loop.reactor
        self.rng = random.Random(seed)
        self.timers = []
        self.completions = []
        self.mutex = self.r.mutex()
        self.failed = seed % 7 != 3
        self.made = 0
        for _ in range(self.rng.randrange(3, 30)):
            self.new_timer()
        loop.add_fd(self.handler("fd"), sorted(1000. + self.rng.random() * 3. for _ in range(self.rng.randrange(8))))

    def when(self, eventtime):
        rng = self.rng
        return rng.choice((NOW, NEVER, eventtime, eventtime - .1, self.loop.now, self.loop.now + rng.random() * .01,
                           self.loop.now + rng.random() * .5, round(self.loop.now + rng.random(), 1)))

    def new_timer(self):
        name = "t%d" % self.made
        self.made += 1
        self.timers.append(self.loop.timer(name, self.handler(name),
                                           self.when(1000.) if self.timers else 1000.))

    def handler(self, name):
        def callback(eventtime):
            result = self.act(name, eventtime)
            return result
        return callback

    def act(self, name, eventtime):
        rng, r, log = self.rng, self.r, self.loop.log
        for _ in range(rng.randrange(4)):
            action = rng.randrange(14)
            if action == 0:
                self.loop.now += rng.choice((1e-6, .001, .02, .3))
            elif action in (1, 2):
                r.update_timer(rng.choice(self.timers), self.when(eventtime))
            elif action == 3 and self.made < 60:
                self.new_timer()
            elif action == 4:
                try:
                    r.unregister_timer(rng.choice(self.timers))
                except ValueError:
                    log.append(("not registered", name))
            elif action in (5, 6):
                log.append(("resumed", name, r.pause(rng.choice((NOW, eventtime - 1., self.loop.now + .002,
                                                                  self.loop.now + .05)))))
            elif action == 7:
                completion = r.completion()
                self.completions.append(completion)
                log.append(("waited", name, completion.wait(self.loop.now + rng.random() * .1, "timeout")))
            elif action == 8 and self.completions:
                completion = rng.choice(self.completions)
                if not completion.test():
                    completion.complete(name)
            elif action == 9:
                done = r.register_callback(self.handler(name + "/cb"), rng.choice((NOW, self.loop.now + .01)))
                if rng.random() < .5:
                    log.append(("callback", name, done.wait(self.loop.now + .2, "timeout")))
            elif action == 10:
                with self.mutex:
                    log.append(("locked", name, r.pause(self.loop.now + rng.random() * .01)))
            elif action == 11:
                r.register_async_callback(self.handler(name + "/async"))
            elif action == 12 and not self.failed and self.loop.now > 1001.:
                self.failed = True
                raise Failure(name)
        return self.when(eventtime)


if __name__ == "__main__":
    unittest.main()
