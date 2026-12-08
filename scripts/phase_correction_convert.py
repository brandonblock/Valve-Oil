#!/usr/bin/env python3
"""Converts klipper-phase-correction's calibration and verification reports to Valve Oil's report format.

Valve Oil's format is described in rust/vo-services/src/phase_correction/README.md. Upstream is
tetsu97/klipper-phase-correction (GPL-3.0, Copyright tetsu97), report schema 3 as of
f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7. The summary numbers follow its metrics.py and verify.py, and the console
lines are the ones `vo-services phase-correction` writes.

    python3 scripts/phase_correction_convert.py <upstream report.json> <output.json>
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

BIG_SKIP_UM = 0.5
_T95 = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131,
        2.120, 2.110, 2.101, 2.093, 2.086)
SIGNIFICANT = 7


# ---------------------------------------------------------- upstream metrics
def log_avg(speeds, ys):
    pts = sorted((v, y) for v, y in zip(speeds, ys) if y is not None and v and v > 0)
    if not pts:
        return None
    if len(pts) == 1 or pts[-1][0] == pts[0][0]:
        return float(sum(y for _, y in pts)) / len(pts)
    a = 0.0
    for (v0, y0), (v1, y1) in zip(pts, pts[1:]):
        a += (y0 + y1) / 2.0 * math.log(v1 / v0)
    return a / math.log(pts[-1][0] / pts[0][0])


def summarize(cells):
    valid = [c for c in cells if c.get("change") is not None and c.get("off_um") is not None
             and c.get("on_um") is not None]
    if not valid:
        return None
    sp = [c["speed"] for c in valid]
    off = log_avg(sp, [c["off_um"] for c in valid])
    on = log_avg(sp, [c["on_um"] for c in valid])
    pick = ("speed", "change", "off_um", "on_um")
    worst = max(valid, key=lambda c: c["change"])
    best = min(valid, key=lambda c: c["change"])
    return {"change": on / off - 1.0 if off else None, "off_um": off, "on_um": on, "lo": min(sp), "hi": max(sp),
            "worst": {k: worst[k] for k in pick}, "best": {k: best[k] for k in pick}}


def calibration_curve(report):
    cells = []
    for v in sorted({r["speed"] for r in report}):
        sel = [r for r in report if r["speed"] == v]
        nd = len({r["dir"] for r in sel}) or 1
        off = math.sqrt(sum(r["disp_um"] ** 2 for r in sel) / nd)
        on = math.sqrt(sum((r["resid_um"] if r["ok"] else r["disp_um"]) ** 2 for r in sel) / nd)
        cells.append({"speed": v, "off_um": off, "on_um": on, "change": on / off - 1.0 if off > 0 else None})
    return cells


def calibration_summary(report):
    ok = [r for r in report if r["ok"]]
    if not ok:
        return None
    s = summarize(calibration_curve(report))
    if s is None:
        return None
    skipped = [r for r in report if not r["ok"]]
    s.update(ok=len(ok), n=len(report), refined=sum(1 for r in ok if r.get("refined")), skipped=len(skipped),
             skipped_big=sum(1 for r in skipped if r["disp_um"] >= BIG_SKIP_UM))
    return s


def sweep_curves(rows, name, speeds, hs, arms):
    acc = {}
    for r in rows:
        if r["stepper"] != name:
            continue
        for h in hs:
            if h in r.get("out_of_band", ()):
                continue
            x = r["disp_h"].get(str(h))
            if x is not None:
                acc.setdefault((r["arm"], h, r["speed"]), []).append(x)
    out = {"speeds": list(speeds), "harmonics": list(hs), "arms": {}}
    for arm in arms:
        out["arms"][arm] = {str(h): [round(sum(v) / len(v), 4) if v else None
                                     for v in (acc.get((arm, h, s), []) for s in speeds)] for h in hs}
    return out


# -------------------------------------------------------------- console lines
def pct(x):
    return "%+.0f%%" % (100 * x) if x is not None else "n/a"


def calibration_line(label, points, summary, kept):
    """The console line `vo-services phase-correction` writes for a calibrated motor."""
    if kept:
        return "%s: no usable point - previous calibration kept" % label
    if summary is None:
        return "%s: no usable point" % label
    return ("%s: %d/%d points corrected (%d refined), in-run estimate %+.0f%% (%g-%g mm/s, %.2f -> %.2f um, skipped "
            "points unchanged), weakest %g mm/s %+.0f%%" % (
                label, summary["ok"], summary["n"], summary["refined"], 100.0 * summary["change"], summary["lo"],
                summary["hi"], summary["off_um"], summary["on_um"], summary["worst"]["speed"],
                100.0 * summary["worst"]["change"]))


def verify_line(label, speeds, harmonic, band):
    th, tb = harmonic["total"], band["total"]
    if th["change"] is None or "worst" not in harmonic:
        return "%s: no valid pairs" % label
    w, b = harmonic["worst"], harmonic["best"]
    return ("%s: motor vibration %s (average over %g-%g mm/s %.2f -> %.2f um; per speed %s .. %s, weakest %g mm/s; "
            "typical speed %s), all vibration >=20 Hz %s" % (
                label, pct(th["change"]), speeds[0], speeds[-1], th["off_um"], th["on_um"], pct(w["change"]),
                pct(b["change"]), w["speed"], pct(harmonic["overall"]), pct(tb["change"])))


# ------------------------------------------------------------------ helpers
def pair(z):
    return [z.real, z.imag]


def phasor_um(z, h, v, period):
    """Displacement (um, complex) of an acceleration lock-in value at h x speed / period."""
    w = 2.0 * math.pi * h * v / period
    return pair(-1000.0 * complex(*z) / (w * w))


def tables_layout(tables):
    """Upstream's {"1-pos": [...]} as the profile's {"pos": {"1": [...]}}."""
    out = {"pos": {}, "neg": {}}
    for key, pts in sorted(tables.items(), key=lambda kv: int(kv[0].split("-")[0])):
        h, d = key.split("-")
        out[d][h] = pts
    return out


def round_floats(value):
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return float("%.*g" % (SIGNIFICANT, value))
    if isinstance(value, dict):
        return {k: round_floats(v) for k, v in value.items()}
    if isinstance(value, list):
        return [round_floats(v) for v in value]
    return value


def iso(meta_time):
    """Upstream's local "2026-12-08 01:24:11" as the report's time, without a zone it doesn't record."""
    return meta_time.replace(" ", "T") if meta_time else None


