"""Valve Oil's Klipper plans the resonance test's moves in vo_klippy.so, Valve Oil's Rust library, and appends them to
the toolhead's trapq itself (klipper/klippy/extras/resonance_tester.py, NativeSweep, and the toolhead's planned
motion in klipper/klippy/toolhead.py).

On the Max 4, stock run_test sent each of a sweep's tens of thousands of short moves through the toolhead's Python
lookahead, which took about 13 s of a 15 s test command near 135 Hz. Klippy reached the limit of its one core, the
boards ran out of steps, and the closed-loop motors slipped.

The risks these tests guard:
- motion that differs from stock's, which would change every shaper measurement
- a trapq that ends at speed when step generation reaches its end, which stops the toolhead at once
- a test whose planner runs too far ahead of the boards, or not far enough, so step generation catches up with it
- frequency marks at other print times than stock's, which would misplace the step-loss monitor's slips
- a test that leaves the axis limits partway, or after a stop the toolhead makes
- a printer without the library, or a test it can't plan, that doesn't run stock's moves

FakeSweepLib stands in for the library, with its C ABI's semantics written in Python. The cross-check runs the real
library against stock's moves when VO_KLIPPY_LIB names a host build of it (rust/), and needs cffi."""
from __future__ import annotations

import array
import bisect
import contextlib
import itertools
import math
import os
import types
import unittest
from unittest import mock

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.klipper_fakes import CommandError, load_vo_klippy, vo_klippy_without_library

KLIPPY = REPO_ROOT / "klipper/klippy"
NEVER = 9999999999999999.


def _load_klippy():
    chelper = types.ModuleType("chelper")
    motion_queuing = load_source("vo_test_sweep_motion_queuing", KLIPPY / "extras/motion_queuing.py",
                                 stand_ins={"chelper": chelper})
    extras = types.ModuleType("extras")
    extras.motion_queuing = motion_queuing
    kinematics = types.ModuleType("kinematics")
    kinematics.extruder = types.ModuleType("kinematics.extruder")
    toolhead = load_source("vo_test_sweep_toolhead", KLIPPY / "toolhead.py", stand_ins={
        "chelper": chelper, "mcu": types.ModuleType("mcu"), "kinematics": kinematics,
        "kinematics.extruder": kinematics.extruder, "extras": extras, "extras.motion_queuing": motion_queuing})
    package = types.ModuleType("extras")
    package.__path__ = []
    resonance_tester = load_source("extras.resonance_tester", KLIPPY / "extras/resonance_tester.py", stand_ins={
        "extras": package, "extras.shaper_calibrate": types.ModuleType("shaper_calibrate"), "chelper": chelper,
        "vo_klippy": vo_klippy_without_library(), "toolhead": toolhead})
    return motion_queuing, toolhead, resonance_tester


motion_queuing, toolhead, resonance_tester = _load_klippy()


# ---------------------------------------------------------------- the printer

class Timer:
    def __init__(self, callback, waketime):
        self.callback, self.waketime = callback, waketime


class Reactor:
    """Klipper's reactor with a clock that moves only in pauses. A pause runs the timers due before it ends, as the
    reactor runs them while the paused greenlet waits."""

    NOW, NEVER = 0., NEVER

    def __init__(self, machine):
        self.machine = machine
        self.now = 100.
        self.timers = []
        self.no_pause = 0

    def monotonic(self):
        return self.now

    def register_timer(self, callback, waketime=NEVER):
        timer = Timer(callback, waketime)
        self.timers.append(timer)
        return timer

    def update_timer(self, timer, waketime):
        timer.waketime = waketime

    def unregister_timer(self, timer):
        self.timers.remove(timer)

    def register_callback(self, callback):
        pass

    def register_async_callback(self, callback):
        pass

    @contextlib.contextmanager
    def assert_no_pause(self):
        self.no_pause += 1
        try:
            yield
        finally:
            self.no_pause -= 1

    def pause(self, waketime):
        assert not self.no_pause, "paused where Klipper mustn't"
        self.machine.pauses += 1
        waketime = max(waketime, self.now)
        if self.machine.paced:
            for _ in range(100000):
                due = [t for t in self.timers if t.waketime <= waketime]
                if not due:
                    break
                timer = min(due, key=lambda t: t.waketime)
                self.now = max(self.now, timer.waketime)
                timer.waketime = timer.callback(self.now)
            else:
                raise AssertionError("timers never settled")
        self.now = max(self.now, waketime)
        return self.now


class Mcu:
    def __init__(self, machine):
        self.machine = machine

    def estimated_print_time(self, eventtime):
        # Paced, the boards' print time runs with the host's clock. Otherwise it stands still, so the toolhead's
        # print time doesn't depend on how long the Python took.
        return eventtime if self.machine.paced else 100.


class Kinematics:
    def __init__(self, limits):
        self.limits = limits

    def check_move(self, move):
        for axis in range(2):
            low, high = self.limits[axis]
            if not low <= move.end_pos[axis] <= high:
                raise move.move_error()

    def get_status(self, eventtime):
        return {}


class Extruder:
    def get_name(self):
        return "extruder"

    def calc_junction(self, prev_move, move, e_index):
        return move.max_cruise_v2

    def check_move(self, move, e_index):
        pass

    def process_move(self, print_time, move, e_index):
        pass


class InputShaper:
    """Klipper's input_shaper as run_test uses it. Changing the shaping flushes the toolhead's step generation."""

    def __init__(self, machine):
        self.machine = machine
        self.enabled = True

    def disable_shaping(self):
        self.enabled = False
        self.machine.toolhead.flush_step_generation()

    def enable_shaping(self):
        self.enabled = True
        self.machine.toolhead.flush_step_generation()


