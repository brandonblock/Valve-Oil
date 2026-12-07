#!/usr/bin/env python3
"""Write the reference results that vo-services' Shake&Tune port is tested against.

Valve Oil's Shake&Tune analysis (`rust/vo-services/src/shaketune/`) ports upstream Shake&Tune's computations
(Frix-x/klippain-shaketune) and Klipper's `shaper_calibrate.py`. This script runs upstream's own Python on synthetic
recordings and writes what it computes to `rust/vo-services/src/shaketune/testdata/<case>.json`, which the Rust tests
compare their results with.

Each recording is described by a small spec, the `synth` object in the reference file, and both this script and the
Rust tests make its samples from it with the same arithmetic (sines, a linear sweep through resonances, acceleration
pulses, and xorshift64* noise), so no recording is committed.

Upstream runs as published except for the fixes Valve Oil's port makes (openspec/changes/add-shaketune/design.md):
damping from the half-power points of the power spectrum (max/2), a NaN belts similarity reported as none, the last
mechanical health range inclusive, and each belt's own peaks in the offset table. They're applied here by replacing
the functions concerned, so the reference is what the port must compute.

Run it with upstream's checkout (main 354ee4b was used) and numpy before 2.0, which upstream needs for np.trapz:

    uv run --with 'numpy<2' --with matplotlib --with zstandard python3 scripts/shaketune_reference.py /path/to/klippain-shaketune

`--check` compares with the committed files instead of writing them.
"""
from __future__ import annotations

import argparse
import io
import json
import math
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TESTDATA = REPO_ROOT / "rust/vo-services/src/shaketune/testdata"
KLIPPY = REPO_ROOT / "klipper/klippy"
MASK64 = (1 << 64) - 1


# ----------------------------------------------------------------------------------------------- synthetic samples
class Noise:
    """xorshift64*: the same numbers in the Rust tests."""

    def __init__(self, seed: int) -> None:
        self.state = seed & MASK64 or 1

    def next(self) -> float:
        x = self.state
        x ^= x >> 12
        x ^= (x << 25) & MASK64
        x ^= x >> 27
        self.state = x
        out = (x * 0x2545F4914F6CDD1D) & MASK64
        return 2.0 * ((out >> 11) / 9007199254740992.0) - 1.0


def samples(spec: dict) -> list[tuple[float, float, float, float]]:
    """A measurement's samples (time, x, y, z) from its spec. Keep in step with `synth.rs`."""
    fs = spec["fs"]
    n = spec["n"]
    t0 = spec["t0"]
    noise = Noise(spec["seed"])
    amp_noise = spec["noise"]
    gravity = spec["gravity"]
    direction = spec["dir"]
    tones = spec.get("tones") or []
    sweep = spec.get("sweep")
    pulses = spec.get("pulses") or []
    duration = n / fs
    out = []
    for i in range(n):
        tau = i / fs
        s = 0.0
        for f, a in tones:
            s += a * math.sin(2.0 * math.pi * f * tau)
        if sweep:
            f0 = sweep["f_start"]
            f1 = sweep["f_end"]
            f = f0 + (f1 - f0) * tau / duration
            phase = 2.0 * math.pi * (f0 * tau + 0.5 * (f1 - f0) / duration * tau * tau)
            gain = 1.0
            for fr, zeta, g in sweep["modes"]:
                r = f / fr
                q = 1.0 - r * r
                d = 2.0 * zeta * r
                gain += g / math.sqrt(q * q + d * d)
            s += sweep["accel_per_hz"] * f * gain * math.sin(phase)
        for start, end, accel in pulses:
            if start <= tau < end:
                s += accel
        row = [t0 + tau]
        for k in range(3):
            row.append(gravity[k] + direction[k] * s + amp_noise * noise.next())
        out.append(tuple(row))
    return out


def measurement(name, fs, seconds, seed, **kw):
    spec = {"name": name, "fs": fs, "n": int(round(fs * seconds)), "t0": 100.0 + seed, "seed": seed,
            "noise": kw.pop("noise", 40.0), "gravity": kw.pop("gravity", [0.0, 0.0, 9810.0]),
            "dir": kw.pop("dir", [1.0, 0.0, 0.0]), "tones": kw.pop("tones", []), "sweep": kw.pop("sweep", None),
            "pulses": kw.pop("pulses", [])}
    assert not kw, kw
    return spec


