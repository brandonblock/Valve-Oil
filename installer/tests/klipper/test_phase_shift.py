"""Valve Oil's Klipper shifts step timing per stepper for phase correction, and only where it is asked to.

klipper/klippy/chelper/phase_shift.c carries klipper-phase-correction's phase_sk.c math (tetsu97, pinned f1fda56) as a
position filter that itersolve applies. These tests build the filter, itersolve and trapq with the host's C compiler and
check what reaches step generation:
- the shift against upstream's formula, its fade-in and fade-out, direction tables, speed tables and mute
- a muted filter and zero tables give the same step times as no filter
- a filter's velocity is the same on both sides of a move junction (upstream issue #9, where a jump at a junction put two
  steps on one clock tick and stopped Klipper with "Invalid sequence")
- the filter extends the post-active window and moves with the stepper's kinematics
Batch-mode step streams through the whole Klipper are in test_phase_shift_steps.py."""
from __future__ import annotations

import ctypes
import math
import random
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from installer.tests.helpers import FIXTURES_ROOT, REPO_ROOT

CHELPER = REPO_ROOT / "klipper/klippy/chelper"
HARNESS = FIXTURES_ROOT / "phase_shift/harness.c"
CC = shutil.which("cc") or shutil.which("gcc")
PERIOD = 0.8                    # mm, 4 full steps at 40 mm per turn and 200 steps
K = 2 * math.pi / PERIOD        # rad per mm
STEP_DIST = PERIOD / 128        # 32 microsteps
D = ctypes.c_double
P = ctypes.c_void_p


def build(directory: Path) -> ctypes.CDLL:
    out = directory / "harness.so"
    subprocess.run([CC, "-O2", "-shared", "-fPIC", "-w", "-I", str(CHELPER), "-o", str(out), str(HARNESS),
                    str(CHELPER / "trapq.c"), str(CHELPER / "kin_cartesian.c"), str(CHELPER / "phase_shift.c"),
                    "-lm"], check=True, capture_output=True, text=True)
    lib = ctypes.CDLL(str(out))
    for name, res, args in (
            ("phase_shift_alloc", P, []),
            ("phase_shift_free", None, [P]),
            ("phase_shift_limits", None, [ctypes.POINTER(ctypes.c_int)] * 2),
            ("phase_shift_velocity_window", D, []),
            ("phase_shift_set_mute", None, [P, ctypes.c_int]),
            ("phase_shift_set_params", None, [P] + [D] * 8),
            ("phase_shift_set_harmonics", ctypes.c_int, [P, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]),
            ("phase_shift_set_table", ctypes.c_int, [P, ctypes.c_int, ctypes.c_int, ctypes.c_int]
             + [ctypes.POINTER(D)] * 3),
            ("phase_shift_eval", D, [P, D, D]),
            ("phase_shift_install", None, [P, P]),
            ("trapq_alloc", P, []),
            ("trapq_free", None, [P]),
            ("trapq_append", None, [P] + [D] * 13),
            ("cartesian_stepper_alloc", P, [ctypes.c_char]),
            ("itersolve_set_trapq", None, [P, P, D]),
            ("itersolve_set_position", None, [P, D, D, D]),
            ("itersolve_get_commanded_pos", D, [P]),
            ("itersolve_get_gen_steps_post_active", D, [P]),
            ("itersolve_set_position_filter_offset", None, [P, D]),
            ("itersolve_has_position_filter", ctypes.c_int, [P]),
            ("itersolve_move_position_filter", None, [P, P]),
            ("harness_position", D, [P, ctypes.c_int, D]),
            ("harness_generate_steps", ctypes.c_int, [P, D, ctypes.POINTER(D), ctypes.POINTER(ctypes.c_int),
                                                      ctypes.c_int])):
        fn = getattr(lib, name)
        fn.restype = res
        fn.argtypes = args
    return lib


