#!/usr/bin/env python3
"""A simulated printer for `vo-services phase-correction`: it answers every run the program asks for with a capture.

The simulated motors have an error at each harmonic that changes a little with speed and direction, the frame turns
it into toolhead acceleration through a resonance, and every capture carries noise, a frame tone and gravity. The
correction a run asks for (its `tables`) adds to the motor's error, as the step filter does on a printer. This is the
plant of scripts/phase_correction_reference.py, sampled as an accelerometer would sample it.

Used by installer/tests/interface/test_phase_correction.py, and on its own to make the Valve Oil UI's fixtures from a
whole calibration and verification:

    cargo build --manifest-path rust/Cargo.toml -p vo-services
    python3 scripts/phase_correction_simulate.py [--binary rust/target/debug/vo-services] [--out <folder>]
"""
from __future__ import annotations

import argparse
import cmath
import json
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "ui/src/components/tune/fixtures/phase_correction"
RESULTS = "/home/qidi/printer_data/config/vo_phase_correction"
SESSIONS = "/home/qidi/.cache/valve-oil/phase-correction"
FS = 1600.0
PERIOD = 0.78
FRAME_HZ = 140.0
FRAME_ZETA = 0.08
MOTORS = {
    "stepper_x": {"u": [0.5, 0.5, 0.0], "dir_sign": -1, "phase": 0.0},
    "stepper_y": {"u": [0.5, -0.5, 0.0], "dir_sign": 1, "phase": 0.9},
}
FINGERPRINT = {"step_dist": 0.00609375, "phases": 128, "driver": "tmc2240", "mres": 3, "intpol": 1, "toff": 3,
               "hstrt": 5, "hend": 2, "tbl": 2, "chm": 0, "en_pwm_mode": 1, "wavetable": "default",
               "run_current": 1.072}


def setup(mode: str, session: str, *, motors=("stepper_x", "stepper_y"), speeds=None, profile=None, seed=None,
          repeats=3, center=(162.0, 162.0)) -> dict:
    """A Plus 5-like setup.json."""
    return {
        "format": "vo-phase-correction-setup", "version": 1, "mode": mode, "session": session,
        "results_dir": RESULTS, "harmonics": [1, 2, 4],
        "motors": [{"name": n, "period_mm": PERIOD, "u": MOTORS[n]["u"], "mcu": "mcu",
                    "fingerprint": dict(FINGERPRINT, dir_inverted=n == "stepper_x")} for n in motors],
        "speeds": speeds, "max_speed": 250.0, "accel": 4000.0, "max_velocity": 500.0, "max_accel": 20000.0,
        "accel_chip": "lis2dw", "accel_rate": FS, "center": list(center),
        "axis_minimum": [0.0, 0.0], "axis_maximum": [326.0, 325.0],
        "area": {"min": [10.0, 10.0], "max": [316.0, 310.0]}, "margin": 10.0,
        "repeats": repeats, "seed": seed, "profile": profile,
        "link": {"mcu": {"kind": "USB", "budget_kBs": 500.0}},
        "meta": {"software": "simulated", "kinematics": "corexy", "printer": "simulated Plus 5"}}


def error(motor: str, h: int, v: float, sgn: int) -> complex:
    ph = MOTORS[motor]["phase"]
    if h == 1:
        return cmath.rect(0.007 * (1.0 + 0.3 * math.sin(v / 40.0)), -2.6 + 0.1 * sgn + 0.002 * v + ph)
    if h == 2:
        return cmath.rect(0.027, 2.95 - 0.001 * v + 0.05 * sgn + ph)
    return cmath.rect(0.0055 + 0.00038 * v, 1.5 + 0.02 * v + ph)


def response(h: int, v: float) -> complex:
    f = h * v / PERIOD
    w = 2.0 * math.pi * f
    r = f / FRAME_HZ
    return w * w * PERIOD / (2.0 * math.pi) * math.hypot(0.5, 0.5) / complex(1.0 - r * r, 2.0 * FRAME_ZETA * r)


def lookup(table: list, v: float) -> complex:
    """A table's correction at speed v, as the step filter interpolates it."""
    if not table:
        return 0j
    if len(table) == 1 or v <= table[0][0]:
        return cmath.rect(table[0][1], table[0][2])
    if v >= table[-1][0]:
        return cmath.rect(table[-1][1], table[-1][2])
    j = 1
    while j < len(table) - 1 and v > table[j][0]:
        j += 1
    (v0, m0, p0), (v1, m1, p1) = table[j - 1], table[j]
    u = (v - v0) / (v1 - v0)
    return cmath.rect(m0 + u * (m1 - m0), p0 + u * (p1 - p0))