TEST_PARAMS = {"mode": "SWEEPING", "min_freq": 10.0, "max_freq": 110.0, "accel_per_hz": 60.0, "hz_per_sec": 1.0,
               "sweeping_accel": 400.0, "sweeping_period": 1.2}


def cases() -> dict[str, dict]:
    sweep = {"f_start": 10.0, "f_end": 110.0, "accel_per_hz": 60.0}
    vib = []
    speeds = [2.0, 5.0, 8.0, 11.0, 14.0, 17.0, 20.0]
    seed = 40
    for angle in (45.0, 135.0):
        for speed in speeds:
            seed += 1
            # A motor tone that follows the speed, louder near one speed per angle, and a frame tone
            bump = 9.0 if angle == 45.0 else 10.0
            loud = 1.0 + 3.0 / (1.0 + ((speed - bump) / 2.0) ** 2)
            vib.append(measurement(
                f"vib_an{angle:.2f}sp{speed:.2f}".replace(".", "_"), 1600.0, 1.1, seed, noise=30.0,
                dir=[0.7, 0.7, 0.1] if angle == 45.0 else [0.7, -0.7, 0.1],
                tones=[[speed * 6.0, 300.0 * loud], [33.0, 120.0 if angle == 45.0 else 110.0], [170.0, 40.0]]))
    motor = {"rotation_distance": 40.0, "microsteps": 16, "full_steps_per_rotation": 200, "run_current": 1.2,
             "hold_current": 1.2}
    pulses = [[0.5, 0.56, 1500.0], [0.86, 0.92, -1500.0]]
    return {
        "input_shaper": {
            "tool": "input_shaper",
            "params": {"axis": "x", "accel_chip": "lis2dw", "test_params": TEST_PARAMS, "scv": 5.0,
                       "max_smoothing": None, "max_freq": 200.0, "max_scale": None},
            "measurements": [measurement("X", 1600.0, 12.0, 7, sweep=dict(
                sweep, modes=[[42.0, 0.08, 6.0], [78.0, 0.05, 2.0]]))],
        },
        "belts": {
            "tool": "belts",
            "params": {"kinematics": "corexy", "accel_chip": "lis2dw", "test_params": TEST_PARAMS, "max_freq": 200.0,
                       "max_scale": None},
            "measurements": [
                measurement("A", 1600.0, 10.0, 11, dir=[0.7071, -0.7071, 0.0],
                            sweep=dict(sweep, modes=[[48.0, 0.06, 5.0]])),
                measurement("B", 1600.0, 10.0, 12, dir=[0.7071, 0.7071, 0.0],
                            sweep=dict(sweep, modes=[[51.0, 0.06, 4.5], [90.0, 0.05, 1.0]])),
            ],
        },
        "static_freq": {
            "tool": "static_freq",
            "params": {"freq": 37.0, "duration": 5.0, "accel_per_hz": 60.0, "accel_chip": "lis2dw",
                       "max_freq": 200.0},
            "measurements": [measurement("static", 1600.0, 5.0, 21, tones=[[37.0, 2200.0], [74.0, 300.0]])],
        },
        "vibrations": {
            "tool": "vibrations",
            "params": {"kinematics": "corexy", "accel": 3000.0, "main_angles": [45.0, 135.0], "speeds": speeds,
                       "accel_chip": "lis2dw", "max_freq": 1000.0,
                       "motors": [{"name": "stepper_x", "config": dict(motor), "registers": {}},
                                  {"name": "stepper_y", "config": dict(motor, run_current=1.0), "registers": {}}]},
            "measurements": vib,
        },
        "axes_map": {
            "tool": "axes_map",
            "params": {"accel": 1500.0, "current_axes_map": "y, z, -x", "segment_length": 30.0,
                       "accel_chip": "lis2dw"},
            "measurements": [
                measurement("axesmap_X", 1600.0, 1.5, 31, noise=60.0, dir=[1.0, 0.0, 0.0], pulses=pulses),
                measurement("axesmap_Y", 1600.0, 1.5, 32, noise=60.0, dir=[0.0, 1.0, 0.0], pulses=pulses),
                measurement("axesmap_Z", 1600.0, 1.5, 33, noise=60.0, dir=[0.05, 0.0, 1.0], pulses=pulses),
            ],
        },
    }