def smoothstep(u: float) -> float:
    if u <= 0.:
        return 0.
    if u >= 1.:
        return 1.
    return u * u * (3. - 2. * u)


def lookup(table: list[tuple[float, float, float]], av: float) -> tuple[float, float]:
    """Upstream's polar interpolation of a speed table, holding the end values."""
    if not table:
        return 0., 0.
    if len(table) == 1 or av <= table[0][0]:
        return table[0][1], table[0][2]
    if av >= table[-1][0]:
        return table[-1][1], table[-1][2]
    j = next(i for i in range(1, len(table)) if av <= table[i][0])
    (v0, m0, p0), (v1, m1, p1) = table[j - 1], table[j]
    u = (av - v0) / (v1 - v0)
    return m0 + u * (m1 - m0), p0 + u * (p1 - p0)


class Profile:
    """One motor's parameters and tables, set on a phase_shift and evaluated with upstream's formula (exact sine)."""

    def __init__(self, harmonics, tables, origin=0., angle0=0., k=K, vmin=1., vfull=5., vfade0=0., vfade1=0.,
                 vband=0.):
        self.harmonics = list(harmonics)
        self.tables = tables            # [dir][slot] -> [(v, mag, pha)]
        self.params = (origin, angle0, k, vmin, vfull, vfade0, vfade1, vband)

    def apply(self, lib, ps) -> None:
        lib.phase_shift_set_params(ps, *self.params)
        hs = (ctypes.c_int * len(self.harmonics))(*self.harmonics)
        assert lib.phase_shift_set_harmonics(ps, len(self.harmonics), hs) == 0
        for d in (0, 1):
            for slot in range(len(self.harmonics)):
                t = self.tables[d][slot]
                arr = D * max(1, len(t))
                assert lib.phase_shift_set_table(ps, d, slot, len(t), arr(*[p[0] for p in t]),
                                                 arr(*[p[1] for p in t]), arr(*[p[2] for p in t])) == 0

    def shift(self, pos: float, v: float) -> float:
        origin, angle0, k, vmin, vfull, vfade0, vfade1, vband = self.params
        av = abs(v)
        if not av > vmin or (vfade1 > vfade0 and av >= vfade1):
            return 0.
        gain = smoothstep((av - vmin) / (vfull - vmin)) if vfull > vmin else 1.
        if vfade1 > vfade0:
            gain *= 1. - smoothstep((av - vfade0) / (vfade1 - vfade0))
        w = smoothstep((v + vband) / (2. * vband)) if vband > 0. else (1. if v > 0. else 0.)
        angle = angle0 + k * (pos - origin)
        total = 0.
        for slot, h in enumerate(self.harmonics):
            for d, wd in ((0, 1. - w), (1, w)):
                if wd > 0.:
                    mag, pha = lookup(self.tables[d][slot], av)
                    total += wd * mag * math.sin(h * angle + pha)
        return gain * total

    def bound(self) -> float:
        """The sine table's error bound for this profile: 1e-6 of the summed magnitudes."""
        return 1e-6 * sum(abs(p[1]) for d in self.tables for t in d for p in t) + 1e-15


def constant(harmonics, mag, pha=0.) -> list[list[list[tuple[float, float, float]]]]:
    return [[[(10., mag, pha)] for _ in harmonics] for _ in (0, 1)]


