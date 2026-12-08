// This file is part of Valve Oil and a port of parts of klipper-phase-correction
// (https://github.com/tetsu97/klipper-phase-correction, f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7),
// Copyright (C) tetsu97, which follows parts of Prusa Research's Buddy firmware.
// It may be distributed under the terms of the GNU GPLv3 license.

//! `metrics.py`: the summary numbers of calibration and verification reports.

use serde_json::{json, Value};

use super::num::sum;

pub const BIG_SKIP_UM: f64 = 0.5;
const T95: [f64; 20] = [
    12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131, 2.120,
    2.110, 2.101, 2.093, 2.086,
];

/// The two-sided 95 % t quantile.
pub fn t95(df: usize) -> Option<f64> {
    match df {
        0 => None,
        d if d <= T95.len() => Some(T95[d - 1]),
        d => Some(1.96 + 2.4 / d as f64),
    }
}

/// `log_ratio_ci`: the geometric mean change of paired log ratios with its 95 % interval.
pub fn log_ratio_ci(lr: &[f64]) -> (Option<f64>, [Option<f64>; 2]) {
    let n = lr.len();
    if n == 0 {
        return (None, [None, None]);
    }
    let mean = sum(lr.iter().copied()) / n as f64;
    if n < 2 {
        return (Some(mean.exp() - 1.0), [None, None]);
    }
    let sd = (sum(lr.iter().map(|x| (x - mean).powi(2))) / (n - 1) as f64).sqrt();
    let half = t95(n - 1).unwrap_or(0.0) * sd / (n as f64).sqrt();
    (
        Some(mean.exp() - 1.0),
        [Some((mean - half).exp() - 1.0), Some((mean + half).exp() - 1.0)],
    )
}

/// `log_avg`: the mean of y over ln(speed), by trapezoids.
pub fn log_avg(speeds: &[f64], ys: &[Option<f64>]) -> Option<f64> {
    let mut pts: Vec<(f64, f64)> = speeds
        .iter()
        .zip(ys)
        .filter_map(|(&v, y)| y.filter(|_| v > 0.0).map(|y| (v, y)))
        .collect();
    pts.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.1.total_cmp(&b.1)));
    if pts.is_empty() {
        return None;
    }
    if pts.len() == 1 || pts[pts.len() - 1].0 == pts[0].0 {
        return Some(pts.iter().map(|p| p.1).sum::<f64>() / pts.len() as f64);
    }
    let mut a = 0.0;
    for w in pts.windows(2) {
        a += (w[0].1 + w[1].1) / 2.0 * (w[1].0 / w[0].0).ln();
    }
    Some(a / (pts[pts.len() - 1].0 / pts[0].0).ln())
}

/// A speed's before and after, and the change.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Cell {
    pub speed: f64,
    pub off_um: Option<f64>,
    pub on_um: Option<f64>,
    pub change: Option<f64>,
}

fn pick(c: &Cell) -> Value {
    json!({"speed": c.speed, "change": c.change, "off_um": c.off_um, "on_um": c.on_um})
}

/// `summarize`: the log-speed averages, their change, and the weakest and best speeds.
pub fn summarize(cells: &[Cell]) -> Option<Value> {
    let valid: Vec<&Cell> = cells
        .iter()
        .filter(|c| c.change.is_some() && c.off_um.is_some() && c.on_um.is_some())
        .collect();
    if valid.is_empty() {
        return None;
    }
    let sp: Vec<f64> = valid.iter().map(|c| c.speed).collect();
    let off = log_avg(&sp, &valid.iter().map(|c| c.off_um).collect::<Vec<_>>());
    let on = log_avg(&sp, &valid.iter().map(|c| c.on_um).collect::<Vec<_>>());
    // Python's max/min keep the first of equal values
    let mut worst = valid[0];
    let mut best = valid[0];
    for c in &valid {
        if c.change > worst.change {
            worst = c;
        }
        if c.change < best.change {
            best = c;
        }
    }
    let change = match (off, on) {
        (Some(off), Some(on)) if off != 0.0 => Some(on / off - 1.0),
        _ => None,
    };
    Some(json!({"change": change, "off_um": off, "on_um": on,
        "lo": sp.iter().copied().fold(f64::INFINITY, f64::min),
        "hi": sp.iter().copied().fold(f64::NEG_INFINITY, f64::max),
        "worst": pick(worst), "best": pick(best)}))
}

/// A calibration point as the summary reads it.
#[derive(Debug, Clone, Copy)]
pub struct CalPoint {
    pub speed: f64,
    pub dir: i32,
    pub disp_um: f64,
    pub resid_um: f64,
    pub ok: bool,
    pub refined: bool,
}

/// `calibration_curve`: per speed, before and after (RSS over harmonics, RMS over directions), skipped points
/// unchanged.
pub fn calibration_curve(report: &[CalPoint]) -> Vec<Cell> {
    let mut speeds: Vec<f64> = report.iter().map(|r| r.speed).collect();
    speeds.sort_by(f64::total_cmp);
    speeds.dedup();
    speeds
        .into_iter()
        .map(|v| {
            let sel: Vec<&CalPoint> = report.iter().filter(|r| r.speed == v).collect();
            let mut dirs: Vec<i32> = sel.iter().map(|r| r.dir).collect();
            dirs.sort_unstable();
            dirs.dedup();
            let nd = dirs.len().max(1) as f64;
            let off = (sel.iter().map(|r| r.disp_um.powi(2)).sum::<f64>() / nd).sqrt();
            let on = (sel
                .iter()
                .map(|r| if r.ok { r.resid_um } else { r.disp_um }.powi(2))
                .sum::<f64>()
                / nd)
                .sqrt();
            Cell {
                speed: v,
                off_um: Some(off),
                on_um: Some(on),
                change: if off > 0.0 { Some(on / off - 1.0) } else { None },
            }
        })
        .collect()
}

pub fn cells_json(cells: &[Cell]) -> Value {
    Value::Array(
        cells
            .iter()
            .map(|c| json!({"speed": c.speed, "off_um": c.off_um, "on_um": c.on_um, "change": c.change}))
            .collect(),
    )
}

/// `calibration_summary`: the expected reduction of one motor's calibration.
pub fn calibration_summary(report: &[CalPoint]) -> Value {
    let ok: Vec<&CalPoint> = report.iter().filter(|r| r.ok).collect();
    if ok.is_empty() {
        return Value::Null;
    }
    let Some(mut s) = summarize(&calibration_curve(report)) else {
        return Value::Null;
    };
    let skipped: Vec<&CalPoint> = report.iter().filter(|r| !r.ok).collect();
    let o = s.as_object_mut().expect("an object");
    o.insert("ok".into(), json!(ok.len()));
    o.insert("n".into(), json!(report.len()));
    o.insert("refined".into(), json!(ok.iter().filter(|r| r.refined).count()));
    o.insert("skipped".into(), json!(skipped.len()));
    o.insert(
        "skipped_big".into(),
        json!(skipped.iter().filter(|r| r.disp_um >= BIG_SKIP_UM).count()),
    );
    s
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn intervals_follow_the_t_table() {
        assert_eq!(t95(0), None);
        assert_eq!(t95(2), Some(4.303));
        let (change, ci) = log_ratio_ci(&[(0.5f64).ln(), (0.5f64).ln()]);
        assert!((change.unwrap() + 0.5).abs() < 1e-12);
        assert!((ci[0].unwrap() + 0.5).abs() < 1e-12);
        assert_eq!(log_avg(&[10.0], &[Some(2.0)]), Some(2.0));
    }
}