class Gcode:
    def __init__(self, machine):
        self.machine = machine
        self.scripts = []

    def run_script_from_command(self, script):
        self.scripts.append(script)
        command, *params = script.split()
        assert command == "SET_VELOCITY_LIMIT"
        params = dict(param.split("=") for param in params)
        values = {name: float(value) for name, value in params.items()}
        if not all(map(math.isfinite, values.values())):
            raise CommandError("unable to parse")
        self.machine.toolhead.set_max_velocities(values.get("VELOCITY"), values.get("ACCEL"), None,
                                                 values["MINIMUM_CRUISE_RATIO"])


class GCmd:
    error = CommandError

    def __init__(self, params=None):
        self.params = params or {}
        self.responses = []

    def get_float(self, name, default=None, **kwargs):
        return float(self.params.get(name, default))

    def get_int(self, name, default=None, **kwargs):
        return int(self.params.get(name, default))

    def respond_info(self, msg, log=True):
        self.responses.append(msg)


class Config:
    def __init__(self, printer=None, values=None):
        self.printer = printer
        self.values = values or {}

    def get_printer(self):
        return self.printer

    def getfloat(self, name, default=None, **kwargs):
        return self.values.get(name, default)


def queued_end(segments):
    """The trapq's end time and speed there, from its last segment."""
    if not segments:
        return 0., 0.
    print_time, accel_t, cruise_t, decel_t = segments[-1][:4]
    cruise_v, accel = segments[-1][11:13]
    end_v = cruise_v - accel * decel_t if decel_t > 0. else cruise_v
    return print_time + accel_t + cruise_t + decel_t, end_v


def segment_end_pos(segment):
    print_time, accel_t, cruise_t, decel_t = segment[:4]
    start, axes_r = segment[4:7], segment[7:10]
    start_v, cruise_v, accel = segment[10:13]
    d = ((start_v + cruise_v) * .5 * accel_t + cruise_v * cruise_t
         + (cruise_v - .5 * accel * decel_t) * decel_t)
    return [s + r * d for s, r in zip(start, axes_r)]


class Machine:
    """A Max 4-like printer: Valve Oil's ToolHead and motion_queuing's flush timer on a fake clock, with the trapq
    recorded. Each step generation checks that it never passes the end of a trapq that ends at speed."""

    def __init__(self, paced=True, start=(100., 100., 10.), limits=((0., 200.), (0., 200.)), cap=20000.,
                 input_shaper=True):
        self.paced = paced
        self.pauses = 0
        self.reactor = Reactor(self)
        self.mcu = Mcu(self)
        self.segments = []
        self.violations = []
        self.shutdowns = []
        self.events = []
        self.command_error = CommandError
        self.gcode = Gcode(self)
        self.configfile = types.SimpleNamespace(get_status=lambda eventtime: {
            "settings": {"printer": {"max_z_velocity": 50., "max_z_accel": 5000.}}})
        self.input_shaper = InputShaper(self) if input_shaper else None
        self.toolhead = self._toolhead(start, limits, cap)
        self.ffi = None

    def _motion_queuing(self):
        mq = object.__new__(motion_queuing.PrinterMotionQueuing)
        mq.printer, mq.reactor = self, self.reactor
        mq.trapqs, mq.trapq_addrs, mq.compat_trapq_addrs = [], set(), set()
        mq.trapq_finalize_moves = lambda *args: None
        mq.steppersyncmgr = None
        mq.steppersyncmgr_gen_steps = self.generate_steps
        mq.syncemitters, mq.syncemitter_to_name, mq.steppersyncs = [], {}, []
        mq.clear_history_time = 0.
        mq.flush_callbacks = []
        mq.kin_flush_delay = motion_queuing.SDS_CHECK_TIME
        mq.all_mcus, mq.mcu = [self.mcu], self.mcu
        mq.can_pause = self.paced
        mq.flush_timer = self.reactor.register_timer(mq._flush_handler if self.paced else (lambda e: NEVER))
        mq.do_kick_flush_timer = True
        mq.last_flush_time = mq.last_step_gen_time = 0.
        mq.need_flush_time = mq.need_step_gen_time = 0.
        mq.drip_start_times = []
        return mq

    def _toolhead(self, start, limits, cap):
        th = object.__new__(toolhead.ToolHead)
        th.printer, th.reactor, th.mcu, th.all_mcus = self, self.reactor, self.mcu, [self.mcu]
        th.lookahead = toolhead.LookAheadQueue()
        th.lookahead.set_flush_time(toolhead.BUFFER_TIME_HIGH)
        th.commanded_pos = list(start) + [0.]
        th.max_velocity, th.max_accel, th.max_accel_cap = 500., 10000., cap
        th.min_cruise_ratio, th.square_corner_velocity = .5, 5.
        th._calc_junction_deviation()
        th.check_stall_time, th.print_stall = 0., 0
        th.can_pause = self.paced
        th.need_check_pause = -1.
        th.print_time = 0.
        th.special_queuing_state = "NeedPrime"
        th.priming_timer = None
        th.planned_stop_cb, th.planned_primed_time = None, 0.
        th.motion_queuing = self._motion_queuing()
        th.motion_queuing.register_flush_callback(th._handle_step_flush, can_add_trapq=True)
        th.trapq = object()
        th.trapq_append = self.trapq_append
        th.Coord = tuple
        th.extra_axes, th.extra_axes_status = [Extruder()], {}
        th.kin = Kinematics(limits)
        th.e_accumulator, th.e_enable, th.e_d = 0., False, .01
        return th

    # Klipper's printer
    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return {"toolhead": self.toolhead, "gcode": self.gcode, "configfile": self.configfile,
                "input_shaper": self.input_shaper}.get(name, default)

    def send_event(self, event, *params):
        self.events.append(event)

    def invoke_async_shutdown(self, msg, details=None):
        self.shutdowns.append(msg)

    def invoke_shutdown(self, msg, details=None):
        self.shutdowns.append(msg)

    def chelper_append(self):
        """The function chelper's FFI gives as trapq_append."""
        return self.trapq_append

    # chelper's trapq_append
    def trapq_append(self, tq, *args):
        assert tq is self.toolhead.trapq
        self.segments.append(tuple(float(a) for a in args))

    def generate_steps(self, ssm, flush_time, step_gen_time, clear_history_time, partial):
        end, end_v = queued_end(self.segments)
        if abs(end_v) > 1e-6 and step_gen_time + motion_queuing.SDS_CHECK_TIME > end + 1e-9:
            self.violations.append((step_gen_time, end, end_v))
        return 0

    def est(self):
        return self.mcu.estimated_print_time(self.reactor.now)