# ------------------------------------------------------------------------------------------------- upstream, fixed
def load_upstream(upstream: Path):
    os.environ["SHAKETUNE_IN_CLI"] = "1"
    sys.path.insert(0, str(KLIPPY))
    sys.path.insert(0, str(upstream))
    import numpy as np
    import extras.shaper_calibrate as shaper_calibrate
    import extras.shaper_defs as shaper_defs

    sys.modules["shaper_calibrate"] = shaper_calibrate
    sys.modules["shaper_defs"] = shaper_defs

    from shaketune.graph_creators.computations import (axes_map_computation, belts_computation,
                                                       shaper_computation, static_frequency_computation,
                                                       vibrations_computation)

    def compute_mechanical_parameters(psd, freqs, min_freq=None):
        """Upstream's common_func.compute_mechanical_parameters, with the half-power points at max/2 of the power
        spectrum rather than max/sqrt(2) (issue 147)."""
        max_under_min_freq = False
        if min_freq is not None:
            min_freq_index = np.searchsorted(freqs, min_freq, side='left')
            if min_freq_index >= len(freqs):
                return None, None, None, max_under_min_freq
            if np.argmax(psd) < min_freq_index:
                max_under_min_freq = True
        else:
            min_freq_index = 0
        psd_above_min_freq = psd[min_freq_index:]
        if len(psd_above_min_freq) == 0:
            return None, None, None, max_under_min_freq
        max_power_index = np.argmax(psd_above_min_freq) + min_freq_index
        fr = freqs[max_power_index]
        max_power = psd[max_power_index]
        half_power = max_power / 2
        indices_below = np.where(psd[:max_power_index] <= half_power)[0]
        indices_above = np.where(psd[max_power_index:] <= half_power)[0]
        if len(indices_below) == 0 or len(indices_above) == 0:
            return fr, None, max_power_index, max_under_min_freq
        idx_below = indices_below[-1]
        idx_above = indices_above[0] + max_power_index
        freq_below_half_power = freqs[idx_below] + (half_power - psd[idx_below]) * (
            freqs[idx_below + 1] - freqs[idx_below]) / (psd[idx_below + 1] - psd[idx_below])
        freq_above_half_power = freqs[idx_above - 1] + (half_power - psd[idx_above - 1]) * (
            freqs[idx_above] - freqs[idx_above - 1]) / (psd[idx_above] - psd[idx_above - 1])
        bandwidth = freq_above_half_power - freq_below_half_power
        bw1 = math.pow(bandwidth / fr, 2)
        bw2 = math.pow(bandwidth / fr, 4)
        try:
            zeta = math.sqrt(0.5 - math.sqrt(1 / (4 + 4 * bw1 - bw2)))
        except ValueError:
            return fr, None, max_power_index, max_under_min_freq
        return fr, zeta, max_power_index, max_under_min_freq

    shaper_computation.compute_mechanical_parameters = compute_mechanical_parameters
    vibrations_computation.compute_mechanical_parameters = compute_mechanical_parameters

    def mhi_lut(self, mhi):
        ranges = [(70, 100, 'Excellent mechanical health'), (55, 70, 'Good mechanical health'),
                  (45, 55, 'Acceptable mechanical health'), (30, 45, 'Potential signs of a mechanical issue'),
                  (15, 30, 'Likely a mechanical issue'), (0, 15, 'Mechanical issue detected')]
        mhi = np.clip(mhi, 0, 100)
        return next((message for lower, upper, message in ranges
                     if lower < mhi <= upper or (lower == 0 and mhi == 0)), 'Unknown mechanical health')

    belts_computation.BeltsComputation._mhi_lut = mhi_lut
    return {"np": np, "shaper": shaper_computation, "belts": belts_computation,
            "static": static_frequency_computation, "vibrations": vibrations_computation,
            "axes_map": axes_map_computation}


class Console:
    def __init__(self):
        self.lines = []

    def __call__(self, text):
        for line in text.rstrip("\n").split("\n"):
            self.lines.append(line)