# --------------------------------------------------------------- converters
def convert_calibration(up):
    motors, lines, warnings = {}, [], []
    runs_by_motor = {}
    for run in up.get("runs") or []:
        runs_by_motor.setdefault(run["stepper"], run)
    runs = []
    for i, run in enumerate(up.get("runs") or [], 1):
        u = run["u"]
        norm = math.hypot(u[0], u[1])
        z = {h: pair((complex(*xyz[0]) * u[0] + complex(*xyz[1]) * u[1]) / norm) for h, xyz in run["z3"].items()}
        runs.append({"run": i, "motor": run["stepper"], "speed": run["speed"], "dir": run["dir"], "kind": run["kind"],
                     "cs": (run.get("cs") or {}).get(run["stepper"], {}), "z": z, "noise": run["noise"],
                     "z3": run["z3"], "samples": run["samples"], "fs": run["fs"], "t_cruise": run["t_cruise"],
                     "tx_bytes": run.get("tx_bytes")})
    for name, st in up["steppers"].items():
        period = st["period_mm"]
        points = []
        for r in st["report"]:
            p = {"speed": r["speed"], "dir": r["dir"], "h": r["h"], "freq_hz": r["h"] * r["speed"] / period,
                 "before_um": r["disp_um"], "after_um": r["resid_um"],
                 "before_phasor_um": phasor_um(r["d"], r["h"], r["speed"], period),
                 "after_phasor_um": phasor_um(r["resid"], r["h"], r["speed"], period),
                 "ok": r["ok"], "why": r["why"], "retried": r["retried"], "refined": r["refined"]}
            if "weak_retry" in r:
                p["weak_retry"] = r["weak_retry"]
            p.update({k: r[k] for k in ("c", "d", "G", "resid", "base", "noise", "fit_rms")})
            points.append(p)
        tables = tables_layout(st.get("tables") or {})
        kept = not any(pts for per in tables.values() for pts in per.values())
        summary = calibration_summary(st["report"])
        lines.append(calibration_line(name, st["report"], summary, kept))
        u = (runs_by_motor.get(name) or {}).get("u")
        motors[name] = {
            "period_mm": period, "u": u, "fingerprint": st.get("fingerprint"), "accel": st.get("accel"),
            "speeds": st["speeds"], "skipped": [], "kept_previous": kept, "points": points,
            "curve": calibration_curve(st["report"]), "summary": summary, "tables": tables,
            "notes": tables_layout(st.get("notes") or {}), "tables_id": (up.get("tables_id") or {}).get(name),
            "interval_checks": st.get("interval_checks"), "axes_check": (up.get("axes_check") or {}).get(name)}
    rates = up.get("accel_rates") or {}
    meta = up.get("meta") or {}
    return {
        "format": "vo-phase-correction-calibration", "version": 1, "source": "upstream", "session": up["session"],
        "finished": iso(meta.get("time")), "harmonics": up["harmonics"], "center": up["center"][:2],
        "accel": up.get("accel"), "accel_rate": next(iter(rates.values()), None),
        "profile": "profile.json" if any(not m["kept_previous"] for m in motors.values()) else None,
        "summary": lines, "warnings": warnings, "meta": meta, "motors": motors, "runs": runs}