@unittest.skipIf(CC is None, "no C compiler")
class PhaseShiftTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.lib = build(Path(cls.tmp.name))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def setUp(self) -> None:
        self.ps = self.lib.phase_shift_alloc()
        self.addCleanup(self.lib.phase_shift_free, self.ps)

    def eval(self, pos: float, v: float) -> float:
        return self.lib.phase_shift_eval(self.ps, pos, v)

    def test_limits_match_upstream(self) -> None:
        maxh, nspd = ctypes.c_int(), ctypes.c_int()
        self.lib.phase_shift_limits(ctypes.byref(maxh), ctypes.byref(nspd))
        self.assertEqual((maxh.value, nspd.value), (8, 16))
        self.assertEqual(self.lib.phase_shift_velocity_window(), 0.000020)

    def test_out_of_limits_changes_nothing(self) -> None:
        profile = Profile([4], constant([4], 0.01))
        profile.apply(self.lib, self.ps)
        before = self.eval(0.3, 50.)
        hs = (ctypes.c_int * 9)(*range(1, 10))
        self.assertEqual(self.lib.phase_shift_set_harmonics(self.ps, 9, hs), -1)
        arr = (D * 17)(*range(17))
        for d, slot, n in ((2, 0, 1), (-1, 0, 1), (0, 8, 1), (0, -1, 1), (0, 0, 17), (0, 0, -1)):
            self.assertEqual(self.lib.phase_shift_set_table(self.ps, d, slot, n, arr, arr, arr), -1)
        self.assertEqual(self.eval(0.3, 50.), before)

    def test_shift_matches_upstream_formula(self) -> None:
        rnd = random.Random(97)
        for case in range(40):
            harmonics = rnd.sample([1, 2, 3, 4, 6, 8], rnd.randint(1, 4))
            tables = [[sorted(((rnd.uniform(5., 300.), rnd.uniform(0., 0.02), rnd.uniform(-math.pi, math.pi))
                               for _ in range(rnd.randint(0, 16))), key=lambda p: p[0])
                       for _ in harmonics] for _ in (0, 1)]
            fade = rnd.random() < 0.5
            profile = Profile(harmonics, tables, origin=rnd.uniform(-50., 50.), angle0=rnd.uniform(-7., 7.),
                              k=rnd.choice((K, -K)), vmin=rnd.uniform(0., 2.), vfull=rnd.uniform(2., 10.),
                              vfade0=200. if fade else 0., vfade1=260. if fade else 0.,
                              vband=rnd.choice((0., 3.75)))
            profile.apply(self.lib, self.ps)
            for _ in range(200):
                pos, v = rnd.uniform(-400., 400.), rnd.uniform(-320., 320.)
                self.assertAlmostEqual(self.eval(pos, v), profile.shift(pos, v), delta=profile.bound(),
                                       msg=(case, pos, v))

    def test_zero_at_standstill_and_below_vmin(self) -> None:
        Profile([1, 4], constant([1, 4], 0.01, 0.4), vmin=1., vfull=5.).apply(self.lib, self.ps)
        for v in (0., 0.5, -1., 1., float("nan"), float("inf")):
            self.assertEqual(self.eval(0.137, v), 0., v)
        self.assertNotEqual(self.eval(0.137, 1.0001), 0.)

    def test_fade_in_and_fade_out(self) -> None:
        profile = Profile([4], constant([4], 0.01, 0.4), vmin=1., vfull=5., vfade0=200., vfade1=250.)
        profile.apply(self.lib, self.ps)
        pos = 0.05
        full = 0.01 * math.sin(4 * K * pos + 0.4)
        for v, gain in ((3., 0.5), (5., 1.), (100., 1.), (200., 1.), (225., 0.5), (250., 0.), (300., 0.)):
            self.assertAlmostEqual(self.eval(pos, v), gain * full, delta=1e-8, msg=v)
            self.assertAlmostEqual(self.eval(pos, -v), gain * full, delta=1e-8, msg=-v)
        # the ramps are smooth, with no step in the shift at their ends
        self.assertAlmostEqual(self.eval(pos, 1.001), 0., delta=1e-8)
        self.assertAlmostEqual(self.eval(pos, 249.999), 0., delta=1e-8)

    def test_direction_tables(self) -> None:
        neg, pos_ = [(10., 0.01, 0.0)], [(10., 0.02, 1.0)]
        profile = Profile([2], [[neg], [pos_]])
        profile.apply(self.lib, self.ps)
        x = 0.21
        self.assertAlmostEqual(self.eval(x, 80.), 0.02 * math.sin(2 * K * x + 1.0), delta=1e-8)
        self.assertAlmostEqual(self.eval(x, -80.), 0.01 * math.sin(2 * K * x), delta=1e-8)
        # with a blend band, both tables count near standstill, each fully beyond the band
        Profile([2], [[neg], [pos_]], vband=10.).apply(self.lib, self.ps)
        both = 0.5 * 0.02 * math.sin(2 * K * x + 1.0) + 0.5 * 0.01 * math.sin(2 * K * x)
        w = smoothstep(15. / 20.)
        self.assertAlmostEqual(self.eval(x, 5.), w * 0.02 * math.sin(2 * K * x + 1.0)
                               + (1. - w) * 0.01 * math.sin(2 * K * x), delta=1e-8)
        self.assertNotAlmostEqual(self.eval(x, 5.), both, delta=1e-6)
        self.assertAlmostEqual(self.eval(x, 10.), 0.02 * math.sin(2 * K * x + 1.0), delta=1e-8)
        self.assertAlmostEqual(self.eval(x, -10.), 0.01 * math.sin(2 * K * x), delta=1e-8)

    def test_speed_table_interpolation_holds_its_ends(self) -> None:
        table = [(20., 0.01, 0.0), (100., 0.03, 1.0)]
        Profile([1], [[table], [table]]).apply(self.lib, self.ps)
        x = 0.1
        for v, mag, pha in ((10., 0.01, 0.), (20., 0.01, 0.), (60., 0.02, 0.5), (100., 0.03, 1.), (250., 0.03, 1.)):
            self.assertAlmostEqual(self.eval(x, v), mag * math.sin(K * x + pha), delta=1e-8, msg=v)

    def test_angle_follows_origin_angle0_and_direction(self) -> None:
        Profile([1], constant([1], 0.01), origin=12.4, angle0=0.7, k=-K).apply(self.lib, self.ps)
        for x in (12.4, 12.5, 13.0, -3.0):
            self.assertAlmostEqual(self.eval(x, 50.), 0.01 * math.sin(0.7 - K * (x - 12.4)), delta=1e-8)

    def test_mute(self) -> None:
        Profile([4], constant([4], 0.01, 0.3)).apply(self.lib, self.ps)
        unmuted = self.eval(0.05, 80.)
        self.assertNotEqual(unmuted, 0.)
        self.lib.phase_shift_set_mute(self.ps, 1)
        self.assertEqual(self.eval(0.05, 80.), 0.)
        self.lib.phase_shift_set_mute(self.ps, 0)
        self.assertEqual(self.eval(0.05, 80.), unmuted)