def run_upstream(up, case: dict):
    np = up["np"]
    from shaketune.helpers.console_output import ConsoleOutput
    from shaketune.helpers.motors_config_parser import Motor

    console = Console()
    ConsoleOutput.register_output_callback(console)
    tool = case["tool"]
    params = case["params"]
    meas = []
    for spec in case["measurements"]:
        name = spec["name"]
        if tool == "belts":
            name = "belt_" + name  # upstream takes the belt from the part after "_"
        meas.append({"name": name, "samples": samples(spec)})
    if tool == "input_shaper":
        result = up["shaper"].ShaperComputation(meas, params["max_smoothing"], params["scv"], params["max_freq"],
                                                params["test_params"], params["max_scale"], "ref").compute()
    elif tool == "belts":
        result = up["belts"].BeltsComputation(meas, params["kinematics"], params["max_freq"], params["test_params"],
                                              params["max_scale"], "ref").compute()
    elif tool == "static_freq":
        result = up["static"].StaticFrequencyComputation(meas, params["freq"], params["duration"],
                                                         params["max_freq"], params["accel_per_hz"],
                                                         "ref").compute()
    elif tool == "vibrations":
        motors = []
        for m in params["motors"]:
            motor = Motor(m["name"])
            for k, v in m["config"].items():
                motor.set_config(k, v)
            for reg, values in m["registers"].items():
                motor._registers[reg] = dict(values)
            motors.append(motor)
        result = up["vibrations"].VibrationsComputation(meas, params["kinematics"], params["accel"],
                                                        params["max_freq"], motors, "ref").compute()
    elif tool == "axes_map":
        result = up["axes_map"].AxesMapComputation(meas, params["accel"], "ref",
                                                   params["current_axes_map"]).compute()
    else:
        raise ValueError(tool)
    ConsoleOutput.register_output_callback(None)
    return view(np, tool, result, params), console.lines


# ---------------------------------------------------------------------------------------------- the compared view
def num(v):
    if v is None:
        return None
    v = float(v)
    return v if math.isfinite(v) else None


def arr(a):
    return [num(v) for v in list(a)]


