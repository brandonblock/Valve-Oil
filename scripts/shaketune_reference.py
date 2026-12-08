#!/usr/bin/env python3
"""Write the reference results that vo-services' Shake&Tune port is tested against.

Valve Oil's Shake&Tune analysis (`rust/vo-services/src/shaketune/`) ports upstream Shake&Tune's computations
(Frix-x/klippain-shaketune) and Klipper's `shaper_calibrate.py`. This script runs upstream's own Python on synthetic
recordings and writes what it computes to `rust/vo-services/src/shaketune/testdata/<case>.json`, which the Rust tests
compare their results with.

Each recording is described by a small spec, the `synth` object in the reference file, and both this script and the
Rust tests make its samples from it with the same arithmetic (sines, a linear sweep through resonances, acceleration
pulses, and xorshift64* noise), so no recording is committed.

Upstream runs as published except for the fixes Valve Oil's port makes (openspec/changes/archive/2026-12-06-add-shaketune/design.md and
openspec/changes/archive/2026-12-08-tune-motion-live/design.md): damping from the half-power points of the power spectrum (max/2), the last
mechanical health range inclusive, each belt's own peaks in the offset table, and WobbleScope's corrections
(mjonuschat/wobblescope, GPL-3.0-or-later, ported here as in the Rust port, which lists them in its README). They're
applied by replacing the functions concerned, so the reference is what the port must compute. The cruise and rest
windows aren't here, as the recordings have none, so the Rust tests check those against cases of their own.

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


# The recordings sweep 10 to 110 Hz in 10 or 12 s, so hz_per_sec is about 8 to 10 and the damping ratio's longer
# window isn't used. `input_shaper_slow` sweeps at 1 Hz/s.
TEST_PARAMS = {"mode": "SWEEPING", "min_freq": 10.0, "max_freq": 110.0, "accel_per_hz": 60.0, "hz_per_sec": 9.0,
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
        "input_shaper_slow": {
            "tool": "input_shaper",
            "params": {"axis": "y", "accel_chip": "lis2dw", "scv": 5.0, "max_smoothing": None, "max_freq": 200.0,
                       "max_scale": None, "test_params": dict(TEST_PARAMS, min_freq=30.0, max_freq=70.0,
                                                              hz_per_sec=1.0)},
            # Two close resonances, which the damping ratio's width stops between
            "measurements": [measurement("Y", 1600.0, 40.0, 8, dir=[0.0, 1.0, 0.0], sweep={
                "f_start": 30.0, "f_end": 70.0, "accel_per_hz": 60.0,
                "modes": [[48.0, 0.05, 6.0], [57.0, 0.05, 5.0]]})],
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


# --------------------------------------------------------------------------------------- WobbleScope's corrections
# Ported from WobbleScope (mjonuschat/wobblescope, GPL-3.0-or-later), as the Rust port is. Keep in step with
# rust/vo-services/src/shaketune/.
def smooth_centred(data, window):
    """A moving average centred on every bin, the curve padded with its end values (an even window gives its two end
    bins half weight)."""
    half = window // 2
    last = len(data) - 1
    end_weight = 0.5 if window % 2 == 0 else 1.0
    out = []
    for i in range(len(data)):
        total = 0.0
        for k in range(2 * half + 1):
            at = min(max(i + k - half, 0), last)
            weight = end_weight if k in (0, 2 * half) else 1.0
            total += weight * data[at]
        out.append(total / window)
    return out


def prominence(smoothed, p):
    top = smoothed[p]

    def side(values):
        lowest = top
        for v in values:
            if v > top:
                break
            lowest = min(lowest, v)
        return lowest

    return top - max(side(reversed(smoothed[:p])), side(smoothed[p + 1:]))


def refine(data, p, vicinity):
    lo = max(p - vicinity, 0)
    hi = min(p + vicinity + 1, len(data))
    segment = list(data[lo:hi])
    return lo + segment.index(max(segment))


def detect_peaks_whole(data, threshold, window, vicinity, min_prominence):
    """Peaks over the whole length of a curve, each listed once, ripples on a flat stretch left out."""
    data = [float(v) for v in data]
    if len(data) < 3:
        return []
    smoothed = smooth_centred(data, max(window, 1))
    peaks = []
    for p in range(1, len(smoothed) - 1):
        if (smoothed[p - 1] < smoothed[p] and smoothed[p] >= smoothed[p + 1] and smoothed[p] > threshold
                and prominence(smoothed, p) > min_prominence * smoothed[p]):
            index = refine(data, p, vicinity)
            if index not in peaks:
                peaks.append(index)
    return peaks


def belts_band(test_params, max_freq):
    test = test_params or {}
    lo, hi = test.get("min_freq"), test.get("max_freq")
    if lo is not None and hi is not None and math.isfinite(lo) and math.isfinite(hi) and lo < hi:
        return float(lo), float(hi)
    return 5.0, float(max_freq)


def belts_imbalance(np, grid, psd1, psd2, band):
    """(state, figure, stronger signal 1 or 2, from Hz, to Hz)"""
    start, end = max(band[0], grid[0]), min(band[1], grid[-1])
    span = end - start
    if math.isnan(span) or span < 30.0:
        return "unavailable", 1.0, None, 0.0, 0.0
    windows = []
    for k in range(int(math.floor(span / 10.0))):
        lo, hi = start + k * 10.0, start + (k + 1) * 10.0
        a = sum(float(v) for f, v in zip(grid, psd1) if lo <= f < hi)
        b = sum(float(v) for f, v in zip(grid, psd2) if lo <= f < hi)
        stronger, strong, weak = (1, a, b) if a > b else (2, b, a) if b > a else (None, a, b)
        windows.append((lo, stronger, strong, weak / strong if strong > 0 else 1.0))
    floor = 0.05 * float(np.median([w[2] for w in windows]))
    eligible = [w[2] > floor for w in windows]
    if sum(eligible) < 3:
        return "unavailable", 1.0, None, 0.0, 0.0
    best = None
    for k in range(len(windows) - 2):
        belt = windows[k][1]
        if belt is None or not all(eligible[i] and windows[i][1] == belt for i in range(k, k + 3)):
            continue
        figure = float(np.median([w[3] for w in windows[k:k + 3]]))
        if best is None or figure < best[0]:
            best = (figure, k)
    if best is None:
        return "none_found", 1.0, None, 0.0, 0.0
    figure, k = best
    return "found", figure, windows[k][1], windows[k][0], windows[k][0] + 30.0


def belts_compute(self):
    """Upstream's BeltsComputation.compute with WobbleScope's belt corrections (rust/.../shaketune/belts.rs)."""
    import numpy as np
    from types import SimpleNamespace
    from shaketune.graph_creators import get_shaper_calibrate_module, process_accelerometer_data_compat
    from shaketune.helpers.console_output import ConsoleOutput

    if len(self.measurements) != 2:
        raise ValueError("This tool needs 2 measurements to work with (one for each belt)!")
    belt_info = {'A': ' (axis 1,-1)', 'B': ' (axis 1, 1)'}
    ids = [m['name'].split('_')[1] for m in self.measurements]
    band = belts_band(self.test_params, self.max_freq)
    in_band = lambda f: band[0] <= f <= band[1]  # noqa: E731
    shaper_calibrate, _ = get_shaper_calibrate_module()
    grid = np.linspace(0, self.max_freq, 500)
    own = []
    for m in self.measurements:
        cd = process_accelerometer_data_compat(shaper_calibrate, np.array(m['samples']))
        keep = cd.freq_bins <= self.max_freq
        own.append((cd.freq_bins[keep], cd.psd_sum[keep]))
    spacing = lambda freqs: float(np.median(np.diff(freqs))) if len(freqs) > 1 else 0.0  # noqa: E731
    bin_width = max(spacing(own[0][0]), spacing(own[1][0]))
    step = (grid[-1] - grid[0]) / (len(grid) - 1)
    signals = []
    for freqs, psd in own:
        own_spacing = spacing(freqs)
        points = lambda bins: max(int(round(bins * bin_width / own_spacing)), 1) if own_spacing > 0 else 1  # noqa
        threshold = 0.1 * max(float(v) for f, v in zip(freqs, psd) if in_band(f))
        found = [float(freqs[i]) for i in detect_peaks_whole(psd, threshold, points(5.0), points(4.0), 0.1)]
        peaks = sorted((min(int(round((f - grid[0]) / step)), len(grid) - 1), f) for f in found if in_band(f))
        unique = []
        for p in peaks:
            if not unique or unique[-1][0] != p[0]:
                unique.append(p)
        signals.append(SimpleNamespace(freqs=grid, psd=np.interp(grid, freqs, psd), found=unique))
    s1, s2 = signals
    distances = [abs(f1 - f2) for _, f1 in s1.found for _, f2 in s2.found]
    if distances:
        iqr = np.percentile(distances, 75) - np.percentile(distances, 25)
        threshold = min(float(np.median(distances) + 1.5 * iqr), 10.0)
    else:
        threshold = 10.0
    left1, left2, pairs = list(s1.found), list(s2.found), []
    while True:
        best, min_distance = None, math.inf
        for a, (_, f1) in enumerate(left1):
            for b, (_, f2) in enumerate(left2):
                d = abs(f1 - f2)
                if d <= threshold and d < min_distance:
                    best, min_distance = (a, b), d
        if best is None:
            break
        pairs.append((left1.pop(best[0]), left2.pop(best[1])))
    pairs.sort(key=lambda p: (p[0][0], p[1][0]))
    paired = [((i, f1, s1.psd[i]), (j, f2, s2.psd[j])) for (i, f1), (j, f2) in pairs]
    for s, left in ((s1, left1), (s2, left2)):
        s.peaks = [p[0] for p in s.found]
        s.paired_peaks = paired
        s.unpaired_peaks = [p[0] for p in left]
    mask = np.array([in_band(f) for f in grid])
    highest = max(float(s1.psd[mask].max()), float(s2.psd[mask].max()))
    state, figure, stronger, lo, hi = belts_imbalance(np, grid, s1.psd, s2.psd, band)
    similarity, mhi = None, None
    if self.kinematics in {'limited_corexy', 'corexy', 'limited_corexz', 'corexz'}:
        correlation = np.corrcoef(s1.psd[mask], s2.psd[mask])[0, 1] if mask.sum() >= 2 else math.nan
        similarity = 0.0 if math.isnan(correlation) else float(np.clip(correlation * 100, 0, 100))
        ConsoleOutput.print(f'Belts estimated similarity: {similarity:.1f}%')
        score = similarity * min(figure / 0.8, 1.0)
        if len(paired) >= 2:
            score *= 2 / len(paired)
        penalty = 0.0
        for s in (s1, s2):
            for p in s.unpaired_peaks:
                penalty += s.psd[p] / highest * 30
        mhi = self._mhi_lut(np.clip(score - penalty, 0, 100))
        ConsoleOutput.print(f'Mechanical health: {mhi}')
    if state == "found" and figure < 0.8:
        ConsoleOutput.print(f"Belt {ids[stronger - 1]} has {1 / figure:.1f}x belt {ids[2 - stronger]}'s power "
                            f"from {lo:.0f} to {hi:.0f} Hz")
    return SimpleNamespace(signal1=s1, signal2=s2, signal1_belt=ids[0] + belt_info.get(ids[0], ''),
                           signal2_belt=ids[1] + belt_info.get(ids[1], ''), similarity_factor=similarity, mhi=mhi,
                           highest=highest, band=band,
                           imbalance={"state": state, "stronger": ids[stronger - 1] if state == "found" else None,
                                      "ratio": 1 / figure if state == "found" else None,
                                      "from_hz": lo if state == "found" else None,
                                      "to_hz": hi if state == "found" else None,
                                      "lowers_health": state == "found" and figure < 0.8})


def damping_from_edges(psd, freqs, peak, stop_at_valleys):
    """The damping ratio from the half-power bandwidth of the peak at `peak` (half its height, issue 147). With
    `stop_at_valleys`, an edge also ends at a dip from which the spectrum climbs a tenth of the peak before it falls to
    half."""
    psd = [float(v) for v in psd]
    half = psd[peak] / 2
    last = len(psd) - 1
    # Valleys are judged on a 3-bin moving average, as a sweep's PSD ripples from bin to bin
    s = [(psd[max(i - 1, 0)] + psd[i] + psd[min(i + 1, last)]) / 3 for i in range(len(psd))]

    def valley(at, ahead):
        top = s[at]
        for j in ahead:
            if s[j] <= half:
                break
            top = max(top, s[j])
        return top - s[at] >= 0.1 * psd[peak]

    below = above = None
    for i in range(peak - 1, -1, -1):
        if psd[i] <= half:
            below = ("half", i)
            break
        if stop_at_valleys and i > 0 and s[i - 1] > s[i] and valley(i, range(i - 1, -1, -1)):
            below = ("valley", i)
            break
    for i in range(peak + 1, len(psd)):
        if psd[i] <= half:
            above = ("half", i)
            break
        if stop_at_valleys and i + 1 < len(psd) and s[i + 1] > s[i] and valley(i, range(i + 1, len(psd))):
            above = ("valley", i)
            break
    if below is None or above is None:
        return None
    kind, lo = below
    f_lo = freqs[lo] + (half - psd[lo]) * (freqs[lo + 1] - freqs[lo]) / (psd[lo + 1] - psd[lo]) \
        if kind == "half" else freqs[lo]
    kind, hi = above
    f_hi = freqs[hi - 1] + (half - psd[hi - 1]) * (freqs[hi] - freqs[hi - 1]) / (psd[hi] - psd[hi - 1]) \
        if kind == "half" else freqs[hi]
    fr = freqs[peak]
    bw1 = math.pow((f_hi - f_lo) / fr, 2)
    bw2 = math.pow((f_hi - f_lo) / fr, 4)
    try:
        return math.sqrt(0.5 - math.sqrt(1 / (4 + 4 * bw1 - bw2)))
    except (ValueError, ZeroDivisionError):
        return None


MAX_DAMPING = {"zv": 0.99, "mzv": 0.99, "zvd": 0.4, "ei": 0.4, "2hump_ei": 0.3, "3hump_ei": 0.2}


def detect_peaks_fixed(data, indices, detection_threshold, relative_height_threshold=None, window_size=5,
                       vicinity=3):
    """Upstream's detect_peaks, with a peak near the start refined from the start of its vicinity (upstream counts back
    from `peak - vicinity` and wraps to the end), and a bin listed once however many smoothed peaks refine to it."""
    import numpy as np
    kernel = np.ones(window_size) / window_size
    smoothed = np.concatenate(([np.mean(data[:window_size])] * (window_size // 2),
                               np.convolve(data, kernel, mode='valid')))
    candidates = np.where((smoothed[:-2] < smoothed[1:-1]) & (smoothed[1:-1] > smoothed[2:]))[0] + 1
    candidates = candidates[smoothed[candidates] > detection_threshold]
    refined = []
    for p in candidates:
        if relative_height_threshold is not None:
            around = smoothed[max(0, p - vicinity):min(len(smoothed), p + vicinity + 1)]
            if not smoothed[p] - np.min(around) > relative_height_threshold * smoothed[p]:
                continue
        lo = max(0, p - vicinity)
        index = lo + int(np.argmax(data[lo:min(len(data), p + vicinity + 1)]))
        if index not in refined:
            refined.append(index)
    return len(refined), np.array(refined, dtype=int), indices[refined] if refined else np.array([])


def low_energy_valleys(np, power, threshold):
    limit = np.mean(power) + (np.max(power) - np.min(power)) / 4 - threshold * np.std(power)
    out, start = [], None
    for i, v in enumerate(power):
        if start is None and v < limit:
            start = i
        elif start is not None and v >= limit:
            out.append((start, i))
            start = None
    if start is not None:
        out.append((start, len(power)))
    return out


def low_energy_zones(np, power, threshold, circular=False):
    """(start, end one past the last point, mean % of max), lowest first, each at least two points. On a circular
    curve a quiet stretch across the end and the start is one zone, whose end is before its start."""
    found = low_energy_valleys(np, power, threshold)
    n, top = len(power), np.max(power)
    zones = []
    if circular and len(found) >= 2 and found[0][0] == 0 and found[-1][1] == n:
        last_start, first_end = found[-1][0], found[0][1]
        total = float(np.sum(power[last_start:])) + float(np.sum(power[:first_end]))
        energy = total / (n - last_start + first_end) / top * 100
        if not math.isnan(energy):
            zones.append((last_start, first_end, energy))
        found = found[1:-1]
    for s, e in found:
        if e - s >= 2:
            energy = np.mean(power[s:e]) / top * 100
            if not math.isnan(energy):
                zones.append((s, e, float(energy)))
    # Zones of equal energy (a symmetric map has them) come by their start
    return sorted(zones, key=lambda z: (math.floor(z[2] * 1e9 + 0.5), z[0]))


def filter_and_split(speeds, good, peaks, deletion):
    filtered = []

    def piece(start, end, energy):
        if start < end and end - start >= 2:
            filtered.append((start, end, energy))

    for start, end, energy in good:
        inside = sorted(i for s, i in peaks if speeds[start] <= s <= speeds[end - 1])
        if not inside:
            filtered.append((start, end, energy))
            continue
        current = start
        for p in inside:
            piece(current, max(current, p - deletion), energy)
            current = p + deletion + 1
        piece(current, end, energy)
    merged = []
    for z in sorted(filtered, key=lambda z: z[0]):
        if merged and z[0] <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], z[1]), min(merged[-1][2], z[2]))
        else:
            merged.append(z)
    return merged


def resonance_in_range(np, psd, freqs, min_freq, compute_mechanical_parameters):
    """(fr, zeta, index, max under min_freq, max above the range): the strongest peak at or above min_freq that falls
    to half its height on both sides inside the spectrum, else the strongest bin."""
    psd = np.asarray(psd)
    fr, zeta, index, low = compute_mechanical_parameters(psd, freqs, min_freq)
    if index is None:
        return fr, zeta, index, low, False
    above = not bool(np.any(psd[index:] <= psd[index] / 2))

    def resolved(p):
        half = psd[p] / 2
        return bool(np.any(psd[:p] <= half)) and bool(np.any(psd[p:] <= half))

    if resolved(index):
        return fr, zeta, index, low, above
    first = int(np.searchsorted(freqs, min_freq, side='left'))
    peaks = [i for i in range(max(first, 1), len(psd) - 1) if psd[i] > psd[i - 1] and psd[i] >= psd[i + 1]
             and resolved(i)]
    if not peaks:
        return fr, zeta, index, low, above
    peak = sorted(peaks, key=lambda i: -psd[i])[0]
    return freqs[peak], damping_from_edges(psd, freqs, peak, False), peak, low, True


def vibrations_compute(self):
    """Upstream's VibrationsComputation.compute with WobbleScope's vibrations corrections, as
    rust/.../vibrations.rs makes them. The cruise windows aren't here, as the reference recordings have none."""
    import numpy as np
    from types import SimpleNamespace
    from shaketune.graph_creators import get_shaper_calibrate_module, process_accelerometer_data_compat
    from shaketune.graph_creators.computations import vibrations_computation as upstream
    from shaketune.helpers.console_output import ConsoleOutput

    if self.kinematics in {'cartesian', 'limited_cartesian', 'corexz', 'limited_corexz'}:
        main_angles = [0, 90]
    elif self.kinematics in {'corexy', 'limited_corexy'}:
        main_angles = [45, 135]
    else:
        raise ValueError('Only Cartesian, CoreXY and CoreXZ kinematics are supported by this tool at the moment!')
    shaper_calibrate, _ = get_shaper_calibrate_module()
    psds, sums, target_freqs = {}, {}, None
    for m in self.measurements:
        angle, speed = self._extract_angle_and_speed(m['name'])
        response = process_accelerometer_data_compat(shaper_calibrate, np.array(m['samples']))
        keep = response.freq_bins <= self.max_freq
        freqs, psd = response.freq_bins[keep], response.psd_sum[keep]
        if target_freqs is None:
            target_freqs = freqs
        psds.setdefault(angle, {})[speed] = np.interp(target_freqs, freqs, psd)
        sums.setdefault(angle, {})[speed] = np.trapz(psd, freqs)
    measured_speeds = sorted({s for by_speed in sums.values() for s in by_speed})

    angles = np.arange(720) * 0.5
    speeds = np.linspace(min(measured_speeds), max(measured_speeds), len(measured_speeds) * 6)
    curves = [np.array([sums[a].get(s, 0) for s in measured_speeds]) for a in main_angles]

    def interpolated(curve, speed):
        idx = int(np.clip(np.searchsorted(measured_speeds, speed, side='left'), 1, len(measured_speeds) - 1))
        lo, hi = measured_speeds[idx - 1], measured_speeds[idx]
        return curve[idx - 1] + (speed - lo) * (curve[idx] - curve[idx - 1]) / (hi - lo)

    grid = np.zeros((len(angles), len(speeds)))
    for i, angle in enumerate(angles):
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        if main_angles == [0, 90]:
            k1, k2 = c, s
        else:
            k1, k2 = (c + s) / math.sqrt(2), (c - s) / math.sqrt(2)
        for j, speed in enumerate(speeds):
            grid[i, j] = max(interpolated(curves[0], abs(k1 * speed)) + interpolated(curves[1], abs(k2 * speed)), 0.0)
    step = speeds[1] - speeds[0]
    angles_energy = self._compute_angle_powers(grid)
    width = max(int(round(15 * 198 / 599 / step)), 1) | 1
    sp_min, sp_max, sp_var, metric = self._compute_speed_powers(grid, smoothing_window=width)

    half = int(round(8.0 / ((target_freqs[-1] - target_freqs[0]) / (len(target_freqs) - 1)))) // 2
    profiles, weighted, total = {}, np.zeros_like(target_freqs), 0.0
    for angle in main_angles:
        mean_curve = np.sum([psds[angle][s] for s in psds[angle]], axis=0) / len(psds[angle])
        padded = np.concatenate(([mean_curve[0]] * half, mean_curve, [mean_curve[-1]] * half))
        profiles[angle] = np.array([np.sum(padded[i:i + 2 * half + 1]) / (2 * half + 1)
                                    for i in range(len(mean_curve))])
        energy = angles_energy[int(round(angle / 360 * len(angles_energy))) % len(angles_energy)]
        weight = energy ** 2 * np.trapz(profiles[angle], target_freqs) ** 2
        weighted += profiles[angle] * weight
        total += weight
    global_profile = weighted / total if total != 0 else weighted

    extended = np.concatenate((grid[-360:], grid), axis=0)
    split = int(np.mean(main_angles) * (720 / 360) + 360)
    correlation = np.corrcoef(extended[split - 180:split].flatten(), extended[split:split + 180].flatten())[0, 1]
    if correlation < 0:
        symmetry = 0.0
    else:
        symmetry = 100 * np.power(correlation, 0.75) + 10
        symmetry = math.nan if math.isnan(symmetry) else float(np.clip(symmetry, 0, 100))
    if math.isnan(symmetry):
        ConsoleOutput.print('Machine estimated vibration symmetry: n/a')
    else:
        ConsoleOutput.print(f'Machine estimated vibration symmetry: {symmetry:.1f}%')

    points = max(int(round(10 * 198 / 599 / step)), 1)
    num_peaks, peaks, peaks_speeds = detect_peaks_fixed(metric, speeds, 0.05 * metric.max(), 0.04, points, points)
    formatted = ', '.join('{:.1f}'.format(s) for s in peaks_speeds)
    ConsoleOutput.print(f'Vibrations peaks detected: {num_peaks} @ {formatted} mm/s (avoid setting a speed near these '
                        'values in your slicer print profile)')
    unique = []
    for s, i in zip(peaks_speeds, peaks):
        if all(s != u[0] for u in unique):
            unique.append((s, int(i)))
    good_speeds = filter_and_split(speeds, low_energy_zones(np, metric, 0.7), unique, int(3 / step))
    if not good_speeds:
        ConsoleOutput.print('No speed range is quiet enough to recommend.')
    else:
        ConsoleOutput.print(f'Lowest vibrations speeds ({len(good_speeds)} ranges sorted from best to worse):')
    for i, (start, end, _) in enumerate(good_speeds):
        ConsoleOutput.print(f'{i + 1}: {speeds[start]:.1f} to {speeds[end - 1]:.1f} mm/s')
    good_angles = low_energy_zones(np, angles_energy, 1.1, circular=True)
    ConsoleOutput.print(f'Lowest vibrations angles ({len(good_angles)} ranges sorted from best to worse):')
    for i, (start, end, energy) in enumerate(good_angles):
        ConsoleOutput.print(f'{i + 1}: {angles[start]:.1f}° to {angles[(end - 1) % len(angles)]:.1f}° '
                            f'(mean vibrations energy: {energy:.2f}% of max)')
    differences = None
    if self.motors is not None and len(self.motors) == 2:
        differences = self.motors[0].compare_to(self.motors[1])
        if differences is not None and self.kinematics in {'corexy', 'limited_corexy'}:
            ConsoleOutput.print(f'Warning: motors have different TMC configurations!\n{differences}')
    fr, zeta, index, low, above = resonance_in_range(np, global_profile, target_freqs, 30,
                                                      upstream.compute_mechanical_parameters)
    if low:
        ConsoleOutput.print('[WARNING] There are a lot of low frequency vibrations that can alter the readings. This '
                            'is probably due to the test being performed at too high an acceleration!')
        ConsoleOutput.print('Try lowering the ACCEL value and/or increasing the SIZE value before restarting the macro '
                            'to ensure that only constant speeds are being recorded and that the dynamic behavior of '
                            'the machine is not affecting the measurements')
    if fr is not None:
        if zeta is not None:
            ConsoleOutput.print(f'Motors have a main resonant frequency at {fr:.1f}Hz with an estimated damping ratio '
                                f'of {zeta:.3f}')
        else:
            ConsoleOutput.print(f'Motors have a main resonant frequency at {fr:.1f}Hz but it was impossible to estimate '
                                'a damping ratio.')
    if above:
        ConsoleOutput.print(f"The motors' strongest vibration reaches the top of the analyzed range "
                            f"({self.max_freq:.0f} Hz), so a stronger resonance may lie above it.")
    inclusive = lambda zones, n: [(s, (e + n - 1) % n, energy) for s, e, energy in zones]  # noqa: E731
    return SimpleNamespace(
        all_speeds=speeds, all_angles=angles, all_angles_energy=angles_energy,
        good_speeds=inclusive(good_speeds, len(speeds)), good_angles=inclusive(good_angles, len(angles)),
        motors_config_differences=differences, symmetry_factor=symmetry, spectrogram_data=grid,
        sp_min_energy=sp_min, sp_max_energy=sp_max, sp_variance_energy=sp_var, vibration_metric=metric,
        num_peaks=num_peaks, vibration_peaks=peaks, target_freqs=target_freqs, main_angles=main_angles,
        global_motor_profile=global_profile, motor_profiles=profiles, motor_fr=fr, motor_zeta=zeta,
        motor_res_idx=index, motor_above_range=above)