class SimulatedPrinter:
    """Makes the capture of each run action."""

    def __init__(self, seed: int = 1, noise: float = 150.0):
        self.random = random.Random(seed)
        self.clock = 100.0
        self.noise = noise

    def capture(self, action: dict, *, end: bool = True, params: dict | None = None) -> bytes:
        motor, v, sgn = action["motor"], action["speed"], action["dir"]
        spec = MOTORS[motor]
        tables = (action.get("tables") or {}).get(motor)
        corrections = {}
        for h in (1, 2, 4):
            table = (tables or {}).get("pos" if sgn > 0 else "neg", {}).get(str(h), [])
            corrections[h] = lookup(table, v)
        r2 = (error(motor, 2, v, sgn) + corrections[2]) / 0.03
        harmonics = {}
        for h in (1, 2, 4):
            if h * v / PERIOD > 0.375 * FS:
                continue
            g = response(h, v)
            z = g * (error(motor, h, v, sgn) + corrections[h])
            if h != 2 and 45.0 <= v <= 70.0:
                z += 0.02 * g * r2 * r2 * cmath.rect(1.0, 0.7 * h)
            harmonics[h] = z
        pre, post = action["settle"][1], action["settle"][2]
        c0, c1 = action["cruise"]
        start = self.clock + pre
        t0, t1 = start + c0, start + c1
        stop = start + c1 + c0 + post
        rate = spec["dir_sign"] * sgn * 2.0 * math.pi * v / PERIOD
        angle0 = (action["run"] * 0.7) % (2.0 * math.pi)
        ux, uy = spec["u"][0], spec["u"][1]
        norm = math.hypot(ux, uy)
        ex, ey = ux / norm, uy / norm
        header = {"format": "vo-phase-correction-capture", "version": 1, "tool": "phase_correction",
                  "created": "2026-12-08T01:00:00", "params": dict({
                      "run": action["run"], "motor": motor, "speed": v, "dir": sgn, "cruise": [t0, t1],
                      "angle0": angle0, "angle_rate": rate,
                      "tx_bytes": int(4000 + 10 * v + (3000 if action.get("tables") else 0))}, **(params or {}))}
        out = bytearray(json.dumps(header, separators=(",", ":")).encode() + b"\n")
        n = int((stop - self.clock) * FS)
        gauss = self.random.gauss
        for first in range(0, n, 160):
            count = min(160, n - first)
            out += json.dumps({"m": "run", "n": count}, separators=(",", ":")).encode() + b"\n"
            for i in range(first, first + count):
                t = self.clock + i / FS
                theta = angle0 + rate * (t - t0)
                along = 80.0 * math.sin(2.0 * math.pi * 37.0 * t)
                for h, z in harmonics.items():
                    along += abs(z) * math.cos(h * theta + cmath.phase(z))
                along += self.noise * gauss(0.0, 1.0)
                across = 0.3 * along + 0.5 * self.noise * gauss(0.0, 1.0)
                out += struct.pack("<4d", t, along * ex - across * ey, along * ey + across * ex,
                                   9810.0 + 0.5 * self.noise * gauss(0.0, 1.0))
        if end:
            out += b'{"end":true}\n'
        self.clock = stop + 0.2
        return bytes(out)


def drive(run: Callable[[list[str]], dict], root: Path, session_dir: str, printer: SimulatedPrinter,
          on_action: Callable[[dict], None] | None = None, limit: int = 2000) -> list[dict]:
    """Runs a session whose setup.json is written: start, then a capture and next for every run action."""
    actions = [run(["start", session_dir])]
    while actions[-1]["action"] == "run" and len(actions) <= limit:
        if on_action:
            on_action(actions[-1])
        capture = f"{session_dir}/run-{actions[-1]['run']}.vost"
        (root / capture.lstrip("/")).write_bytes(printer.capture(actions[-1]))
        actions.append(run(["next", session_dir, capture]))
    return actions


def runner(binary: Path, root: Path) -> Callable[[list[str]], dict]:
    env = dict(os.environ, VO_SERVICES_TEST_ROOT=str(root))

    def run(args: list[str]) -> dict:
        result = subprocess.run([str(binary), "phase-correction", *args], env=env, capture_output=True, text=True,
                                timeout=120)
        if result.returncode != 0:
            raise SystemExit(f"phase-correction {args[0]} exited {result.returncode}: {result.stderr.strip()}")
        return json.loads(result.stdout.splitlines()[-1])
    return run


def write_setup(root: Path, session_dir: str, value: dict) -> None:
    path = root / session_dir.lstrip("/")
    path.mkdir(parents=True, exist_ok=True)
    (path / "setup.json").write_text(json.dumps(value))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--binary", type=Path, default=REPO_ROOT / "rust/target/debug/vo-services")
    parser.add_argument("--out", type=Path, default=FIXTURES)
    args = parser.parse_args()
    root = Path(tempfile.mkdtemp(prefix="vo-phase-correction-"))
    try:
        run = runner(args.binary, root)
        results = root / RESULTS.lstrip("/")
        snapshots = {}

        def snapshot(name):
            def take(action):
                done, total = action["progress"]["done"], action["progress"]["total"]
                if name not in snapshots and total and done >= total // 2:
                    snapshots[name] = (results / "progress.json").read_text()
            return take

        printer = SimulatedPrinter(seed=7)
        calibration = "20261208-120000"
        session = f"{SESSIONS}/{calibration}"
        write_setup(root, session, setup("calibrate", calibration))
        actions = drive(run, root, session, printer, snapshot("calibrate"))
        done = actions[-1]
        if done["action"] != "done":
            raise SystemExit(f"The calibration ended with {done}")
        print("\n".join(done["summary"]))
        profile = json.loads((results / "profile.json").read_text())
        verification = "20261208-121500"
        session = f"{SESSIONS}/{verification}"
        write_setup(root, session, setup("verify", verification, profile=profile, seed=11))
        actions = drive(run, root, session, printer, snapshot("verify"))
        if actions[-1]["action"] != "done":
            raise SystemExit(f"The verification ended with {actions[-1]}")
        print("\n".join(actions[-1]["summary"][:3]))
        args.out.mkdir(parents=True, exist_ok=True)
        shutil.copy(results / f"calibration-{calibration}.json", args.out / f"simulated-calibration-{calibration}.json")
        shutil.copy(results / f"verify-{verification}.json", args.out / f"simulated-verify-{verification}.json")
        shutil.copy(results / "profile.json", args.out / "simulated-profile.json")
        for name, text in snapshots.items():
            (args.out / f"simulated-progress-{name}.json").write_text(text)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
