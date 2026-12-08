#!/usr/bin/env python3
"""Upstream's numbers for the phase correction analysis's parity tests (rust/vo-services/src/phase_correction/).

Runs klipper-phase-correction's own Python (tetsu97/klipper-phase-correction, GPL-3.0, pinned at
f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7) on synthetic data and writes what it computes to
rust/vo-services/src/phase_correction/testdata/:

- lockin.json: synthetic captures, given as a spec both sides turn into the same samples, with upstream's lock-in,
  noise, axes check and displacement spectrum of each
- plant.json, plant_offset.json: upstream's calibration of a simulated plant. As upstream's tests/test_group_plant.py
  does, the cruise and the lock-in are replaced by a model, here a motor error per speed and harmonic, a frame response
  with a resonance, a cross-coupling from H2 that makes a retry necessary, and seeded noise. The second reads the
  electrical angle half a microstep off.
- verify_stats.json: synthetic verification rows and upstream's statistics on them
- shift_vectors.json: profiles, speeds and angles with the shift upstream's phase_sk.c adds

    uv run --with numpy python3 -I scripts/phase_correction_reference.py <upstream checkout> [--check]

--check compares with the committed files instead of writing them.
"""
from __future__ import annotations

import argparse
import cmath
import importlib.util
import json
import math
import struct
import subprocess
import sys
import types
from pathlib import Path

import numpy as np

PINNED = "f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7"
REPO_ROOT = Path(__file__).resolve().parents[1]
TESTDATA = REPO_ROOT / "rust/vo-services/src/phase_correction/testdata"
MASK = (1 << 64) - 1


