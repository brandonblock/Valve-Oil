// This file is part of Valve Oil and a port of parts of klipper-phase-correction
// (https://github.com/tetsu97/klipper-phase-correction, f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7),
// Copyright (C) tetsu97, which follows parts of Prusa Research's Buddy firmware.
// It may be distributed under the terms of the GNU GPLv3 license.

//! `models.py`: measured points to correction tables (the table model), and the interval checks.

use std::collections::BTreeMap;
use std::f64::consts::PI;

use serde_json::{json, Value};

use super::num::{cdiv, fmt_g, npround, phase, pyround, round_even, C};

pub const NSPD: usize = 16;
pub const TAPER: f64 = 1.15;
pub const LOW_HOLD_HARMONICS: [u32; 2] = [1, 2];
pub const LOW_HOLD_STOCK_WAVE: [u32; 3] = [1, 2, 4];
pub const LOW_RAMP_HARMONICS: [u32; 1] = [4];

/// One table point: speed (mm/s), magnitude (rad), phase (rad).
pub type Point = [f64; 3];

/// `low_hold`: the harmonics that hold their lowest value below the first accepted speed.
pub fn low_hold(fingerprint: &Value) -> &'static [u32] {
    match fingerprint.get("wavetable") {
        None | Some(Value::Null) => &LOW_HOLD_STOCK_WAVE,
        Some(Value::String(s)) if s == "default" => &LOW_HOLD_STOCK_WAVE,
        _ => &LOW_HOLD_HARMONICS,
    }
}

/// `point_weight`: the inverse variance of a fitted correction.
pub fn point_weight(g: C, noise: f64) -> f64 {
    let g = g.norm();
    if noise > 0.0 && g > 0.0 {
        (g / noise).powi(2)
    } else {
        1.0
    }
}

fn phase_unwrapped(points: &[(f64, C)]) -> Vec<(f64, f64, f64)> {
    let mut out = Vec::new();
    let mut prev: Option<f64> = None;
    for &(v, c) in points {
        let mut ph = phase(c);
        if let Some(p) = prev {
            ph += 2.0 * PI * round_even((p - ph) / (2.0 * PI));
        }
        out.push((v, c.norm(), ph));
        prev = Some(ph);
    }
    out
}

/// `table_model`: one point per accepted speed, a ramp in or a hold below them, a taper above.
pub fn table_model(points: &[(f64, C)], plan_speeds: &[f64], vtop: f64, h: u32, hold: &[u32]) -> Vec<Point> {
    let mut pts = points.to_vec();
    pts.sort_by(|a, b| a.0.total_cmp(&b.0));
    if pts.is_empty() {
        return Vec::new();
    }
    let mut out: Vec<Point> = phase_unwrapped(&pts)
        .into_iter()
        // the magnitudes are numpy floats upstream, rounded as numpy rounds
        .map(|(v, m, ph)| [pyround(v, 2), npround(m, 5), pyround(ph, 4)])
        .collect();
    let below: Vec<f64> = plan_speeds.iter().copied().filter(|&v| v < pts[0].0 - 1e-6).collect();
    let max_below = below.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    if !below.is_empty() && pyround(max_below, 2) < out[0][0] && !hold.contains(&h) {
        out.insert(0, [pyround(max_below, 2), 0.0, out[0][2]]);
    }
    let last = out[out.len() - 1];
    if last[0] < vtop - 1.0 {
        out.push([pyround((last[0] * TAPER).min(vtop), 2), 0.0, last[2]]);
    }
    if below.is_empty() && LOW_RAMP_HARMONICS.contains(&h) && !hold.contains(&h) && out[0][1] > 0.0 && out.len() < NSPD
    {
        let [v0, m0, p0] = out[0];
        out.insert(0, [pyround(v0 / 2.0, 2), npround(m0 / 2.0, 5), p0]);
    }
    out.truncate(NSPD);
    out
}

/// The tables of one motor: `(h, dir)` with dir 1 for positive, 0 for negative.
pub type Tables = BTreeMap<(u32, u8), Vec<Point>>;

/// The accepted points of each table, `(h, dir)`: speed, correction, weight.
pub type Measured = BTreeMap<(u32, u8), Vec<(f64, C, f64)>>;