def convert_verify(up):
    if up.get("arms") != ["off", "on"]:
        raise SystemExit("Only an off/on verification converts.")
    rows_up = up["rows"]
    spectra = up.get("spectra") or {}
    lines, warnings, motors = [], [], {}
    hs = (up.get("meta") or {}).get("harmonics") or [1, 2, 4]
    for name, res in (up.get("by_arm") or {}).get("on", {}).items():
        spec = spectra.get(name) or {}
        speeds = spec.get("speeds") or sorted({r["speed"] for r in rows_up if r["stepper"] == name})
        period = spec.get("period_mm")
        band_hz = next((r["band_hz"] for r in rows_up if r["stepper"] == name), [20.0, 1400.0])
        harmonic, band = dict(res["disp_harm"]), dict(res["disp_band"], band_hz=band_hz)
        lines.append(verify_line(name, speeds, harmonic, band))
        for c in harmonic["cells"]:
            if c["change"] is None:
                lines.append("  %5.0f mm/s: no valid pairs" % c["speed"])
            else:
                lines.append("  %5.0f mm/s: %.2f -> %.2f um (%s [%s, %s])" % (
                    c["speed"], c["off_um"], c["on_um"], pct(c["change"]), pct(c["ci"][0]), pct(c["ci"][1])))
        motors[name] = {
            "period_mm": period, "speeds": speeds, "skipped": [], "harmonic": harmonic, "band": band,
            "per_harmonic": sweep_curves(rows_up, name, speeds, hs, ["off", "on"]),
            "spectra": {"edges": spec.get("edges"), "speeds": speeds, "arms": spec.get("arms")},
            "unreadable": (up.get("unreadable") or {}).get(name, []),
            "worse": ((up.get("worse") or {}).get("on") or {}).get(name, []),
            "disturbed": (up.get("disturbed") or {}).get(name),
            "axes_check": (up.get("axes_check") or {}).get(name)}
    rows = []
    for r in rows_up:
        period = motors.get(r["stepper"], {}).get("period_mm")
        row = {"motor": r["stepper"], **{k: r.get(k) for k in ("rep", "speed", "dir", "arm", "disp_h", "noise_h",
                                                              "z_h", "disp_harm", "disp_band", "band_hz",
                                                              "out_of_band", "tx_bytes", "cs_actual", "stealth")}}
        row["phasor_um"] = {h: phasor_um(z, int(h), r["speed"], period) for h, z in (r.get("z_h") or {}).items()}
        if "disturbed" in r:
            row["disturbed"] = r["disturbed"]
        rows.append(row)
    for mcu, lk in sorted((up.get("link") or {}).items()):
        pts = ", ".join("%g KB/s at %g mm/s" % (k, v) for v, k in zip(lk["speeds"], lk["kBs"]) if k is not None)
        if pts:
            cap = "%s, about %g KB/s" % (lk["kind"], lk["budget_kBs"]) if lk.get("budget_kBs") else lk["kind"]
            lines.append("link to MCU '%s' (%s): the correction adds %s (all its corrected motors turning)"
                         % (mcu, cap, pts))
    rates = up.get("accel_rates") or {}
    meta = up.get("meta") or {}
    return {
        "format": "vo-phase-correction-verify", "version": 1, "source": "upstream", "session": up["session"],
        "finished": iso(meta.get("time")), "harmonics": hs, "repeats": up["repeats"], "arms": up["arms"],
        "reference": up["reference"], "accel_rate": next(iter(rates.values()), None),
        "tables_id": up.get("tables_id"), "summary": lines, "warnings": warnings, "meta": meta, "motors": motors,
        "link": up.get("link"), "rows": rows}


def convert(up):
    if up.get("schema") != 3:
        raise SystemExit("Only upstream's report schema 3 converts.")
    kind = up.get("type")
    if kind == "calibration":
        return convert_calibration(up)
    if kind == "verify":
        return convert_verify(up)
    raise SystemExit("The file isn't an upstream calibration or verification report.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.report.open() as f:
        up = json.load(f)
    out = round_floats(convert(up))
    args.output.write_text(json.dumps(out, separators=(",", ":"), allow_nan=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