def axes_map_compute(self):
    """Upstream's AxesMapComputation.compute with WobbleScope's axes map corrections, as rust/.../axes_map.rs makes
    them. The rest windows aren't here, as the reference recordings have none."""
    import numpy as np
    from types import SimpleNamespace
    from shaketune.graph_creators.computations import axes_map_computation as upstream
    from shaketune.helpers.console_output import ConsoleOutput

    machine_axes = ["x", "y", "z"]
    raw = self._parse_measurements()
    axes = []
    for machine in machine_axes:
        r = self._process_single_axis(raw[machine])
        accel = raw[machine][:, 1:4].T.copy()
        if self._inverse_axes_map_matrix is not None:
            accel = self._inverse_axes_map_matrix @ accel
        r['gravity_vector'] = np.array([np.median(a) for a in accel])
        r['peaks'] = np.array([r['peak_velocities'][k] for k in machine_axes])
        axes.append(r)
    gravity = float(np.mean([a['gravity_magnitude'] for a in axes]))
    noise = float(np.mean([a['noise_level'] for a in axes]))
    peak_mags = [float(np.max(np.abs(a['peaks']))) for a in axes]
    argmax_abs = lambda v: int(np.argmax(np.abs(v)))  # noqa: E731

    no_motion = False
    if self.accel and self.accel > 0:
        expected = min(self.speed, math.sqrt(self.accel * self.segment_length))
        no_motion = peak_mags[0] < 0.25 * expected and peak_mags[1] < 0.25 * expected
    state, problem = "complete", None
    threshold = max(peak_mags) / 4
    noise_axes = [i for i in range(3) if axes[i]['confidence'] < 0.3 and peak_mags[i] < threshold]
    missing = None
    if len(noise_axes) == 1:
        missing = noise_axes[0]
    elif len(noise_axes) > 1:
        state = "ambiguous"
        problem = (f'Multiple axes ({len(noise_axes)}) have no signal. Ensure accelerometer is properly mounted and '
                   'moves with toolhead.')
    else:
        claimed = [argmax_abs(a['direction_vector']) for a in axes]
        pairs = [(i, j) for i, j in ((0, 1), (0, 2), (1, 2)) if claimed[i] == claimed[j]]
        if len(pairs) == 1:
            i, j = pairs[0]
            weaker, stronger = (i, j) if peak_mags[i] < peak_mags[j] else (j, i)
            if peak_mags[weaker] < 0.25 * peak_mags[stronger]:
                missing = weaker

    from_gravity = None
    g = sum(a['gravity_vector'] for a in axes) / 3
    up = argmax_abs(g)
    x, y, zm = axes
    if (np.linalg.norm(g) >= 9810 / 2 and abs(g[up]) >= 0.9 * np.linalg.norm(g)
            and x['confidence'] >= 0.5 and y['confidence'] >= 0.5
            and abs(np.cross(x['direction_vector'], y['direction_vector'])[up]) >= 0.5):
        z = np.zeros(3)
        z[up] = np.sign(g[up])
        if missing == 2 or (missing is None and (zm['confidence'] < 0.5 or np.array_equal(zm['direction_vector'], z))):
            from_gravity = z
    if no_motion:
        state, missing = "no_motion", None
    directions = [np.array(a['direction_vector'], dtype=float) for a in axes]
    actual = [np.array(a['actual_direction'], dtype=float) for a in axes]
    confidences = [float(a['confidence']) for a in axes]
    angle_errors = [float(a['angle_error']) for a in axes]
    virtual = None
    if state == "complete":
        if from_gravity is not None:
            directions[2] = actual[2] = from_gravity
            missing = 2
        elif missing is not None:
            i, j = [k for k in range(3) if k != missing]
            c = np.cross(directions[i], directions[j])
            if (i, j) == (0, 2):
                c = -c
            if np.linalg.norm(c) < 1e-12:
                state, problem = "ambiguous", "The two measured moves read the same accelerometer axis."
            else:
                directions[missing] = actual[missing] = c / np.linalg.norm(c)
        if missing is not None and state == "complete":
            confidences[missing] = 0.0
            angle_errors[missing] = 0.0
            virtual = missing
    z_from_gravity = from_gravity is not None and virtual == 2
    detected = len({argmax_abs(d) for d in directions})
    if detected != 3 and state == "complete":
        state = "ambiguous"
    mirrored = state == "complete" and virtual is None and np.linalg.det(np.array(actual)) < 0

    messages, status = [], 'ok'

    def warn():
        nonlocal status
        if status == 'ok':
            status = 'warning'

    if state == "no_motion":
        status = 'error'
        messages.append('No motion seen by the accelerometer.')
    else:
        if problem is not None:
            status = 'error'
            messages.append(problem)
        elif detected != 3:
            status = 'error'
            messages.append('Same accelerometer axis detected for multiple machine axes!')
        if mirrored:
            warn()
            messages.append('The accelerometer looks mirrored, so check its wiring and mounting.')
        average = float(np.mean([confidences[i] for i in range(3) if i != virtual]))
        if average < 0.5:
            warn()
            messages.append(f'Low detection confidence ({average:.0%})')
        if max(angle_errors) > 15.0:
            warn()
            messages.append(f'High angle error detected ({max(angle_errors):.1f} degrees)')
    if not (9810 * 0.8 <= gravity <= 9810 * 1.2):
        warn()
        messages.append(f'Unusual gravity reading ({gravity / 1000:.2f} m/s^2)')
    if self.accel and noise > self.accel * 0.3:
        warn()
        messages.append(f'High noise level ({noise:.0f} mm/s^2)')
    if status == 'ok':
        messages.append('Detection quality: GOOD')
    if state == "no_motion":
        formatted = "no motion seen"
    elif state == "ambiguous":
        formatted = "unable to determine correctly!"
    else:
        formatted = self._format_direction_vector(directions)
    rotation = euler = None
    if state == "complete":
        rotation = upstream._orthonormalize_rotation_matrix(np.array(actual))
        euler = upstream._extract_euler_xyz(rotation)

    if self._inverse_axes_map_matrix is not None:
        ConsoleOutput.print(f'Note: An existing axes_map ({self.current_axes_map}) was detected and temporarily '
                            'deactivated for analysis')
    if state == "no_motion":
        ConsoleOutput.print("No motion seen. The X and Y moves didn't move the accelerometer, so no axes_map is "
                            "suggested.")
    else:
        for i, machine in enumerate(machine_axes):
            k = argmax_abs(directions[i])
            sign = '+' if directions[i][k] > 0 else '-'
            if i != virtual:
                how = f'angle error: {angle_errors[i]:.1f} degrees'
            elif z_from_gravity:
                how = 'computed from gravity'
            else:
                how = 'VIRTUAL: no accelerometer signal on this axis'
            ConsoleOutput.print(f'Machine axis {machine.upper()} -> {sign}{"xyz"[k]} ({how})')
    if virtual is not None and not z_from_gravity:
        ConsoleOutput.print(
            f'    Note: It looks like your machine moves the bed on another axis (here: {machine_axes[virtual].upper()})'
            ' like Voron Trident, Switchwire, Ender3, etc.. Since there\'s no signal on this axis, the data is '
            'calculated from the other two axes. That\'s why it\'s marked as "virtual."')
    if euler is not None:
        ConsoleOutput.print(f'Accelerometer Euler orientation: X={euler[0]:.1f}°, Y={euler[1]:.1f}°, Z={euler[2]:.1f}°')
    fine, high = (self.accel * 0.3, self.accel * 0.6) if self.accel and self.accel > 0 else (350, 700)
    verdict = "fine" if noise <= fine else "high" if noise <= high else "too_high"
    text = {"fine": 'Everything is fine', "high": 'WARNING: noise is a bit high',
            "too_high": 'ERROR: noise is too high!'}[verdict]
    ConsoleOutput.print(f'Dynamic noise level: {noise:.0f} mm/s^2 -> {text}')
    ConsoleOutput.print(f'Detected gravity: {gravity / 1000:.2f} m/s^2')
    if status != 'ok':
        problems = '; '.join(m for m in messages if m != 'Detection quality: GOOD')
        ConsoleOutput.print(f'==> Detected axes_map: {formatted}  ({problems})')
    else:
        ConsoleOutput.print(f'==> Detected axes_map: {formatted}')
    if self.current_axes_map is not None and state == "complete":
        current = self.current_axes_map.strip().lower().replace(' ', '')
        found = formatted.strip().lower().replace(' ', '')
        if current != 'x,y,z':
            if current == found:
                ConsoleOutput.print('    Your current axes_map configuration is already correct!')
            else:
                ConsoleOutput.print(f"    Your current axes_map doesn't match! Please update your configuration to "
                                    f"{found}.")
    return SimpleNamespace(
        acceleration_data=[a['accel_data'] for a in axes], velocity_data=[a['velocity_data'] for a in axes],
        gravity=gravity, noise_level=noise, noise_verdict=verdict,
        quality_status={'status': status, 'messages': messages},
        peak_velocities_data=[a['peak_velocities'] for a in axes], direction_vectors=directions,
        actual_directions=actual, rotation_matrix=rotation, euler_angles=euler, angle_errors=angle_errors,
        confidences=confidences, formatted_direction_vector=formatted, extrapolated_axis=virtual,
        map_state=state, z_from_gravity=bool(z_from_gravity), mirrored=bool(mirrored))