/// `build` with the table model: `measured` holds the accepted points (speed, correction, weight).
pub fn build(
    harmonics: &[u32],
    measured: &Measured,
    plan_speeds: &[f64],
    vtop: f64,
    hold: &[u32],
) -> (Tables, BTreeMap<(u32, u8), String>) {
    let (mut tables, mut notes) = (Tables::new(), BTreeMap::new());
    for &h in harmonics {
        for d in [0u8, 1] {
            let pts = measured.get(&(h, d)).cloned().unwrap_or_default();
            let points: Vec<(f64, C)> = pts.iter().map(|p| (p.0, p.1)).collect();
            tables.insert((h, d), table_model(&points, plan_speeds, vtop, h, hold));
            notes.insert((h, d), format!("table, {} speeds", pts.len()));
        }
    }
    (tables, notes)
}

/// A point of a calibration report as the interval checks read it.
#[derive(Debug, Clone)]
pub struct CheckPoint {
    pub h: u32,
    pub dir: i32,
    pub speed: f64,
    pub c: C,
    pub g: C,
    pub noise: f64,
    pub disp_um: f64,
}

pub const AMBIGUOUS_DEG: f64 = 120.0;
pub const STAKE_UM: f64 = 0.2;
pub const SIGNIF: f64 = 3.0;
pub const DIP: f64 = 0.4;

fn step_deg(h: u32) -> f64 {
    match h {
        1 | 2 => 45.0,
        4 => 75.0,
        _ => 361.0,
    }
}

fn step_ratio(h: u32) -> f64 {
    match h {
        1 => 2.0,
        2 | 4 => 2.5,
        _ => f64::INFINITY,
    }
}

/// `interval_kind`: (turn in degrees, size ratio, "ambiguous" / "step" / none).
pub fn interval_kind(h: u32, ca: C, cb: C) -> (f64, f64, Option<&'static str>) {
    let dphi = phase(cdiv(cb, ca)).to_degrees().abs();
    let ratio = ca.norm().max(cb.norm()) / ca.norm().min(cb.norm());
    let kind = if dphi > AMBIGUOUS_DEG {
        Some("ambiguous")
    } else if dphi > step_deg(h) || ratio > step_ratio(h) {
        Some("step")
    } else {
        None
    };
    (dphi, ratio, kind)
}

/// `interval_checks`: neighbouring accepted speeds whose correction changes more than interpolation can be trusted
/// with, and dips in the probe response.
pub fn interval_checks(accepted: &[CheckPoint], period: f64) -> Value {
    let mut by: BTreeMap<(u32, i32), Vec<&CheckPoint>> = BTreeMap::new();
    for p in accepted {
        by.entry((p.h, p.dir)).or_default().push(p);
    }
    let (mut intervals, mut dips) = (Vec::new(), Vec::new());
    for ((h, d), mut pts) in by {
        pts.sort_by(|a, b| a.speed.total_cmp(&b.speed));
        let gs: Vec<f64> = pts.iter().map(|p| p.g.norm()).collect();
        for i in 0..pts.len().saturating_sub(1) {
            let (a, b) = (pts[i], pts[i + 1]);
            if a.c.norm() < 1e-12 || b.c.norm() < 1e-12 {
                continue;
            }
            let stake = a.disp_um.max(b.disp_um);
            let sig = (a.noise / gs[i].max(1e-30)).hypot(b.noise / gs[i + 1].max(1e-30));
            if stake < STAKE_UM || (sig > 0.0 && (b.c - a.c).norm() / sig < SIGNIF) {
                continue;
            }
            let (dphi, ratio, kind) = interval_kind(h, a.c, b.c);
            if let Some(kind) = kind {
                intervals.push(json!({"h": h, "dir": d, "from": a.speed, "to": b.speed,
                    "dphi_deg": pyround(dphi, 1), "ratio": pyround(ratio, 2), "stake_um": pyround(stake, 3),
                    "kind": kind}));
            }
        }
        for i in 1..pts.len().saturating_sub(1) {
            let reference = (gs[i - 1] * gs[i + 1]).sqrt();
            if reference > 0.0 && gs[i] < DIP * reference {
                dips.push(json!({"h": h, "dir": d, "speed": pts[i].speed,
                    "ratio": pyround(gs[i] / reference, 2),
                    "hz": pyround(h as f64 * pts[i].speed / period, 1)}));
            }
        }
    }
    json!({"intervals": intervals, "dips": dips})
}