@unittest.skipIf(CC is None, "no C compiler")
class PositionFilterTest(unittest.TestCase):
    """itersolve's position filter on a cartesian X stepper over a trapq."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.lib = build(Path(cls.tmp.name))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def setUp(self) -> None:
        lib = self.lib
        self.ps = lib.phase_shift_alloc()
        self.addCleanup(lib.phase_shift_free, self.ps)
        self.tq = lib.trapq_alloc()
        self.addCleanup(lib.trapq_free, self.tq)
        self.sk = lib.cartesian_stepper_alloc(b"x")
        lib.itersolve_set_trapq(self.sk, self.tq, STEP_DIST)

    def queue(self, moves, start=5.0, print_time=2.0):
        """Queue (move_t, start_v, accel) pieces along +X. Returns their indexes from the first."""
        lib, x, pt = self.lib, start, print_time
        lib.itersolve_set_position(self.sk, start, 0., 0.)
        for move_t, v, a in moves:
            sign = 1. if v > 0. or (v == 0. and a >= 0.) else -1.
            lib.trapq_append(self.tq, pt, move_t, 0., 0., x, 0., 0., sign, 0., 0., sign * v, sign * v, sign * a)
            x += sign * (sign * v + 0.5 * sign * a * move_t) * move_t
            pt += move_t
        return pt

    def position(self, idx: int, t: float) -> float:
        return self.lib.harness_position(self.sk, idx + 1, t)  # move 0 is the null move before the first

    def steps(self, flush_time: float) -> list[tuple[float, int]]:
        times, dirs = (D * 100000)(), (ctypes.c_int * 100000)()
        n = self.lib.harness_generate_steps(self.sk, flush_time, times, dirs, 100000)
        self.assertGreaterEqual(n, 0)
        self.assertLessEqual(n, 100000)
        return list(zip(times[:n], dirs[:n]))

    def install(self, profile: Profile | None) -> None:
        if profile is not None:
            profile.apply(self.lib, self.ps)
        self.lib.phase_shift_install(self.sk, self.ps if profile is not None else None)

    def junctions(self, moves) -> list[float]:
        return [abs(self.position(i, moves[i][0]) - self.position(i + 1, 0.)) for i in range(len(moves) - 1)]

    def busy_profile(self) -> Profile:
        """Speed tables that differ per direction, two harmonics and a blend band, so a different velocity estimate
        gives a different shift (upstream's issue #9 tests)."""
        v = [10., 80., 250.]
        tables = [[list(zip(v, (0.004, 0.012, 0.002), (0.3 * s, 1.4, -2.0))),
                   list(zip(v, (0.001, 0.003, 0.006), (-0.7, 0.2 * s, 2.5)))] for s in (1., -1.)]
        return Profile([1, 2], tables, vband=2.)

    def test_no_filter_is_the_kinematic_position(self) -> None:
        moves = [(0.05, 20., 3000.), (0.2, 170., 0.)]
        self.queue(moves)
        self.assertFalse(self.lib.itersolve_has_position_filter(self.sk))
        for t in (0., 0.00001, 0.01, 0.2):
            self.assertEqual(self.position(1, t), 5. + (20. + 0.5 * 3000. * 0.05) * 0.05 + 170. * t)

    def test_shift_in_a_cruise(self) -> None:
        profile = Profile([4], constant([4], 0.01, 0.3), origin=1.5, angle0=0.2)
        self.install(profile)
        self.lib.itersolve_set_position_filter_offset(self.sk, 1.25)
        self.queue([(0.1, 120., 0.), (0.1, 120., 0.)])
        for idx, t in ((0, 0.00002), (0, 0.05), (1, 0.), (1, 0.00001), (1, 0.07)):
            p = 5. + 120. * (0.1 * idx + t)
            self.assertAlmostEqual(self.position(idx, t), p + profile.shift(p + 1.25, 120.), delta=1e-9)

    def test_velocity_is_continuous_across_junctions(self) -> None:
        self.install(self.busy_profile())
        cases = {
            "accel into cruise": [(0.05, 20., 3000.), (0.2, 170., 0.)],
            "femtosecond cruise piece": [(0.04, 30., 2500.), (5e-15, 130., 0.), (0.1, 130., 0.)],
            "zero-length piece": [(0.04, 30., 2500.), (1e-18, 130., 0.), (0.1, 130., 0.)],
            "corner speed kink": [(0.03, 150., 0.), (0.000005, 60., 0.), (0.03, 60., 0.)],
        }
        for name, moves in cases.items():
            with self.subTest(name):
                self.setUp()
                self.install(self.busy_profile())
                self.queue(moves)
                for jump in self.junctions(moves):
                    self.assertLess(jump, 1e-9)

    def test_no_jump_where_the_window_leaves_the_previous_move(self) -> None:
        self.install(self.busy_profile())
        self.queue([(0.01, 150., 0.), (0.05, 150., 2000.)])
        dt = self.lib.phase_shift_velocity_window()
        self.assertLess(abs(self.position(1, dt - 1e-9) - self.position(1, dt + 1e-9)), 0.01 * PERIOD / 1024)

    def test_first_move_reads_no_further_than_the_queue(self) -> None:
        self.install(self.busy_profile())
        self.queue([(0.02, 0., 3000.)])
        for t in (0., 0.000005, 0.0001):
            self.assertTrue(math.isfinite(self.position(0, t)))

    def test_post_active_window_grows_by_the_velocity_window(self) -> None:
        dt = self.lib.phase_shift_velocity_window()
        self.assertEqual(self.lib.itersolve_get_gen_steps_post_active(self.sk), 0.)
        self.install(Profile([4], constant([4], 0.)))
        self.assertEqual(self.lib.itersolve_get_gen_steps_post_active(self.sk), dt)
        self.install(None)
        self.assertEqual(self.lib.itersolve_get_gen_steps_post_active(self.sk), 0.)
        self.assertFalse(self.lib.itersolve_has_position_filter(self.sk))

    def test_filter_moves_with_the_kinematics(self) -> None:
        other = self.lib.cartesian_stepper_alloc(b"x")
        self.install(Profile([4], constant([4], 0.01)))
        self.lib.itersolve_set_position_filter_offset(self.sk, 3.5)
        self.lib.itersolve_move_position_filter(other, self.sk)
        self.assertTrue(self.lib.itersolve_has_position_filter(other))
        self.assertFalse(self.lib.itersolve_has_position_filter(self.sk))
        self.lib.itersolve_move_position_filter(self.sk, other)
        self.assertTrue(self.lib.itersolve_has_position_filter(self.sk))
        self.assertFalse(self.lib.itersolve_has_position_filter(other))

    OUT_AND_BACK = [(0.04, 0., 3000.), (0.1, 120., 0.), (0.04, 120., -3000.), (0.04, 0., -3000.),
                    (0.1, -120., 0.), (0.04, -120., 3000.)]

    def run_steps(self, profile: Profile | None, mute=False, offset=0.) -> list[tuple[float, int]]:
        self.setUp()
        self.install(profile)
        self.lib.phase_shift_set_mute(self.ps, int(mute))
        self.lib.itersolve_set_position_filter_offset(self.sk, offset)
        end = self.queue(self.OUT_AND_BACK)
        return self.steps(end + 0.1)

    def kinematic(self, t: float) -> tuple[float, float]:
        """Position and velocity of OUT_AND_BACK at print time t, from its moves."""
        x, pt = 5.0, 2.0
        for move_t, v, a in self.OUT_AND_BACK:
            if t < pt + move_t:
                u = max(0., t - pt)
                return x + (v + 0.5 * a * u) * u, v + a * u
            x += (v + 0.5 * a * move_t) * move_t
            pt += move_t
        return x, 0.

    def test_no_shift_gives_the_unfiltered_steps(self) -> None:
        plain = self.run_steps(None)
        self.assertGreater(len(plain), 5000)
        self.assertEqual(self.run_steps(Profile([4], constant([4], 0.))), plain)
        self.assertEqual(self.run_steps(Profile([4], constant([4], 0.01, 0.3)), mute=True), plain)

    def test_h4_table_shifts_each_step_by_the_formula(self) -> None:
        profile = Profile([4], constant([4], 0.002, 0.3), angle0=0.9)
        plain = self.run_steps(None)
        shifted = self.run_steps(profile, offset=0.75)
        self.assertEqual([d for _, d in shifted], [d for _, d in plain])
        # each step lands where the shifted position crosses the half-step target the unshifted one crossed
        dt = self.lib.phase_shift_velocity_window()
        moved = 0.
        for (t0, _), (t1, _) in zip(plain, shifted):
            target = self.kinematic(t0)[0]
            pos = self.kinematic(t1)[0]
            v = (pos - self.kinematic(t1 - dt)[0]) / dt
            self.assertAlmostEqual(pos + profile.shift(pos + 0.75, v), target, delta=2e-7)
            moved = max(moved, abs(t1 - t0))
        # 2 um at 120 mm/s is 17 us
        self.assertGreater(moved, 0.000015)