def shaper_limits(params):
    """(analysis max_freq, shaper search end) for an input shaper test, before the PSD's reach is known."""
    end = (params.get("test_params") or {}).get("max_freq")
    if end is None or not math.isfinite(end) or end <= 0:
        return params["max_freq"], 150.0
    return max(params["max_freq"], end * 1.5), end


def calibrate_shaper(self, datas, max_smoothing, scv, max_freq):
    """Upstream's ShaperComputation._calibrate_shaper with WobbleScope's input shaper corrections
    (rust/.../shaketune/input_shaper.rs)."""
    import numpy as np
    from shaketune.graph_creators import (find_best_shaper_compat, get_shaper_calibrate_module,
                                          process_accelerometer_data_compat)
    from shaketune.helpers.console_output import ConsoleOutput

    shaper_calibrate, _ = get_shaper_calibrate_module()
    calib_data = process_accelerometer_data_compat(shaper_calibrate, datas)
    calib_data.normalize_to_frequencies()
    _, end = shaper_limits({"max_freq": max_freq, "test_params": self.test_params})
    search_end = max(min(end, float(calib_data.freq_bins[-1])), 150.0)
    damping = calib_data
    rate = (self.test_params or {}).get("hz_per_sec")
    n = len(datas)
    fs = n / (datas[-1, 0] - datas[0, 0])
    window = (1 << int(fs * 0.5 - 1).bit_length()) * 2
    if rate and rate > 0 and window / fs * rate <= 1.3 and n > window:
        psds = [shaper_calibrate._psd(datas[:, k], fs, window) for k in (1, 2, 3)]
        freqs = psds[0][0]
        psd_sum = (psds[0][1] + psds[1][1] + psds[2][1]) / (freqs + .1)
        low = freqs < 10.
        psd_sum[low] *= np.exp(-(10. / (freqs[low] + .1)) ** 2 + 1.)
        from types import SimpleNamespace
        damping = SimpleNamespace(freq_bins=freqs, psd_sum=psd_sum)
    peak = int(np.argmax(damping.psd_sum))
    fr = damping.freq_bins[peak]
    zeta = damping_from_edges(damping.psd_sum, damping.freq_bins, peak, True)
    zeta = zeta if zeta is not None else 0.1
    names = [s for s in ("zv", "mzv", "ei", "2hump_ei", "3hump_ei") if zeta < MAX_DAMPING[s]]
    k_shaper_choice, k_shapers = find_best_shaper_compat(
        shaper_calibrate, calib_data, shapers=names, damping_ratio=zeta, scv=scv,
        shaper_freqs=(None, search_end, None), max_smoothing=max_smoothing, test_damping_ratios=None,
        max_freq=max_freq, logger=None)
    ConsoleOutput.print(f'Detected a square corner velocity of {scv:.1f} and a damping ratio of {zeta:.3f}. '
                        'These values will be used to compute the input shaper filter recommendations')
    for name in ("zv", "mzv", "ei", "2hump_ei", "3hump_ei"):
        if name not in names:
            ConsoleOutput.print(f"{name.upper()} isn't fitted, because the damping ratio of {zeta:.3f} is above the "
                                f"{MAX_DAMPING[name]} its formulas hold for")
    top = np.arange(min(shaper_min_freq(k_shaper_choice.name), search_end - 1e-7), search_end, .2).max()
    self.at_search_limit = bool(abs(k_shaper_choice.freq - top) < 0.1)
    self.search_end = float(search_end)
    self.choice_freq = k_shaper_choice.freq
    self.unfitted = [{"name": n, "max_damping": MAX_DAMPING[n]} for n in ("zv", "mzv", "ei", "2hump_ei", "3hump_ei")
                     if n not in names]
    return k_shaper_choice.name, k_shapers, None, calib_data, fr, zeta, False