/// `interval_note`: one console line for a motor's interval checks, or none.
pub fn interval_note(label: &str, checks: &Value) -> Option<String> {
    let mut iv: Vec<Value> = checks.get("intervals")?.as_array()?.clone();
    if iv.is_empty() {
        return None;
    }
    let f = |x: &Value, k: &str| x.get(k).and_then(Value::as_f64).unwrap_or(0.0);
    iv.sort_by(|a, b| f(b, "stake_um").total_cmp(&f(a, "stake_um")));
    let worst = f(&iv[0], "stake_um");
    let mut mids: Vec<f64> = Vec::new();
    for x in &iv {
        let mid = round_even((f(x, "from") + f(x, "to")) / 2.0);
        if !mids.contains(&mid) {
            mids.push(mid);
        }
    }
    mids.truncate(3);
    mids.sort_by(f64::total_cmp);
    let mut first: Vec<&Value> = iv.iter().take(4).collect();
    first.sort_by(|a, b| {
        f(a, "from")
            .total_cmp(&f(b, "from"))
            .then(f(a, "h").total_cmp(&f(b, "h")))
    });
    let txt: Vec<String> = first
        .iter()
        .map(|x| {
            let ratio = f(x, "ratio");
            format!(
                "{}-{} mm/s (H{}{}: {:.0} deg{})",
                fmt_g(f(x, "from")),
                fmt_g(f(x, "to")),
                f(x, "h") as i64,
                if f(x, "dir") > 0.0 { "+" } else { "-" },
                f(x, "dphi_deg"),
                if ratio > 1.5 {
                    format!(", x{ratio:.1}")
                } else {
                    String::new()
                }
            )
        })
        .collect();
    let more = iv.len() as i64 - 4;
    let mut hz: Vec<f64> = checks
        .get("dips")
        .and_then(Value::as_array)
        .map(|d| {
            d.iter()
                .filter_map(|x| x.get("hz").and_then(Value::as_f64))
                .filter(|&x| x != 0.0)
                .collect()
        })
        .unwrap_or_default();
    hz.sort_by(f64::total_cmp);
    hz.dedup();
    Some(format!(
        "{label}: the correction changes fast between {}{}; between these speeds it is interpolated, not measured{} \
         (largest at stake {worst:.2} um). For measured values add {} to SPEEDS=",
        txt.join(", "),
        if more > 0 {
            format!(" and {more} more")
        } else {
            String::new()
        },
        if hz.is_empty() {
            String::new()
        } else {
            format!(
                "; probe response dips near {} Hz",
                hz.iter()
                    .take(3)
                    .map(|x| format!("{x:.0}"))
                    .collect::<Vec<_>>()
                    .join("/")
            )
        },
        mids.iter().map(|&x| fmt_g(x)).collect::<Vec<_>>().join(",")
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::phase_correction::num::rect;

    #[test]
    fn a_table_ramps_holds_and_tapers() {
        let plan = [19.5, 29.2, 39.0, 50.7, 62.4];
        let pts = [(29.2, rect(0.01, 3.1)), (39.0, rect(0.012, -3.1))];
        // H4 not held: ramps in from the highest rejected speed, tapers above the last
        let t = table_model(&pts, &plan, 62.4, 4, &LOW_HOLD_HARMONICS);
        assert_eq!(t[0], [19.5, 0.0, 3.1]);
        assert_eq!(t[1], [29.2, 0.01, 3.1]);
        // the phase continues past π instead of wrapping
        assert!((t[2][2] - (2.0 * PI - 3.1)).abs() < 1e-3, "{t:?}");
        assert_eq!(t[3][0], pyround(39.0 * TAPER, 2));
        // H1 holds its lowest value
        let t = table_model(&pts, &plan, 62.4, 1, &LOW_HOLD_HARMONICS);
        assert_eq!(t[0][0], 29.2);
    }
}