# ---------------------------------------------------------------- the library

class FakeState:
    def __init__(self, words):
        self.words = words
        self.steps = None


class FakeFFI:
    """vo_klippy's FFI and chelper's, sharing addresses as handles into one table."""

    def __init__(self):
        self.handles = {}

    def new(self, ctype, init=None):
        if ctype == "uint64_t[]":
            return FakeState(init)
        if ctype == "struct vo_sweep_args *":
            return types.SimpleNamespace(seq=None, count=0, start_pos=[0.] * 3, dir=[0.] * 3, end_accel=0.)
        if ctype == "struct vo_sweep_bounds *":
            return types.SimpleNamespace(min_pos=[0.] * 3, max_pos=[0.] * 3, max_v=0., max_accel=0., test_accel=0.)
        if ctype == "struct vo_sweep_out *":
            return types.SimpleNamespace(end_time=0., end_pos=[0.] * 3, end_v=0., freq=0., new_hz=0, done=0)
        raise AssertionError(ctype)

    def from_buffer(self, ctype, buf):
        assert ctype == "double[]"
        return buf

    def cast(self, ctype, value):
        if ctype == "uintptr_t":
            address = len(self.handles) + 1
            self.handles[address] = value
            return address
        assert ctype in ("vo_trapq_append_fn", "void *"), ctype
        return self.handles[value]


class Step:
    """One test entry as the planner appends it, or the test's final stop."""

    def __init__(self, segments, duration, end_pos, end_v, freq, new_hz):
        self.segments, self.duration = segments, duration
        self.end_pos, self.end_v, self.freq, self.new_hz = end_pos, end_v, freq, new_hz


def _segment(pos, direction, d, start_v, end_v, accel, kind):
    """A move of d along the direction as the toolhead's set_junction times it: (duration, args after print_time),
    or None for a move the toolhead drops."""
    move_d = abs(d)
    if move_d < .000000001:
        return None
    sign = 1. if d > 0. else -1.
    axes_r = [sign * c for c in direction]
    if kind == "accel":
        times, cruise_v = (move_d / ((start_v + end_v) * .5), 0., 0.), end_v
    elif kind == "decel":
        times, cruise_v = (0., 0., move_d / ((start_v + end_v) * .5)), start_v
    else:
        times, cruise_v = (0., move_d / start_v, 0.), start_v
    return sum(times), (*times, *pos, *axes_r, start_v, cruise_v, accel)


def plan(seq, start, direction, end_accel):
    """Stock run_test's motion as the library plans it: each entry at its acceleration from abs(last_v) to abs(v),
    split at zero where it changes direction, dwells at rest, and the final stop at end_accel."""
    steps = []
    pos = list(start)
    last_v = last_t = last_freq = 0.
    accel_now = end_accel

    def move(segments, d, start_v, end_v, accel, kind):
        seg = _segment(pos, direction, d, start_v, end_v, accel, kind)
        if seg is not None:
            segments.append(seg)
        for i in range(3):
            pos[i] += direction[i] * d

    for next_t, accel, freq in seq:
        t_seg = next_t - last_t
        abs_last_v = abs(last_v)
        segments = []
        if abs(accel) < 0.000001:
            v = last_v
            if abs(v) < 0.000001:
                steps.append(Step([], t_seg, list(pos), 0., freq, False))
                last_t, last_freq = next_t, freq
                continue
            move(segments, v * t_seg, abs(v), abs(v), accel_now, "cruise")
        else:
            accel_now = abs(accel)
            v = last_v + accel * t_seg
            if abs(v) < 0.000001:
                v = 0.
            half_inv_accel = .5 / accel
            d = (v * v - last_v * last_v) * half_inv_accel
            if v * last_v < 0:
                d_decel = -last_v * last_v * half_inv_accel
                move(segments, d_decel, abs_last_v, 0., accel_now, "decel")
                move(segments, d - d_decel, 0., abs(v), accel_now, "accel")
            elif abs(v) > abs_last_v:
                move(segments, d, abs_last_v, abs(v), accel_now, "accel")
            else:
                move(segments, d, abs_last_v, abs(v), accel_now, "decel")
        steps.append(Step(segments, sum(s[0] for s in segments), list(pos), v, freq,
                          math.floor(freq) > math.floor(last_freq)))
        last_t, last_v, last_freq = next_t, v, freq
    segments = []
    if last_v:
        move(segments, .5 * last_v * abs(last_v) / end_accel, abs(last_v), 0., end_accel, "decel")
    steps.append(Step(segments, sum(s[0] for s in segments), list(pos), 0., last_freq, False))
    return steps


def plan_bounds(seq, start, direction, end_accel):
    steps = plan(seq, start, direction, end_accel)
    points = [list(start)] + [step.end_pos for step in steps]
    for step in steps:
        for seg in step.segments:
            points.append(list(seg[1][3:6]))
    max_v = max([abs(step.end_v) for step in steps] + [0.])
    max_accel = max([abs(accel) for _, accel, _ in seq] + [0.])
    return ([min(p[i] for p in points) for i in range(3)], [max(p[i] for p in points) for i in range(3)],
            max_v, max_accel)