def shaper_compute(original):
    def compute(self):
        from shaketune.helpers.console_output import ConsoleOutput
        result = original(self)
        if self.at_search_limit:
            ConsoleOutput.print(f'The best shaper is at {self.choice_freq:.1f} Hz, the highest frequency the search '
                                'tried. The resonance may be higher, so test up to a higher frequency.')
        result.shaper_search_max_freq = self.search_end
        result.best_at_search_limit = self.at_search_limit
        result.unfitted_shapers = self.unfitted
        return result
    return compute


def shaper_min_freq(name):
    return {"zv": 21., "mzv": 23., "zvd": 29., "ei": 29., "2hump_ei": 39.}.get(name, 48.)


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
    shaper_computation.ShaperComputation._calibrate_shaper = calibrate_shaper
    shaper_computation.ShaperComputation.compute = shaper_compute(shaper_computation.ShaperComputation.compute)
    vibrations_computation.compute_mechanical_parameters = compute_mechanical_parameters

    def mhi_lut(self, mhi):
        ranges = [(70, 100, 'Excellent mechanical health'), (55, 70, 'Good mechanical health'),
                  (45, 55, 'Acceptable mechanical health'), (30, 45, 'Potential signs of a mechanical issue'),
                  (15, 30, 'Likely a mechanical issue'), (0, 15, 'Mechanical issue detected')]
        mhi = np.clip(mhi, 0, 100)
        return next((message for lower, upper, message in ranges
                     if lower < mhi <= upper or (lower == 0 and mhi == 0)), 'Unknown mechanical health')

    belts_computation.BeltsComputation._mhi_lut = mhi_lut
    belts_computation.BeltsComputation.compute = belts_compute
    axes_map_computation.AxesMapComputation.compute = axes_map_compute
    vibrations_computation.VibrationsComputation.compute = vibrations_compute
    shaper_computation.detect_peaks = detect_peaks_fixed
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
        max_freq, _ = shaper_limits(params)
        result = up["shaper"].ShaperComputation(meas, params["max_smoothing"], params["scv"], max_freq,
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
        computation = up["axes_map"].AxesMapComputation(meas, params["accel"], "ref", params["current_axes_map"])
        computation.speed = params.get("speed", 80.0)
        computation.segment_length = params.get("segment_length", 30.0)
        result = computation.compute()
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
        mf, _ = shaper_limits(params)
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
            "max_smoothing_computed": num(r.max_smoothing_computed), "max_freq": num(mf),
            "shaper_search_max_freq": num(r.shaper_search_max_freq), "best_at_search_limit": r.best_at_search_limit,
            "unfitted_shapers": r.unfitted_shapers, "flat": False,
        }
    if tool == "belts":
        def sig(s):
            return {"freqs": arr(s.freqs), "psd": arr(s.psd), "peaks": [int(p) for p in s.peaks],
                    "paired_peaks": [[[int(a[0]), num(a[1]), num(a[2])], [int(b[0]), num(b[1]), num(b[2])]]
                                     for a, b in s.paired_peaks],
                    "unpaired_peaks": [int(p) for p in s.unpaired_peaks]}
        offsets = [{"label": "αβγδεζηθικλμνξοπρστυφχψω"[i], "frequency_offset": num(abs(b[1] - a[1])),
                    "amplitude_offset": num(abs((b[2] - a[2]) / r.highest * 100))}
                   for i, (a, b) in enumerate(r.signal1.paired_peaks)]
        imbalance = {k: num(v) if isinstance(v, float) else v for k, v in r.imbalance.items()}
        return {"signal1": sig(r.signal1), "signal2": sig(r.signal2), "signal1_belt": r.signal1_belt,
                "signal2_belt": r.signal2_belt, "similarity_factor": num(r.similarity_factor), "mhi": r.mhi,
                "offsets": offsets, "imbalance": imbalance, "band": [num(v) for v in r.band]}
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
            "motor_above_range": r.motor_above_range, "cruise_windows": False, "short_cruise_speeds": [],
            "skipped_speeds": [],
        }
    if tool == "axes_map":
        return {
            "acceleration_data": [series(t, v) for t, v in r.acceleration_data],
            "velocity_data": [series(t, v) for t, v in r.velocity_data],
            "gravity": num(r.gravity), "noise_level": num(r.noise_level), "noise_verdict": r.noise_verdict,
            "quality_status": r.quality_status,
            "peak_velocities_data": [{k: num(v) for k, v in p.items()} for p in r.peak_velocities_data],
            "direction_vectors": [arr(v) for v in r.direction_vectors],
            "actual_directions": [arr(v) for v in r.actual_directions],
            "rotation_matrix": None if r.rotation_matrix is None else [arr(v) for v in r.rotation_matrix],
            "euler_angles": None if r.euler_angles is None else arr(r.euler_angles),
            "angle_errors": arr(r.angle_errors), "confidences": arr(r.confidences),
            "formatted_direction_vector": r.formatted_direction_vector,
            "extrapolated_axis": r.extrapolated_axis, "map_state": r.map_state, "z_from_gravity": r.z_from_gravity,
            "mirrored": r.mirrored,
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