# ------------------------------------------------------------------ upstream
def load_upstream(checkout: Path) -> dict:
    """Upstream's modules without klippy, as its tests/_pc.py loads them."""
    root = checkout / "phase_correction"
    pkg = types.ModuleType("phase_correction")
    pkg.__path__ = [str(root)]
    sys.modules["phase_correction"] = pkg
    out = {}
    for name in ("accel", "groups", "mslut", "actuators", "raw", "speeds", "plots", "measure", "metrics", "models",
                 "profiles", "linkguard", "calibrate", "verify"):
        spec = importlib.util.spec_from_file_location("phase_correction." + name, root / (name + ".py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules["phase_correction." + name] = module
        spec.loader.exec_module(module)
        setattr(pkg, name, module)
        out[name] = module
    return out


# --------------------------------------------------------- shared randomness
def splitmix(state: int) -> tuple[int, int]:
    """splitmix64: (next state, output). The Rust tests use the same generator."""
    state = (state + 0x9E3779B97F4A7C15) & MASK
    z = state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK
    return state, z ^ (z >> 31)


class Noise:
    """Values of unit variance, uniform on [-sqrt(3), sqrt(3)]."""

    def __init__(self, seed: int):
        self.state = seed & MASK

    def next(self) -> float:
        self.state, z = splitmix(self.state)
        return (2.0 * ((z >> 11) * (1.0 / 9007199254740992.0)) - 1.0) * math.sqrt(3.0)


# ------------------------------------------------------- synthetic captures
LOCKIN_CASES = [
    {"name": "x_39_pos", "speed": 39.0, "dir": 1, "u": [0.5, 0.5, 0.0], "period": 0.78, "fs": 1600.0,
     "t_start": 100.0, "seconds": 1.4, "cruise": [100.11, 101.3], "angle0": 1.3, "dir_sign": -1,
     "along": {"1": [40.0, 0.4], "2": [900.0, -1.2], "4": [300.0, 2.0], "3": [25.0, 0.3]},
     "frame_hz": 37.0, "frame_amp": 120.0, "drift": [5.0, -30.0], "noise": 20.0, "seed": 11, "gap": None},
    {"name": "x_19_neg", "speed": 19.5, "dir": -1, "u": [0.5, 0.5, 0.0], "period": 0.78, "fs": 1600.0,
     "t_start": 250.0, "seconds": 1.3, "cruise": [250.105, 251.2], "angle0": -2.2, "dir_sign": -1,
     "along": {"1": [12.0, -0.7], "2": [600.0, 2.4], "4": [200.0, -0.4]},
     "frame_hz": 21.0, "frame_amp": 60.0, "drift": [-12.0, 50.0], "noise": 30.0, "seed": 12, "gap": None},
    {"name": "y_146_pos_gap", "speed": 146.2, "dir": 1, "u": [0.5, -0.5, 0.0], "period": 0.78, "fs": 1599.7,
     "t_start": 400.0, "seconds": 1.4, "cruise": [400.14, 401.23], "angle0": 0.2, "dir_sign": 1,
     "along": {"1": [700.0, 1.0], "2": [2500.0, -2.0], "4": [900.0, 0.1]},
     "frame_hz": 130.0, "frame_amp": 200.0, "drift": [1.0, 3.0], "noise": 15.0, "seed": 13,
     "gap": [900, 40]},
    {"name": "y_62_neg", "speed": 62.4, "dir": -1, "u": [0.5, -0.5, 0.0], "period": 0.78, "fs": 1600.0,
     "t_start": 600.0, "seconds": 1.3, "cruise": [600.12, 601.2], "angle0": 3.0, "dir_sign": 1,
     "along": {"1": [150.0, 2.2], "2": [1500.0, 0.9], "4": [800.0, -2.6], "1.5": [30.0, 0.0]},
     "frame_hz": 80.0, "frame_amp": 90.0, "drift": [0.0, 10.0], "noise": 25.0, "seed": 14, "gap": None},
]


def angle_rate(case: dict) -> float:
    return case["dir_sign"] * case["dir"] * 2.0 * math.pi * case["speed"] / case["period"]


def capture_samples(case: dict) -> tuple[list, list, list, list]:
    """The case's samples: time, x, y, z. reference.rs computes the same numbers in the same order."""
    noise = Noise(case["seed"])
    n = int(case["seconds"] * case["fs"])
    ux, uy = case["u"][0], case["u"][1]
    norm = math.hypot(ux, uy)
    ex, ey = ux / norm, uy / norm
    t0 = case["cruise"][0]
    rate = angle_rate(case)
    skip = range(case["gap"][0], case["gap"][0] + case["gap"][1]) if case["gap"] else range(0)
    ts, xs, ys, zs = [], [], [], []
    for i in range(n):
        t = case["t_start"] + i / case["fs"]
        theta = case["angle0"] + rate * (t - t0)
        along = 0.0
        for order, (amp, phase) in case["along"].items():
            along += amp * math.cos(float(order) * theta + phase)
        along += case["frame_amp"] * math.sin(2.0 * math.pi * case["frame_hz"] * (t - case["t_start"]))
        along += case["drift"][0] + case["drift"][1] * (t - case["t_start"])
        across = 0.3 * along + case["noise"] * noise.next()
        along += case["noise"] * noise.next()
        z = 9810.0 + 0.1 * along + case["noise"] * noise.next()
        if i in skip:
            continue
        ts.append(t)
        xs.append(along * ex - across * ey)
        ys.append(along * ey + across * ex)
        zs.append(z)
    return ts, xs, ys, zs


def pair(z) -> list:
    return [float(complex(z).real), float(complex(z).imag)]


def lockin_reference(up: dict) -> dict:
    measure, verify = up["measure"], up["verify"]
    harmonics = [1, 2, 4]
    out = []
    axes_points = []
    for case in LOCKIN_CASES:
        t, x, y, z = (np.array(c) for c in capture_samples(case))
        fs = 1.0 / np.median(np.diff(t))
        u = np.array(case["u"])
        acc = (x * u[0] + y * u[1]) / np.linalg.norm(u[:2])
        theta = case["angle0"] + angle_rate(case) * (t - case["cruise"][0])
        ok = np.flatnonzero((t >= case["cruise"][0]) & (t <= case["cruise"][1]))
        k = int(0.1 * len(ok))
        idx = ok[k: len(ok) - k]
        v, period = case["speed"], case["period"]
        fe = v / period
        fmax = measure.FMAX_FRACTION * fs
        a, th = acc[idx], theta[idx]
        lock = measure.harmonic_lockin(a, th, harmonics, fe)
        ad = measure.detrend(a)
        noise = [abs(2.0 * np.mean(ad * np.exp(-1j * q * th))) for q in measure.NOISE_ORDERS
                 if q * fe <= fmax] or [0.0]
        nz = float(np.sqrt(np.mean(np.square(noise))))
        xyz = np.stack([x, y, z], axis=1)
        axes = measure.axes_lockin(xyz[idx], th, u, harmonics, v, period, fmax)
        axes_points.append(dict(axes, speed=v))
        xyz_d = measure.detrend(xyz[idx])
        z3 = {str(h): [pair(c) for c in 2.0 * np.mean(xyz_d * np.exp(-1j * h * th)[:, None], axis=0)]
              for h in harmonics if h * fe <= fmax}
        cap = types.SimpleNamespace(acc=acc, fs=fs)
        f, disp = verify.Verification.disp_spectrum(cap, idx)
        gap, med = measure.sample_gap(t, t[idx[0]], t[idx[-1]])
        out.append({
            "case": case, "fs": float(fs), "first": int(idx[0]), "count": int(len(idx)),
            "lockin": {str(h): pair(c) for h, c in lock.items()}, "noise": nz, "axes": axes, "z3": z3,
            "displacement_um": {str(h): measure.displacement_um(lock[h], h, v, period) for h in harmonics},
            "spectrum": {"lines": int(len(f)), "first_hz": float(f[0]), "last_hz": float(f[-1]),
                         "disp_max": float(disp.max()), "disp_sum": float(disp.sum()),
                         "band_um": verify.Verification.band_disp_um(f, disp),
                         "binned": verify.Verification.binned(f, disp)},
            "gap": [gap, med],
        })
    return {"harmonics": harmonics, "edges": [float(e) for e in measure.SPEC_EDGES], "cases": out,
            "axes_verdict": measure.axes_verdict(axes_points)}


# ------------------------------------------------------------------- plant
PLANT_MOTORS = [
    {"name": "stepper_x", "u": [0.5, 0.5, 0.0], "period": 0.78, "seed": 101, "phase": 0.0,
     "fingerprint": {"driver": "tmc2240", "phases": 128, "wavetable": "default"}},
    {"name": "stepper_y", "u": [0.5, -0.5, 0.0], "period": 0.78, "seed": 202, "phase": 0.9,
     "fingerprint": {"driver": "tmc2240", "phases": 128, "wavetable": "custom-0001"}},
]
PLANT_SETUP = {"harmonics": [1, 2, 4], "fs": 1600.0, "max_speed": 180.0, "accel": 4000.0, "max_velocity": 500.0,
               "max_accel": 20000.0, "center": [162.0, 162.0], "axis_minimum": [0.0, 0.0],
               "axis_maximum": [326.0, 325.0], "margin": 10.0, "frame_hz": 140.0, "frame_zeta": 0.08}


def plant_error(motor: dict, h: int, v: float, sgn: int) -> complex:
    """The motor's own error at harmonic h (rad, in the electrical frame)."""
    ph = motor["phase"]
    if h == 1:
        return cmath.rect(0.007 * (1.0 + 0.3 * math.sin(v / 40.0)), -2.6 + 0.1 * sgn + 0.002 * v + ph)
    if h == 2:
        return cmath.rect(0.027, 2.95 - 0.001 * v + 0.05 * sgn + ph)
    return cmath.rect(0.0055 + 0.00038 * v, 1.5 + 0.02 * v + ph)


def plant_response(motor: dict, h: int, v: float) -> complex:
    """Acceleration (mm/s^2) along the motor's direction per rad of position error at harmonic h."""
    f = h * v / motor["period"]
    w = 2.0 * math.pi * f
    r = f / PLANT_SETUP["frame_hz"]
    frame = 1.0 / complex(1.0 - r * r, 2.0 * PLANT_SETUP["frame_zeta"] * r)
    un = math.hypot(motor["u"][0], motor["u"][1])
    return w * w * motor["period"] / (2.0 * math.pi) * un * frame


def plant_noise(motor: dict, h: int, v: float, seconds: float) -> float:
    f = h * v / motor["period"]
    return (6.0 + 400.0 / f) / math.sqrt(seconds)


class Plant:
    """The motors' vibration at each harmonic for the correction applied: z_h = G_h (e_h + c_h), plus a coupling from
    H2's residual into H1 and H4 between 45 and 70 mm/s, plus noise. `offset` is how far the lock-in's angle is from
    the driver's (rad)."""

    def __init__(self, offset: float):
        self.offset = offset
        self.run = 0

    def measure(self, motor: dict, cs: dict, active: list, v: float, sgn: int, length: float, accel: float):
        self.run += 1
        seconds = (length - v * v / accel) / v
        noise = Noise(motor["seed"] * 1000003 + self.run)
        r2 = (plant_error(motor, 2, v, sgn) + cs.get(2, 0j)) / 0.03
        out = {}
        nz = plant_noise(motor, 1, v, seconds)
        for h in active:
            G = plant_response(motor, h, v)
            z = G * (plant_error(motor, h, v, sgn) + cs.get(h, 0j))
            if h != 2 and 45.0 <= v <= 70.0:
                z += 0.02 * G * r2 * r2 * cmath.rect(1.0, 0.7 * h)
            z *= cmath.rect(1.0, -h * self.offset)
            n1 = noise.next()
            n2 = noise.next()
            z += nz * complex(n1, n2) / math.sqrt(2.0)
            out[h] = z
        return out, nz


def plant_reference(up: dict, offset: float) -> dict:
    measure, calibrate, models, metrics, profiles = (up[n] for n in ("measure", "calibrate", "models", "metrics",
                                                                     "profiles"))
    hs = list(PLANT_SETUP["harmonics"])
    plant = Plant(offset)
    messages, runs, motors = [], [], {}

    class Error(Exception):
        pass

    class Gcmd:
        def respond_info(self, msg):
            messages.append(msg)

        def error(self, msg):
            return Error(msg)

    class Store:
        def __init__(self):
            self.const = {}

        def set_constant(self, name, cs):
            self.const[name] = dict(cs)

        def clear(self, name):
            self.const[name] = {}

    for spec in PLANT_MOTORS:
        class Stepper:
            def period(self, spec=spec):
                return spec["period"]

            def fingerprint(self, spec=spec):
                return dict(spec["fingerprint"])

        pc = types.SimpleNamespace(store=Store(), idle=lambda: None, harmonics=hs,
                                   steppers={spec["name"]: Stepper()})
        cal = calibrate.Calibration.__new__(calibrate.Calibration)
        cal.pc, cal.gcmd, cal.hs, cal.axes3d, cal.axes_auto = pc, Gcmd(), list(hs), False, False
        cal.prior, cal.model, cal.split, cal.split_results, cal.warm = {}, "table", False, {}, False
        cal.cfg = {"margin": PLANT_SETUP["margin"]}
        cal.max_speed = PLANT_SETUP["max_speed"]
        cal.machine_velocity = PLANT_SETUP["max_velocity"]
        cal.machine_accel = PLANT_SETUP["max_accel"]
        cal.limits = (list(PLANT_SETUP["axis_minimum"]) + [0.0], list(PLANT_SETUP["axis_maximum"]) + [100.0])
        cal.center = np.array(PLANT_SETUP["center"] + [10.0])
        cal.progress = lambda *a, **k: None
        cal.progress_step = lambda item: None
        cal.log_run = lambda *a, **k: None
        m = measure.Motor(spec["name"], Stepper(), np.array(spec["u"]), "lis2dw", None)
        m.fs = PLANT_SETUP["fs"]
        m.vlim = PLANT_SETUP["max_velocity"]
        m.accel = min(PLANT_SETUP["accel"], PLANT_SETUP["max_accel"] / m.un)
        skipped = []
        cal.info = lambda msg, skipped=skipped, name=spec["name"]: (
            skipped.append(msg) if msg.startswith(name + ": skipping") else messages.append(msg))
        plan = cal.speeds_for(m, None, up["speeds"].CAL_FE)
        current = {}

        def run_at(m, v, sgn, delta, cs, active, kind=None, spec=spec, cal=cal, current=current):
            cal.set_group(m, cs)
            runs.append({"motor": m.name, "speed": v, "dir": sgn, "length": delta, "kind": kind,
                         "cs": {str(h): pair(c) for h, c in sorted(cs.items())}, "active": list(active)})
            z, nz = plant.measure(spec, cal.pc.store.const[m.name], active, v, sgn, delta, m.accel)
            return {h: z[h] for h in active}, nz
        cal.run_at = run_at
        tables, report, notes = cal.calibrate_motor(m, plan)
        rows = []
        for r in report:
            rows.append({k: r[k] for k in ("speed", "dir", "h", "d", "G", "c", "base", "resid", "noise", "ok", "why",
                                           "fit_rms", "retried", "refined", "disp_um", "resid_um")}
                        | ({"weak_retry": r["weak_retry"]} if "weak_retry" in r else {}))
        by_dir = {d: {h: tables.get((h, d), []) for h in hs} for d in (0, 1)}
        motors[spec["name"]] = {
            "plan": [[v, delta] for v, delta in plan], "skipped": skipped, "accel": m.accel,
            "points": rows,
            "tables": {"pos" if d else "neg": {str(h): [list(p) for p in by_dir[d][h]] for h in hs} for d in (1, 0)},
            "notes": {"pos" if d else "neg": {str(h): notes[(h, d)] for h in hs if (h, d) in notes}
                      for d in (1, 0)},
            "tables_id": profiles.tables_id(by_dir, hs),
            "interval_checks": models.interval_checks(report, spec["period"]),
            "curve": metrics.calibration_curve(report),
            "summary": metrics.calibration_summary(report),
        }
    point_lines = [msg for msg in messages if " mm/s " in msg and "] " in msg and " um" in msg]
    other = sorted(msg for msg in messages if msg not in point_lines)
    return {"setup": PLANT_SETUP, "motors_spec": PLANT_MOTORS, "offset": offset, "runs": runs,
            "point_lines": point_lines, "other_messages": other, "motors": motors}


# ----------------------------------------------------------- verification
VERIFY_SPEEDS = [9.8, 20.4, 42.9, 89.9, 188.5]


def verify_rows() -> list:
    """Rows as upstream's verification writes them, made up: four repeats of off and on, one stroke disturbed in H2,
    H4 made worse at 89.9 mm/s, H1 below the noise at 9.8 mm/s, H4 out of band at 188.5 mm/s."""
    noise = Noise(77)
    rows = []
    hs = [1, 2, 4]
    for rep in range(4):
        for v in VERIFY_SPEEDS:
            for arm in ("off", "on"):
                for sgn in (1, -1):
                    oob = [4] if v > 150 else []
                    dh, nh = {}, {}
                    for h in hs:
                        if h in oob:
                            dh[str(h)] = 0.0
                            continue
                        base = {1: 1.2, 2: 3.0, 4: 0.8}[h] * (1.0 + 0.2 * math.sin(v / 30.0 + h))
                        if h == 1 and v < 10:
                            base = 0.15
                        if arm == "on":
                            base *= {1: 0.2, 2: 0.1, 4: 0.3}[h]
                            if h == 4 and v == 89.9:
                                base = 2.4
                        value = base * (1.0 + 0.1 * noise.next())
                        if rep == 2 and v == 42.9 and sgn == 1 and arm == "on" and h == 2:
                            value = 9.0
                        dh[str(h)] = value
                        nh[str(h)] = round(0.05 * (1.0 + 0.1 * noise.next()) + (0.4 if v < 10 else 0.0), 4)
                    band = 2.0 * (0.4 if arm == "on" else 1.0) * (1.0 + 0.1 * noise.next())
                    rows.append({"stepper": "stepper_x", "rep": rep, "speed": v, "dir": sgn, "arm": arm,
                                 "disp_h": dh, "noise_h": nh,
                                 "disp_harm": math.sqrt(sum(x * x for x in dh.values())), "disp_band": band,
                                 "out_of_band": oob,
                                 "tx_bytes": 4000 + (3000 if arm == "on" else 0) + int(10 * v) + rep})
    return rows


def verify_reference(up: dict) -> dict:
    verify, metrics = up["verify"], up["metrics"]
    rows = verify_rows()
    # upstream's functions take the harmonics as ints and look them up both ways
    hs = [1, 2, 4]
    dist = verify.disturbed(rows, "stepper_x", hs)
    keys, kept = verify.drop_keys(dist, 4)
    drop = {("stepper_x",) + k for k in keys}
    srows = [r for r in rows if (r["stepper"], r["rep"], r["speed"], r["dir"]) not in drop]
    host = types.SimpleNamespace(pairs=verify.Verification.pairs, total=verify.Verification.total)
    compare = {metric: verify.Verification.compare(host, srows, "stepper_x", VERIFY_SPEEDS, metric, "off", "on")
               for metric in ("disp_harm", "disp_band")}
    lr = [math.log(0.2), math.log(0.25), math.log(0.18)]
    return {
        "rows": rows, "speeds": VERIFY_SPEEDS, "repeats": 4,
        "disturbed": [list(d) for d in dist], "drop": sorted([list(k) for k in keys]), "kept": kept,
        "compare": compare,
        "unreadable": verify.unreadable(srows, "stepper_x", VERIFY_SPEEDS, hs, "off"),
        "worse": verify.worse_harmonics(srows, "stepper_x", VERIFY_SPEEDS, hs, "off", "on"),
        "sweep": verify.sweep_curves(rows, "stepper_x", VERIFY_SPEEDS, hs, ["off", "on"]),
        "metrics": {"t95": [metrics.t95(d) for d in (1, 2, 5, 20, 21, 40)],
                    "log_ratio_ci": [metrics.log_ratio_ci(lr), metrics.log_ratio_ci(lr[:1]),
                                     metrics.log_ratio_ci([])],
                    "log_avg": metrics.log_avg([10.0, 20.0, 40.0, 80.0], [1.0, None, 3.0, 2.0])},
    }


# ------------------------------------------------------------ shift vectors
F_MIN, F_FULL, F_BAND = 0.625, 3.0, 3.0      # upstream stepper.py
LUT_SIZE = 4096


def smoothstep(u: float) -> float:
    if u <= 0.0:
        return 0.0
    if u >= 1.0:
        return 1.0
    return u * u * (3.0 - 2.0 * u)


def lookup(table: list, av: float) -> tuple[float, float]:
    """phase_sk.c ps_lookup."""
    n = len(table)
    if n <= 0:
        return 0.0, 0.0
    if n == 1 or av <= table[0][0]:
        return table[0][1], table[0][2]
    if av >= table[-1][0]:
        return table[-1][1], table[-1][2]
    j = 1
    while j < n - 1 and av > table[j][0]:
        j += 1
    u = (av - table[j - 1][0]) / (table[j][0] - table[j - 1][0])
    return (table[j - 1][1] + u * (table[j][1] - table[j - 1][1]),
            table[j - 1][2] + u * (table[j][2] - table[j - 1][2]))


SIN_LUT = np.sin(2.0 * math.pi * np.arange(LUT_SIZE + 1) / LUT_SIZE).astype(np.float32)


def lut_sin(x: float) -> float:
    """phase_sk.c ps_sin: a 4096-entry float sine table, linearly interpolated."""
    if not math.isfinite(x):
        return 0.0
    u = x * (LUT_SIZE / (2.0 * math.pi))
    f = math.floor(u)
    i = int(f) & (LUT_SIZE - 1)
    fr = u - f
    a, b = float(SIN_LUT[i]), float(SIN_LUT[i + 1])
    return a + fr * (b - a)


def params(tables: dict, period: float) -> dict:
    """upstream stepper.speed_params without overrides."""
    vtop = max((p[0] for per in tables.values() for pts in per.values() for p in pts), default=0.0)
    return {"vmin": F_MIN * period, "vfull": F_FULL * period, "vfade0": 1.05 * vtop, "vfade1": 1.25 * vtop,
            "vband": F_BAND * period}


def shift(tables: dict, harmonics: list, period: float, v: float, angle: float, sine) -> float:
    """phase_sk.c ps_shift with angle = angle0 + k (pos - origin) given directly, magnitudes in mm (rad / k)."""
    p = params(tables, period)
    k = 2.0 * math.pi / period
    av = abs(v)
    if not av > p["vmin"] or not math.isfinite(av):
        return 0.0
    if p["vfade1"] > p["vfade0"] and av >= p["vfade1"]:
        return 0.0
    gain = 1.0
    if p["vfull"] > p["vmin"]:
        gain = smoothstep((av - p["vmin"]) / (p["vfull"] - p["vmin"]))
    if p["vfade1"] > p["vfade0"]:
        gain *= 1.0 - smoothstep((av - p["vfade0"]) / (p["vfade1"] - p["vfade0"]))
    if gain <= 0.0:
        return 0.0
    w = 1.0 if v > 0.0 else 0.0
    if p["vband"] > 0.0:
        w = smoothstep((v + p["vband"]) / (2.0 * p["vband"]))
    total = 0.0
    for h in harmonics:
        for d, name in ((0, "neg"), (1, "pos")):
            wd = w if d else 1.0 - w
            if wd <= 0.0:
                continue
            mag, pha = lookup(tables[name].get(str(h), []), av)
            if mag != 0.0:
                total += wd * (mag / k) * sine(h * angle + pha)
    return gain * total


def shift_vectors(plant: dict) -> dict:
    profile = {"version": 2, "plugin": "phase_correction", "saved": "2026-12-08 00:00:00", "harmonics": [1, 2, 4],
               "steppers": {
                   "stepper_x": {"fingerprint": None, "calibrated": None, "adopted": None,
                                 "tables": plant["motors"]["stepper_x"]["tables"]},
                   "stepper_y": {"fingerprint": None, "calibrated": None, "adopted": None,
                                 "tables": {"pos": {"1": [[20.0, 0.006, -3.0], [100.0, 0.004, -2.6]],
                                                    "2": [[0.0, 0.02, 3.0]], "4": []},
                                            "neg": {"1": [[20.0, 0.005, 2.9], [60.0, 0.007, 3.4],
                                                          [120.0, 0.0, 3.4]],
                                                    "2": [[0.0, 0.021, 2.8]], "4": [[30.0, 0.01, 1.0]]}}}}}
    periods = {"stepper_x": 0.78, "stepper_y": 0.8}
    speeds = [0.0, 0.3, -0.3, 0.6, 1.0, -1.0, 2.0, -2.0, 2.5, -2.5, 5.0, -5.0, 19.5, -19.5, 33.3, -45.0, 78.0,
              -120.0, 140.0, 165.0, -170.0, 200.0, 300.0, -400.0]
    angles = [0.0, 0.7, -1.9, 3.1, 12.5, -40.25, 1000.123]
    vectors = []
    for name, entry in profile["steppers"].items():
        for v in speeds:
            for a in angles:
                vectors.append({"motor": name, "v": v, "angle": a,
                                "shift_mm": shift(entry["tables"], profile["harmonics"], periods[name], v, a, math.sin),
                                "shift_mm_lut": shift(entry["tables"], profile["harmonics"], periods[name], v, a,
                                                      lut_sin)})
    return {
        "about": "The shift in mm phase_sk.c adds at signed motor speed v (mm/s) and electrical angle (rad), with "
                 "upstream's default speed parameters. shift_mm uses sin(), shift_mm_lut the 4096-entry float table.",
        "profile": profile, "period_mm": periods,
        "params": {n: params(e["tables"], periods[n]) for n, e in profile["steppers"].items()},
        "vectors": vectors}


# --------------------------------------------------------------------- main
def outputs(up: dict) -> dict:
    plant = plant_reference(up, 0.0)
    return {
        "lockin.json": lockin_reference(up),
        "plant.json": plant,
        "plant_offset.json": plant_reference(up, math.pi / 128.0),
        "verify_stats.json": verify_reference(up),
        "shift_vectors.json": shift_vectors(plant),
    }


def text(value) -> str:
    return json.dumps(value, indent=1, allow_nan=False) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("upstream", type=Path, help="a checkout of tetsu97/klipper-phase-correction")
    parser.add_argument("--check", action="store_true", help="compare with the committed files")
    args = parser.parse_args()
    head = subprocess.run(["git", "-C", str(args.upstream), "rev-parse", "HEAD"], capture_output=True,
                          text=True).stdout.strip()
    if head != PINNED:
        print(f"The checkout is at {head or 'an unknown commit'}, not {PINNED}.", file=sys.stderr)
        return 1
    up = load_upstream(args.upstream.resolve())
    failed = []
    for name, value in outputs(up).items():
        path = TESTDATA / name
        if args.check:
            if not path.is_file() or path.read_text() != text(value):
                failed.append(name)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text(value))
    if failed:
        print("Differs from upstream: " + ", ".join(failed), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