def bounds_accel(seq, start, direction, end_accel):
    """The library's bounds.max_accel: the test's largest acceleration, or the final stop's when it stops from
    speed."""
    stop = end_accel if plan(seq, start, direction, end_accel)[-1].segments else 0.
    return max(plan_bounds(seq, start, direction, end_accel)[3], stop)


class FakeSweepLib:
    """vo_klippy.so's sweep functions in Python, with the ABI's semantics: at least one entry a call, stopping after
    an entry that reaches a whole hertz, once max_duration of test time is appended, or when done."""

    def __init__(self, machine, init_result=0):
        self.machine = machine
        self.init_result = init_result
        self.appends = []
        self.stops = []

    def vo_sweep_bytes(self):
        return 256

    def vo_sweep_init(self, state, nbytes, a, bounds):
        assert nbytes <= 8 * state.words
        if self.init_result:
            return self.init_result
        seq = list(a.seq)
        assert len(seq) == 3 * a.count
        entries = [tuple(seq[i:i + 3]) for i in range(0, len(seq), 3)]
        state.steps = plan(entries, list(a.start_pos), list(a.dir), a.end_accel)
        state.direction = list(a.dir)
        state.index, state.done = 0, False
        state.pos, state.v = list(a.start_pos), 0.
        bounds.min_pos, bounds.max_pos, bounds.max_v, bounds.test_accel = plan_bounds(
            entries, list(a.start_pos), list(a.dir), a.end_accel)
        bounds.max_accel = bounds_accel(entries, list(a.start_pos), list(a.dir), a.end_accel)
        return 0

    def vo_sweep_append(self, state, tq, append, print_time, max_duration, out):
        assert not state.done
        self.appends.append((print_time, self.machine.est()))
        t, test_time = print_time, 0.
        while True:
            step = state.steps[state.index]
            state.index += 1
            for duration, args in step.segments:
                append(tq, t, *args)
                t += duration
            if not step.segments:
                t += step.duration
            test_time += step.duration
            state.pos, state.v = step.end_pos, step.end_v
            out.freq, out.new_hz = step.freq, int(step.new_hz)
            state.done = state.index == len(state.steps)
            if step.new_hz or state.done or test_time >= max_duration:
                break
        out.end_time, out.end_pos, out.end_v, out.done = t, list(state.pos), state.v, int(state.done)
        return 0

    def vo_sweep_stop(self, state, tq, append, print_time, accel, out):
        self.stops.append((print_time, accel))
        t = print_time
        if not state.done and abs(state.v) >= 0.000001:
            d = .5 * state.v * abs(state.v) / accel
            seg = _segment(state.pos, state.direction, d, abs(state.v), 0., accel, "decel")
            if seg is not None:
                append(tq, t, *seg[1])
                t += seg[0]
            state.pos = [p + c * d for p, c in zip(state.pos, state.direction)]
        state.v, state.done = 0., True
        out.end_time, out.end_pos, out.end_v, out.new_hz, out.done = t, list(state.pos), 0., 0, 1
        return 0


# ---------------------------------------------------------------- running a test

def sweep(freq_start=5., freq_end=20., hz_per_sec=2., is_z=False, **params):
    """A real SweepingVibrationsTestGenerator's sequence, with [resonance_tester]'s defaults, from its Python loop."""
    generator = resonance_tester.SweepingVibrationsTestGenerator(Config())
    generator.prepare_test(GCmd({"FREQ_START": freq_start, "FREQ_END": freq_end, "HZ_PER_SEC": hz_per_sec,
                                 **params}), is_z)
    return generator.gen_test()


def run(machine, test_seq, lib=None, direction=(1., 0., 0.), on_frequency=None, gcmd=None):
    """run_test on the machine, through vo_klippy.so's stand-in `lib` (None for a printer without the library)."""
    executor = resonance_tester.ResonanceTestExecutor(Config(machine))
    executor.on_frequency = on_frequency
    if lib is None:
        loaded = None
    elif isinstance(lib, FakeSweepLib):
        machine.ffi = FakeFFI()
        loaded = (machine.ffi, lib)
    else:
        loaded = lib
    chelper_lib = types.SimpleNamespace(trapq_append=machine.chelper_append())
    vo = vo_klippy_without_library("vo_test_vo_klippy_run", loaded)
    chelper = types.SimpleNamespace(get_ffi=lambda: (machine.ffi, chelper_lib))
    gcmd = gcmd or GCmd()
    with mock.patch.object(resonance_tester, "vo_klippy", vo), mock.patch.object(resonance_tester, "chelper", chelper):
        executor.run_test(test_seq, resonance_tester.TestAxis(vib_dir=direction), gcmd)
    return gcmd


def frequency_marks(machine):
    """on_frequency as vo_resonance_sweep's TestProgress.mark takes it: the print time at the end of the moves
    queued so far, from the toolhead's lookahead callback."""
    marks = []

    def mark(freq):
        machine.toolhead.register_lookahead_callback(lambda print_time: marks.append((print_time, freq)))
    return marks, mark


def stock_marks(test_seq, t0):
    """Where stock's on_frequency points are: the end of each entry that reaches a whole hertz."""
    marks, last_freq = [], 0.
    for next_t, accel, freq in test_seq:
        if abs(accel) >= 0.000001 and math.floor(freq) > math.floor(last_freq):
            marks.append((t0 + next_t, freq))
        last_freq = freq
    return marks


# Where the planner and stock may differ. At a direction change stock's lookahead leaves up to about 3e-4 mm/s rather
# than 0, because a move's direction rounds to a hair off the reverse of the last one's, and the planner stops there.
# Each such move takes up to about 4e-7 s less in stock, so print times drift apart by up to about 7e-6 s over these
# sweeps. Positions and directions match.
STOCK_TOLERANCES = {"time_tol": 2e-5, "pos_tol": 1e-8, "v_tol": 5e-4}