def probes(n):
    return sorted({min(n - 1, n * k // 7) for k in range(8)})


def stats2d(a):
    """What the Rust tests compare of a 2-D array: its shape, sum, maximum and a few cells. Keep in step with
    `stats2d` in the Rust tests."""
    rows, cols = a.shape
    return {"shape": [rows, cols], "sum": num(a.sum()), "max": num(a.max()),
            "probe": [num(a[r, c]) for r in probes(rows) for c in probes(cols)]}


def series(time, values):
    n = len(time)
    return {"n": n, "time": [num(time[i]) for i in probes(n)],
            "sum": [num(v.sum()) for v in values], "max_abs": [num(abs(v).max()) for v in values],
            "probe": [[num(v[i]) for i in probes(n)] for v in values]}


def view(np, tool, r, params):
    """Upstream's result as the port's data fields, at full precision, with large arrays summarized."""
    if tool == "input_shaper":
        cd = r.calibration_data
        freqs = cd.freqs
        mf = params["max_freq"]
        shapers = []
        for s in r.shapers:
            vals = np.interp(freqs, s.freq_bins, s.vals) if getattr(s, "freq_bins", None) is not None else s.vals
            shapers.append({"name": s.name, "freq": num(s.freq), "vals": arr(vals), "vibrs": num(s.vibrs),
                            "smoothing": num(s.smoothing), "score": num(s.score), "max_accel": num(s.max_accel)})
        keep = r.t <= mf
        return {
            "calibration_data": {"freq_bins": arr(freqs), "psd_sum": arr(cd.psd_sum), "psd_x": arr(cd.psd_x),
                                 "psd_y": arr(cd.psd_y), "psd_z": arr(cd.psd_z)},
            "shapers": shapers,
            "shaper_table_data": {
                "shapers": [{"type": s["type"], "frequency": num(s["frequency"]), "vibrations": num(s["vibrations"]),
                             "smoothing": num(s["smoothing"]), "max_accel": num(s["max_accel"])}
                            for s in r.shaper_table_data["shapers"]],
                "recommendations": r.shaper_table_data["recommendations"],
                "damping_ratio": num(r.shaper_table_data["damping_ratio"])},
            "shaper_choices": list(r.shaper_choices),
            "peaks": [int(p) for p in r.peaks], "peaks_freqs": arr(r.peaks_freqs),
            "peaks_threshold": arr(r.peaks_threshold), "fr": num(r.fr), "zeta": num(r.zeta),
            "t": arr(r.t[keep]), "bins": arr(r.bins), "pdata": stats2d(r.pdata[keep, :]),
            "max_smoothing_computed": num(r.max_smoothing_computed),
        }
    if tool == "belts":
        def sig(s):
            return {"freqs": arr(s.freqs), "psd": arr(s.psd), "peaks": [int(p) for p in s.peaks],
                    "paired_peaks": [[[int(a[0]), num(a[1]), num(a[2])], [int(b[0]), num(b[1]), num(b[2])]]
                                     for a, b in s.paired_peaks],
                    "unpaired_peaks": [int(p) for p in s.unpaired_peaks]}
        highest = max(r.signal1.psd.max(), r.signal2.psd.max())
        offsets = [{"label": "αβγδεζηθικλμνξοπρστυφχψω"[i], "frequency_offset": num(abs(b[1] - a[1])),
                    "amplitude_offset": num(abs((b[2] - a[2]) / highest * 100))}
                   for i, (a, b) in enumerate(r.signal1.paired_peaks)]
        return {"signal1": sig(r.signal1), "signal2": sig(r.signal2), "signal1_belt": r.signal1_belt,
                "signal2_belt": r.signal2_belt, "similarity_factor": num(r.similarity_factor), "mhi": r.mhi,
                "offsets": offsets}
    if tool == "static_freq":
        keep = r.t <= params["max_freq"]
        return {"t": arr(r.t[keep]), "bins": arr(r.bins), "pdata": stats2d(r.pdata[keep, :])}
    if tool == "vibrations":
        return {
            "all_speeds": arr(r.all_speeds), "all_angles": arr(r.all_angles),
            "all_angles_energy": arr(r.all_angles_energy),
            "good_speeds": [[int(a), int(b), num(e)] for a, b, e in r.good_speeds],
            "good_angles": [[int(a), int(b), num(e)] for a, b, e in r.good_angles],
            "motors_config_differences": r.motors_config_differences,
            "symmetry_factor": num(r.symmetry_factor), "spectrogram_data": stats2d(r.spectrogram_data),
            "sp_min_energy": arr(r.sp_min_energy), "sp_max_energy": arr(r.sp_max_energy),
            "sp_variance_energy": arr(r.sp_variance_energy), "vibration_metric": arr(r.vibration_metric),
            "num_peaks": int(r.num_peaks), "vibration_peaks": [int(p) for p in r.vibration_peaks],
            "target_freqs": arr(r.target_freqs), "main_angles": [num(a) for a in r.main_angles],
            "global_motor_profile": arr(r.global_motor_profile),
            "motor_profiles": [[num(k), arr(v)] for k, v in r.motor_profiles.items()],
            "motor_fr": num(r.motor_fr), "motor_zeta": num(r.motor_zeta),
            "motor_res_idx": None if r.motor_res_idx is None else int(r.motor_res_idx),
        }
    if tool == "axes_map":
        return {
            "acceleration_data": [series(t, v) for t, v in r.acceleration_data],
            "velocity_data": [series(t, v) for t, v in r.velocity_data],
            "gravity": num(r.gravity), "noise_level": num(r.noise_level), "quality_status": r.quality_status,
            "peak_velocities_data": [{k: num(v) for k, v in p.items()} for p in r.peak_velocities_data],
            "direction_vectors": [arr(v) for v in r.direction_vectors],
            "actual_directions": [arr(v) for v in r.actual_directions],
            "rotation_matrix": [arr(v) for v in r.rotation_matrix], "euler_angles": arr(r.euler_angles),
            "angle_errors": arr(r.angle_errors), "confidences": arr(r.confidences),
            "formatted_direction_vector": r.formatted_direction_vector,
            "extrapolated_axis": r.extrapolated_axis,
        }
    raise ValueError(tool)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("upstream", type=Path, help="a checkout of Frix-x/klippain-shaketune")
    parser.add_argument("--check", action="store_true", help="compare with the committed files")
    args = parser.parse_args()
    up = load_upstream(args.upstream.resolve())
    failed = False
    for name, case in cases().items():
        data, lines = run_upstream(up, case)
        reference = {"synth": case, "summary": lines, "data": data}
        text = json.dumps(reference, indent=1, ensure_ascii=False) + "\n"
        path = TESTDATA / f"{name}.json"
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                print(f"{path.relative_to(REPO_ROOT)} differs from upstream's results", file=sys.stderr)
                failed = True
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path.relative_to(REPO_ROOT)} ({len(text)} bytes)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