class NativeRunTests(unittest.TestCase):
    def assert_marks(self, got, expected, tolerance=STOCK_TOLERANCES["time_tol"]):
        self.assertEqual([f for _, f in got], [f for _, f in expected])
        for (t, _), (want, _) in zip(got, expected):
            self.assertAlmostEqual(t, want, delta=tolerance)

    def test_the_library_runs_the_whole_test_and_keeps_the_queue_as_stock_does(self):
        """The motion is appended a tenth of a second at a time, never more than the toolhead's 2.5 s ahead once
        primed, and step generation never catches up with it. The trapq ends at rest, and the toolhead's lookahead,
        limits, and input shaping are as stock leaves them."""
        machine = Machine()
        lib = FakeSweepLib(machine)
        test_seq = sweep()
        gcmd = run(machine, test_seq, lib)
        self.assertEqual((machine.violations, lib.stops, machine.shutdowns), ([], [], []))
        expected = [seg[1] for step in plan(test_seq, [100., 100., 10.], [1., 0., 0.], 10000.)
                    for seg in step.segments]
        self.assertEqual(len(machine.segments), len(expected))
        for got, want in zip(machine.segments, expected):
            self.assertEqual(got[1:], want)
        # Contiguous, so the trapq never stands still at speed
        for before, after in zip(machine.segments, machine.segments[1:]):
            self.assertAlmostEqual(queued_end([before])[0], after[0], delta=1e-9)
        end, end_v = queued_end(machine.segments)
        self.assertAlmostEqual(end_v, 0., delta=1e-9)
        th = machine.toolhead
        self.assertEqual(th.special_queuing_state, "NeedPrime")
        self.assertFalse(th.planned_motion_active())
        self.assertAlmostEqual(th.print_time, end, delta=1e-9)
        for got, want in zip(th.commanded_pos, segment_end_pos(machine.segments[-1])):
            self.assertAlmostEqual(got, want, delta=1e-9)
        self.assertTrue(th.lookahead.is_empty())
        leads = [print_time - est for print_time, est in lib.appends]
        test_time = test_seq[-1][0]
        # A call ends at the first entry boundary past NATIVE_APPEND_TIME
        longest = max(b[0] - a[0] for a, b in zip([(0.,)] + test_seq, test_seq))
        self.assertGreaterEqual(len(leads), test_time / (resonance_tester.NATIVE_APPEND_TIME + longest))
        self.assertLessEqual(max(leads[len(leads) // 2:]), toolhead.BUFFER_TIME_HIGH + 1e-9)
        self.assertLess(max(leads), toolhead.BUFFER_TIME_START + toolhead.BUFFER_TIME_HIGH
                        + 2 * resonance_tester.NATIVE_APPEND_TIME)
        self.assertEqual(machine.gcode.scripts[-1], "SET_VELOCITY_LIMIT VELOCITY=500.000 ACCEL=10000.000"
                                                    " MINIMUM_CRUISE_RATIO=0.500")
        self.assertEqual((th.max_velocity, th.max_accel, th.min_cruise_ratio), (500., 10000., .5))
        self.assertTrue(machine.input_shaper.enabled)
        self.assertIn("Re-enabled [input_shaper]", gcmd.responses)

    def test_an_infinite_speed_limit_in_the_config_is_put_back(self):
        """printer.cfg can set max_velocity to inf, which SET_VELOCITY_LIMIT refuses, so putting it back with the
        command would end the test with an error and input shaping off."""
        for native in (True, False):
            with self.subTest(native=native):
                machine = Machine()
                machine.toolhead.max_velocity = math.inf
                run(machine, sweep(5., 7.), FakeSweepLib(machine) if native else None)
                th = machine.toolhead
                self.assertEqual((th.max_velocity, th.max_accel, th.min_cruise_ratio), (math.inf, 10000., .5))
                self.assertTrue(machine.input_shaper.enabled)

    def test_frequencies_are_marked_at_stocks_print_times(self):
        """The step-loss monitor places a slip by the print time each whole hertz starts at. The library path marks
        the end of the entry that reaches it, where stock's lookahead callback marks it, and says each frequency as
        stock does."""
        test_seq = sweep()
        machine = Machine()
        marks, mark = frequency_marks(machine)
        gcmd = run(machine, test_seq, FakeSweepLib(machine), on_frequency=mark)
        expected = stock_marks(test_seq, machine.segments[0][0])
        self.assertGreaterEqual(len(expected), 15)
        self.assert_marks(marks, expected)
        self.assertEqual([r for r in gcmd.responses if r.startswith("Testing")],
                         ["Testing frequency %.0f Hz" % (f,) for _, f in expected])
        stock = Machine()
        stock_got, stock_mark = frequency_marks(stock)
        run(stock, test_seq, None, on_frequency=stock_mark)
        self.assert_marks(stock_got, stock_marks(test_seq, stock.segments[0][0]))

    def test_a_test_that_would_leave_the_limits_is_refused_before_it_moves(self):
        """Stock refuses at the move that leaves the limits, partway through the test, and leaves the test's limits
        set. The library path refuses before the toolhead moves or anything changes, counting the distance a stop
        the toolhead makes during the test can carry it."""
        test_seq = sweep()
        low, high, max_v, max_accel = plan_bounds(test_seq, [100., 100., 10.], [1., 0., 0.], 10000.)
        stop_d = max_v ** 2 / (2. * max_accel)
        self.assertGreater(stop_d, .01)
        cases = {"the test itself": (low[0] + .5 * (high[0] - low[0]), high[0] + 1.),
                 "a stop during it": (low[0] - 2. * stop_d, high[0] + .5 * stop_d)}
        for name, x_limits in cases.items():
            with self.subTest(name):
                machine = Machine(limits=(x_limits, (0., 200.)))
                lib = FakeSweepLib(machine)
                with self.assertRaisesRegex(CommandError, "Move out of range"):
                    run(machine, test_seq, lib)
                self.assertEqual((machine.segments, lib.appends, machine.gcode.scripts), ([], [], []))
                self.assertTrue(machine.input_shaper.enabled)
                self.assertEqual(machine.toolhead.special_queuing_state, "NeedPrime")
        machine = Machine(limits=((low[0] - 1.01 * stop_d, high[0] + 1.01 * stop_d), (0., 200.)))
        run(machine, test_seq, FakeSweepLib(machine))
        self.assertTrue(machine.segments)

    def test_a_stall_stops_the_toolhead_and_ends_the_test_with_an_error(self):
        """When Klippy is held long enough for step generation to reach the end of the queued motion, the toolhead
        appends the planner's stop before those steps are generated, and the test ends with an error once the limits
        and input shaping are back."""
        machine = Machine()
        lib = FakeSweepLib(machine)

        def stall(freq):
            if freq >= 14. and not lib.stops:
                machine.reactor.now += 3.
        with self.assertRaises(CommandError) as raised:
            run(machine, sweep(), lib, on_frequency=stall)
        self.assertEqual(str(raised.exception), resonance_tester.NATIVE_STOPPED)
        self.assertEqual(machine.violations, [])
        self.assertEqual(len(lib.stops), 1)
        stop_time, stop_accel = lib.stops[0]
        self.assertEqual(stop_accel, plan_bounds(sweep(), [100., 100., 10.], [1., 0., 0.], 10000.)[3])
        last = machine.segments[-1]
        self.assertAlmostEqual(last[0], stop_time, delta=1e-9)
        self.assertEqual(last[12], stop_accel)
        end, end_v = queued_end(machine.segments)
        self.assertAlmostEqual(end_v, 0., delta=1e-9)
        th = machine.toolhead
        self.assertEqual(th.special_queuing_state, "NeedPrime")
        self.assertFalse(th.planned_motion_active())
        self.assertAlmostEqual(th.print_time, end, delta=1e-9)
        for got, want in zip(th.commanded_pos, segment_end_pos(last)):
            self.assertAlmostEqual(got, want, delta=1e-9)
        self.assertTrue(machine.input_shaper.enabled)
        self.assertTrue(machine.gcode.scripts[-1].endswith("MINIMUM_CRUISE_RATIO=0.500"))

    def test_without_the_library_or_where_it_cannot_plan_the_stock_loop_runs(self):
        """QIDI's Klipper and a library that fails to load run stock's moves. So do tests along Z, tests whose
        acceleration QIDI's cap lowers, and a test the library refuses to plan."""
        cases = {
            "no library": dict(lib=None),
            "along Z": dict(direction=(0., 0., 1.), is_z=True),
            "planner error": dict(init_result=-4),
            "acceleration over the cap": dict(cap=500.),
            "toolhead without planned motion": dict(no_api=True),
        }
        for name, case in cases.items():
            with self.subTest(name):
                machine = Machine(cap=case.get("cap", 20000.))
                if case.get("no_api"):
                    machine.toolhead.begin_planned_motion = None
                lib = FakeSweepLib(machine, case.get("init_result", 0))
                test_seq = sweep(5., 7., is_z=case.get("is_z", False))
                logs = self.assertLogs(level="ERROR") if "init_result" in case else contextlib.nullcontext()
                with logs:
                    run(machine, test_seq, case.get("lib", lib), direction=case.get("direction", (1., 0., 0.)))
                self.assertEqual(lib.appends, [])
                self.assertTrue(machine.segments)
                self.assertEqual(machine.violations, [])
                self.assertTrue(machine.input_shaper.enabled)


class PlannedMotionTests(unittest.TestCase):
    """The toolhead's planned motion, with a planner that appends one segment at a time."""

    def begin(self, stop=True):
        machine = Machine()
        th = machine.toolhead
        calls = []

        def stop_cb():
            calls.append(th.print_time)
            if not stop:
                return None
            # A 0.05 s stop from 20 mm/s along X, at 400 mm/s^2
            x, y, z = th.commanded_pos[:3]
            th.trapq_append(th.trapq, th.print_time, 0., 0., .05, x, y, z, 1., 0., 0., 20., 20., 400.)
            return th.print_time + .05, [x + .5, y, z]
        start = th.begin_planned_motion(stop_cb)
        return machine, th, start, calls

    def move(self, th, duration=.1):
        """A planner's cruise along X at 20 mm/s, appended at the end of the queue."""
        x, y, z = th.commanded_pos[:3]
        th.trapq_append(th.trapq, th.print_time, 0., duration, 0., x, y, z, 1., 0., 0., 20., 20., 400.)
        return th.note_planned_motion(th.print_time + duration, [x + 20. * duration, y, z])

    def test_begin_queues_the_lookahead_first_and_starts_where_a_first_move_would(self):
        machine = Machine()
        th = machine.toolhead
        th.manual_move([110., None, None], 50.)
        start = th.begin_planned_motion(lambda: None)
        self.assertEqual(len(machine.segments), 1)
        self.assertTrue(th.lookahead.is_empty())
        self.assertEqual(th.special_queuing_state, "")
        self.assertAlmostEqual(start, queued_end(machine.segments)[0], delta=1e-12)
        idle = Machine()
        self.assertEqual(idle.toolhead.begin_planned_motion(lambda: None),
                         idle.est() + toolhead.BUFFER_TIME_START)

    def test_nothing_pauses_until_the_queue_is_primed(self):
        """A pause with less than BUFFER_TIME_HIGH queued lets step generation reach the end and stop the motion."""
        machine, th, start, calls = self.begin()
        for _ in range(20):
            self.assertFalse(self.move(th))
        self.assertEqual(machine.pauses, 0)
        primed = [self.move(th) for _ in range(20)]
        self.assertEqual(primed[-10:], [True] * 10)
        self.assertGreater(machine.pauses, 0)
        self.assertEqual((machine.violations, calls), ([], []))
        self.assertLessEqual(th.print_time - machine.est(), toolhead.BUFFER_TIME_HIGH + .1)

    def test_leaving_the_main_state_stops_the_motion_first(self):
        """A dwell, a wait, a flush of the steps, or a move made during planned motion appends the stop first, so the
        trapq never ends at speed, and a move starts where the stop ends."""
        actions = {
            "dwell": lambda th: th.dwell(.2),
            "wait": lambda th: th.wait_moves(),
            "flush": lambda th: th.flush_step_generation(),
            "move": lambda th: th.manual_move([90., None, None], 50.),
            "end": lambda th: th.end_planned_motion(),
        }
        for name, action in actions.items():
            with self.subTest(name):
                machine, th, start, calls = self.begin()
                for _ in range(30):
                    self.move(th)
                queued = th.print_time
                action(th)
                self.assertEqual(calls, [queued])
                self.assertFalse(th.planned_motion_active())
                self.assertEqual(machine.violations, [])
                stop = machine.segments[30]
                self.assertEqual((stop[0], stop[3]), (queued, .05))
                if name == "move":
                    th.flush_step_generation()
                    self.assertEqual(machine.segments[31][4], stop[4] + .5)
                else:
                    self.assertEqual(len(machine.segments), 31)
                    self.assertEqual(th.special_queuing_state, "NeedPrime")
                th.end_planned_motion()
                self.assertEqual(len(calls), 1)

    def test_motion_that_ends_at_rest_ends_without_a_stop(self):
        machine, th, start, calls = self.begin(stop=False)
        x, y, z = th.commanded_pos[:3]
        th.trapq_append(th.trapq, th.print_time, 0., 0., .05, x, y, z, 1., 0., 0., 20., 20., 400.)
        th.note_planned_motion(th.print_time + .05, [x + .5, y, z])
        th.end_planned_motion()
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(machine.segments), 1)
        self.assertEqual(th.special_queuing_state, "NeedPrime")

    def test_a_stop_that_fails_shuts_klipper_down(self):
        """Steps past a trapq that ends at speed would stop the toolhead at once, so a planner that can't append its
        stop shuts Klipper down."""
        machine = Machine()
        th = machine.toolhead

        def stop_cb():
            raise RuntimeError("vo_sweep_stop returned -8")
        th.begin_planned_motion(stop_cb)
        with self.assertLogs(level="ERROR"), self.assertRaises(RuntimeError):
            th.end_planned_motion()
        self.assertEqual(len(machine.shutdowns), 1)


# ---------------------------------------------------------------- the real library


def compare_segments(test, stock, native, time_tol, pos_tol, v_tol):
    """Each trapq segment's print time, phase times, start, direction, speeds and acceleration agree."""
    test.assertEqual(len(native), len(stock))
    # (absolute, relative) for the print time and phase times, start, direction, and speeds and acceleration
    tolerances = [(time_tol, 0.)] * 4 + [(pos_tol, 0.)] * 3 + [(1e-9, 0.)] * 3 + [(v_tol, 1e-9)] * 3
    for i, (want, got) in enumerate(zip(stock, native)):
        for field, (a, b, (abs_tol, rel_tol)) in enumerate(zip(want, got, tolerances)):
            if not math.isclose(a, b, rel_tol=rel_tol, abs_tol=abs_tol):
                test.fail("segment %d field %d: stock %r, library %r" % (i, field, want, got))


def cross_check(test, lib_for, time_tol, pos_tol, v_tol):
    """Stock run_test's moves through the real ToolHead and LookAheadQueue, against the library path's, on real
    sweeps along X and a diagonal."""
    for direction in ((1., 0., 0.), (1., 1., 0.)):
        for freqs in ((5., 40.), (40., 60.)):
            with test.subTest(direction=direction, freqs=freqs):
                test_seq = sweep(*freqs)
                stock = Machine(paced=False, input_shaper=False)
                run(stock, test_seq, None, direction=direction)
                stock.toolhead.wait_moves()
                native = Machine(paced=False, input_shaper=False)
                lib = lib_for(native)
                run(native, test_seq, lib, direction=direction)
                test.assertEqual(native.toolhead.special_queuing_state, "NeedPrime")
                test.assertGreater(len(stock.segments), 100)
                compare_segments(test, stock.segments, native.segments, time_tol, pos_tol, v_tol)
                for a, b in zip(stock.toolhead.commanded_pos, native.toolhead.commanded_pos):
                    test.assertAlmostEqual(a, b, delta=pos_tol)


class TestSeqTests(unittest.TestCase):
    """vo_klippy.TestSeq reads as the list of tuples the generators return."""

    def test_reads_as_the_list(self):
        entries = sweep(5., 9.)
        test_seq = resonance_tester.vo_klippy.TestSeq(array.array('d', itertools.chain.from_iterable(entries)))
        self.assertEqual(len(test_seq), len(entries))
        self.assertEqual(list(test_seq), entries)
        self.assertEqual((test_seq[0], test_seq[-1], test_seq[3]), (entries[0], entries[-1], entries[3]))
        self.assertEqual(test_seq[2:7], entries[2:7])
        with self.assertRaises(IndexError):
            test_seq[len(entries)]
        for tau in (0., entries[4][0], (entries[9][0] + entries[10][0]) / 2.):
            self.assertEqual(bisect.bisect_left(test_seq, (tau,)), bisect.bisect_left(entries, (tau,)))
        self.assertEqual(max([abs(a) for _, a, _ in test_seq]), max([abs(a) for _, a, _ in entries]))

    def test_the_planner_reads_its_array_in_place(self):
        machine = Machine(paced=False, input_shaper=False)
        lib = FakeSweepLib(machine)
        machine.ffi = FakeFFI()
        chelper = types.SimpleNamespace(get_ffi=lambda: (machine.ffi, types.SimpleNamespace(
            trapq_append=machine.chelper_append())))
        test_seq = resonance_tester.vo_klippy.TestSeq(array.array('d', itertools.chain.from_iterable(sweep(5., 9.))))
        with mock.patch.object(resonance_tester, "chelper", chelper):
            native = resonance_tester.NativeSweep(machine.ffi, lib, machine.toolhead, test_seq, [100., 100., 10.],
                                                  [1., 0., 0.], 10000.)
        self.assertIs(native.seq, test_seq.flat)


class FakeLibraryTests(unittest.TestCase):
    def test_the_stand_in_moves_as_stock_does(self):
        """FakeSweepLib plans stock's moves, so the tests above hold the library path to stock's motion."""
        cross_check(self, FakeSweepLib, **STOCK_TOLERANCES)


def _host_library():
    # scripts/check_vo_services.py sets VO_KLIPPY_LIB, and a cross-check it asks for can't pass by being skipped
    if not os.environ.get("VO_KLIPPY_LIB"):
        return None
    import cffi  # noqa: F401
    return load_vo_klippy("vo_test_vo_klippy_host_sweep")


HOST_LOADER = _host_library()


class HostLibrary:
    """vo_klippy.so itself, appending through a cffi callback that records the segments as chelper's trapq_append
    would receive them."""

    def __init__(self, loaded, machine):
        self.loaded = loaded
        ffi, lib = loaded
        machine.ffi = ffi
        machine.toolhead.trapq = ffi.new("uint64_t[1]")
        self.callback = ffi.callback("vo_trapq_append_fn",
                                     lambda tq, *args: machine.segments.append(tuple(float(a) for a in args)))
        machine.chelper_append = lambda: self.callback


@unittest.skipIf(HOST_LOADER is None, "needs VO_KLIPPY_LIB naming a host build of vo_klippy and cffi")
class HostLibraryTests(unittest.TestCase):
    def test_the_library_moves_as_stock_does(self):
        """vo_klippy.so's sweep appends stock run_test's trapq segments, within STOCK_TOLERANCES."""
        loaded = HOST_LOADER.get_lib()
        self.assertIsNotNone(loaded, "VO_KLIPPY_LIB is set, so the library must load")
        cross_check(self, lambda machine: HostLibrary(loaded, machine).loaded, **STOCK_TOLERANCES)

    def test_the_bounds_hold_the_whole_test(self):
        """The range check and the toolhead's stop take the library's bounds, so they must hold every position and
        speed of the test, and the stop is as hard as the test's hardest acceleration."""
        loaded = HOST_LOADER.get_lib()
        machine = Machine(paced=False, input_shaper=False)
        HostLibrary(loaded, machine)
        chelper = types.SimpleNamespace(get_ffi=lambda: (machine.ffi, types.SimpleNamespace(
            trapq_append=machine.chelper_append())))
        for direction in ((1., 0., 0.), (-.6, .8, 0.)):
            with self.subTest(direction=direction):
                test_seq = sweep()
                with mock.patch.object(resonance_tester, "chelper", chelper):
                    native = resonance_tester.NativeSweep(loaded[0], loaded[1], machine.toolhead, test_seq,
                                                          [100., 100., 10.], direction, 10000.)
                low, high, max_v, max_accel = plan_bounds(test_seq, [100., 100., 10.], direction, 10000.)
                b = native.bounds
                for i in range(3):
                    self.assertLessEqual(b.min_pos[i], low[i] + 1e-8)
                    self.assertGreaterEqual(b.max_pos[i], high[i] - 1e-8)
                self.assertGreaterEqual(b.max_v, max_v - 1e-9)
                self.assertAlmostEqual(b.max_accel, bounds_accel(test_seq, [100., 100., 10.], direction, 10000.),
                                       delta=1e-9)
                self.assertEqual((native.test_accel, native.stop_accel), (max_accel, max_accel))
                self.assertAlmostEqual(native.max_velocity, max_v, delta=1e-9)

    def test_the_library_makes_the_generators_sequence(self):
        """vo_sweep_generate makes the doubles SweepingVibrationsTestGenerator's Python loop makes, bit for bit."""
        cases = ({}, {"SWEEPING_PERIOD": 0.}, {"SWEEPING_ACCEL": 250., "SWEEPING_PERIOD": .7},
                 {"FREQ_START": 1., "FREQ_END": 300., "HZ_PER_SEC": 2.}, {"FREQ_START": 12.5, "FREQ_END": 12.5},
                 {"FREQ_START": 5., "FREQ_END": 133.33, "HZ_PER_SEC": 1., "ACCEL_PER_HZ": 75.})
        for params in cases:
            with self.subTest(params=params):
                generator = resonance_tester.SweepingVibrationsTestGenerator(Config())
                generator.prepare_test(GCmd(params), False)
                expected = generator.gen_test()
                vib = generator.vibration_generator
                made = HOST_LOADER.generate_test(vib.freq_start, vib.freq_end, vib.test_accel_per_hz,
                                                 vib.test_hz_per_sec, generator.test_sweeping_accel,
                                                 generator.test_sweeping_period)
                self.assertIsInstance(made, HOST_LOADER.TestSeq)
                self.assertEqual(made.flat.tobytes(),
                                 array.array('d', itertools.chain.from_iterable(expected)).tobytes())
        self.assertIsNone(HOST_LOADER.generate_test(0., 10., 60., 1., 400., 1.2))

    def test_a_made_sequence_moves_as_the_list_does(self):
        loaded = HOST_LOADER.get_lib()
        entries = sweep(5., 40.)
        made = HOST_LOADER.TestSeq(array.array('d', itertools.chain.from_iterable(entries)))
        machines = []
        for test_seq in (entries, made):
            machine = Machine(paced=False, input_shaper=False)
            run(machine, test_seq, HostLibrary(loaded, machine).loaded)
            machines.append(machine)
        self.assertGreater(len(machines[0].segments), 100)
        self.assertEqual(machines[0].segments, machines[1].segments)


if __name__ == "__main__":
    unittest.main()
