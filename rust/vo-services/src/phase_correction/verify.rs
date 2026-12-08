// This file is part of Valve Oil and a port of parts of klipper-phase-correction
// (https://github.com/tetsu97/klipper-phase-correction, f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7),
// Copyright (C) tetsu97, which follows parts of Prusa Research's Buddy firmware.
// It may be distributed under the terms of the GNU GPLv3 license.

//! `verify.py`: randomised, interleaved off and on runs, and paired log ratios against `off` with the repeats as
//! blocks.

use std::collections::{BTreeMap, BTreeSet};

use serde_json::{json, Map, Value};

use super::metrics::{self, Cell};
use super::num::{fmt_g, mean, median, pct, pyround, SplitMix};

pub const ARMS: [&str; 2] = ["off", "on"];
pub const REFERENCE: &str = "off";
pub const WORSE_RATIO: f64 = 1.3;
pub const WORSE_MIN_UM: f64 = 0.2;
pub const NOISE_SNR: f64 = 2.0;
pub const DIST_FACTOR: f64 = 4.0;
pub const DIST_OTHERS: f64 = 2.0;
pub const DIST_MIN_UM: f64 = 1.0;
pub const DIST_MIN_REPEATS: usize = 4;
pub const DIST_MAX_SHARE: f64 = 1.0 / 3.0;
pub const LINK_WARN: f64 = 0.6;

/// One planned run.
#[derive(Debug, Clone, PartialEq)]
pub struct PlannedRun {
    pub motor: usize,
    pub speed: usize,
    pub rep: usize,
    pub arm: &'static str,
    pub dir: i32,
}

/// `measure_arms`' order: per motor and repeat the speeds shuffled, per speed the arms shuffled, and within an arm
/// the + and − strokes back to back, the first direction random per speed.
pub fn plan(speeds_per_motor: &[usize], repeats: usize, seed: u64) -> Vec<PlannedRun> {
    let mut rng = SplitMix(seed);
    let mut out = Vec::new();
    for (motor, &count) in speeds_per_motor.iter().enumerate() {
        for rep in 0..repeats {
            let mut cells: Vec<usize> = (0..count).collect();
            rng.shuffle(&mut cells);
            for speed in cells {
                let mut order = ARMS.to_vec();
                rng.shuffle(&mut order);
                let dirs = if rng.uniform() < 0.5 { [1, -1] } else { [-1, 1] };
                for arm in order {
                    for dir in dirs {
                        out.push(PlannedRun {
                            motor,
                            speed,
                            rep,
                            arm,
                            dir,
                        });
                    }
                }
            }
        }
    }
    out
}

/// A row's value by harmonic, as upstream looks it up (int or string key).
fn harmonic_value(row: &Value, key: &str, h: u32) -> Option<f64> {
    row.get(key)?.get(h.to_string())?.as_f64()
}

fn out_of_band(row: &Value, h: u32) -> bool {
    row.get("out_of_band")
        .and_then(Value::as_array)
        .is_some_and(|a| a.iter().any(|x| x.as_u64() == Some(h as u64)))
}

fn field<'a>(row: &'a Value, key: &str) -> &'a Value {
    row.get(key).unwrap_or(&Value::Null)
}

fn num(row: &Value, key: &str) -> f64 {
    field(row, key).as_f64().unwrap_or(f64::NAN)
}

fn rep(row: &Value) -> i64 {
    field(row, "rep").as_i64().unwrap_or(0)
}

fn dir(row: &Value) -> i64 {
    field(row, "dir").as_i64().unwrap_or(0)
}

fn arm(row: &Value) -> &str {
    field(row, "arm").as_str().unwrap_or("")
}

fn motor(row: &Value) -> &str {
    row.get("motor")
        .or_else(|| row.get("stepper"))
        .and_then(Value::as_str)
        .unwrap_or("")
}

/// A disturbed stroke: repeat, speed, direction, arm, harmonic.
pub type Disturbed = (i64, f64, i64, String, u32);

/// `disturbed`: strokes with one harmonic far above the other repeats' median and the others normal.
pub fn disturbed(rows: &[Value], name: &str, hs: &[u32]) -> Vec<Disturbed> {
    type Group<'a> = ((f64, i64, String), Vec<&'a Value>);
    let mut groups: Vec<Group> = Vec::new();
    for r in rows.iter().filter(|r| motor(r) == name) {
        let key = (num(r, "speed"), dir(r), arm(r).to_string());
        match groups.iter_mut().find(|g| g.0 == key) {
            Some(g) => g.1.push(r),
            None => groups.push((key, vec![r])),
        }
    }
    groups.sort_by(|a, b| {
        a.0 .0
            .total_cmp(&b.0 .0)
            .then(a.0 .1.cmp(&b.0 .1))
            .then(a.0 .2.cmp(&b.0 .2))
    });
    let mut out = Vec::new();
    for ((v, sgn, a), mut g) in groups {
        if g.len() < DIST_MIN_REPEATS {
            continue;
        }
        let mut med: Vec<(u32, f64)> = Vec::new();
        for &h in hs {
            let xs: Vec<f64> = g
                .iter()
                .filter(|r| !out_of_band(r, h))
                .filter_map(|r| harmonic_value(r, "disp_h", h))
                .collect();
            if xs.len() >= DIST_MIN_REPEATS {
                med.push((h, median(&xs)));
            }
        }
        g.sort_by_key(|r| rep(r));
        for r in g {
            let noise = |h: u32| harmonic_value(r, "noise_h", h).unwrap_or(0.0);
            let hits: Vec<u32> = med
                .iter()
                .filter(|(h, m)| {
                    harmonic_value(r, "disp_h", *h)
                        .is_some_and(|x| x > DIST_FACTOR * m.max(noise(*h)) && x - m > DIST_MIN_UM)
                })
                .map(|(h, _)| *h)
                .collect();
            if hits.len() != 1 {
                continue;
            }
            let h = hits[0];
            let calm = med.iter().all(|(o, mo)| {
                *o == h || !harmonic_value(r, "disp_h", *o).is_some_and(|x| x > DIST_OTHERS * mo.max(noise(*o)))
            });
            if calm {
                out.push((rep(r), v, sgn, a.clone(), h));
            }
        }
    }
    out
}

/// `drop_keys`: the (repeat, speed, direction) strokes to leave out, and the speeds with too many to leave out.
pub fn drop_keys(dist: &[Disturbed], repeats: usize) -> (BTreeSet<(i64, u64, i64)>, Vec<f64>) {
    let mut by_v: Vec<(f64, BTreeSet<(i64, i64)>)> = Vec::new();
    for (rep, v, sgn, _, _) in dist {
        match by_v.iter_mut().find(|e| e.0 == *v) {
            Some(e) => {
                e.1.insert((*rep, *sgn));
            }
            None => by_v.push((*v, BTreeSet::from([(*rep, *sgn)]))),
        }
    }
    by_v.sort_by(|a, b| a.0.total_cmp(&b.0));
    let (mut keys, mut kept) = (BTreeSet::new(), Vec::new());
    for (v, ks) in by_v {
        if ks.len() as f64 <= DIST_MAX_SHARE * 2.0 * repeats as f64 {
            keys.extend(ks.into_iter().map(|(rep, sgn)| (rep, v.to_bits(), sgn)));
        } else {
            kept.push(v);
        }
    }
    (keys, kept)
}

type Pairs = Vec<((i64, u64), Vec<(f64, f64)>)>;

/// `pairs`: per (repeat, speed) the (reference, arm) values measured in the same repeat, speed and direction.
fn pairs(rows: &[Value], name: &str, metric: &str, reference: &str, arm_name: &str) -> Pairs {
    let mut val: Vec<((i64, u64, i64, String), f64)> = Vec::new();
    for r in rows
        .iter()
        .filter(|r| motor(r) == name && (arm(r) == reference || arm(r) == arm_name))
    {
        let key = (rep(r), num(r, "speed").to_bits(), dir(r), arm(r).to_string());
        let x = num(r, metric);
        match val.iter_mut().find(|e| e.0 == key) {
            Some(e) => e.1 = x,
            None => val.push((key, x)),
        }
    }
    let mut out: Pairs = Vec::new();
    for ((k, v, sgn, a), x) in &val {
        if a != reference {
            continue;
        }
        let y = val
            .iter()
            .find(|e| e.0 == (*k, *v, *sgn, arm_name.to_string()))
            .map(|e| e.1);
        if let Some(y) = y {
            if *x > 0.0 && y > 0.0 {
                match out.iter_mut().find(|e| e.0 == (*k, *v)) {
                    Some(e) => e.1.push((*x, y)),
                    None => out.push(((*k, *v), vec![(*x, y)])),
                }
            }
        }
    }
    out
}

fn ci_json(ci: [Option<f64>; 2]) -> Value {
    json!([ci[0], ci[1]])
}

/// `compare`: the paired change of `arm` against `reference` per speed, overall, and in total.
pub fn compare(rows: &[Value], name: &str, speeds: &[f64], metric: &str, reference: &str, arm_name: &str) -> Value {
    let pairs = pairs(rows, name, metric, reference, arm_name);
    let (mut allr, mut cells, mut cells_json) = (Vec::new(), Vec::new(), Vec::new());
    for &v in speeds {
        let mut per_rep: Vec<(i64, Vec<f64>)> = Vec::new();
        let (mut off_v, mut on_v) = (Vec::new(), Vec::new());
        for ((k, sv), p) in &pairs {
            if *sv != v.to_bits() {
                continue;
            }
            per_rep.push((*k, p.iter().map(|(x, y)| (y / x).ln()).collect()));
            off_v.extend(p.iter().map(|q| q.0));
            on_v.extend(p.iter().map(|q| q.1));
        }
        per_rep.sort_by_key(|e| e.0);
        let lr: Vec<f64> = per_rep.iter().map(|(_, x)| mean(x)).collect();
        allr.extend(lr.iter().copied());
        let (change, ci) = metrics::log_ratio_ci(&lr);
        let cell = Cell {
            speed: v,
            off_um: (!off_v.is_empty()).then(|| mean(&off_v)),
            on_um: (!on_v.is_empty()).then(|| mean(&on_v)),
            change,
        };
        cells.push(cell);
        cells_json.push(
            json!({"speed": v, "pairs": per_rep.iter().map(|e| e.1.len()).sum::<usize>(),
            "blocks": lr.len(), "off_um": cell.off_um, "on_um": cell.on_um, "change": change, "ci": ci_json(ci)}),
        );
    }
    let overall = (!allr.is_empty()).then(|| mean(&allr).exp() - 1.0);
    let mut out = Map::new();
    out.insert("cells".into(), Value::Array(cells_json));
    out.insert("overall".into(), json!(overall));
    if let Some(s) = metrics::summarize(&cells) {
        out.insert("worst".into(), s["worst"].clone());
        out.insert("best".into(), s["best"].clone());
    }
    out.insert("total".into(), total(&pairs, speeds));
    Value::Object(out)
}

/// `total`: vibration averaged over log speed per repeat, then the mean log ratio with its interval.
fn total(pairs: &Pairs, speeds: &[f64]) -> Value {
    let reps: BTreeSet<i64> = pairs.iter().map(|e| e.0 .0).collect();
    let (mut lr, mut offs, mut ons) = (Vec::new(), Vec::new(), Vec::new());
    for k in reps {
        let find = |v: f64| pairs.iter().find(|e| e.0 == (k, v.to_bits())).map(|e| &e.1);
        let sp: Vec<f64> = speeds.iter().copied().filter(|&v| find(v).is_some()).collect();
        let off = metrics::log_avg(
            &sp,
            &sp.iter()
                .map(|&v| Some(mean(&find(v).expect("present").iter().map(|p| p.0).collect::<Vec<_>>())))
                .collect::<Vec<_>>(),
        );
        let on = metrics::log_avg(
            &sp,
            &sp.iter()
                .map(|&v| Some(mean(&find(v).expect("present").iter().map(|p| p.1).collect::<Vec<_>>())))
                .collect::<Vec<_>>(),
        );
        if let (Some(off), Some(on)) = (off, on) {
            if off > 0.0 && on > 0.0 {
                lr.push((on / off).ln());
                offs.push(off);
                ons.push(on);
            }
        }
    }
    if lr.is_empty() {
        return json!({"change": null, "ci": [null, null], "off_um": null, "on_um": null});
    }
    let (change, ci) = metrics::log_ratio_ci(&lr);
    json!({"change": change, "ci": ci_json(ci), "off_um": mean(&offs), "on_um": mean(&ons)})
}

/// Per speed and harmonic, the values of `key` of each arm over repeats and directions.
fn cell_values(rows: &[Value], name: &str, v: f64, h: u32, arms: &[&str], key: &str) -> BTreeMap<String, Vec<f64>> {
    let mut vals: BTreeMap<String, Vec<f64>> = BTreeMap::new();
    for r in rows {
        if motor(r) != name || num(r, "speed") != v || !arms.contains(&arm(r)) || out_of_band(r, h) {
            continue;
        }
        if let Some(x) = harmonic_value(r, key, h) {
            vals.entry(arm(r).to_string()).or_default().push(x);
        }
    }
    vals
}

/// `unreadable`: harmonics the reference arm doesn't lift above `NOISE_SNR` × the noise.
pub fn unreadable(rows: &[Value], name: &str, speeds: &[f64], hs: &[u32], reference: &str) -> Vec<Value> {
    let mut out = Vec::new();
    for &v in speeds {
        for &h in hs {
            let noise: Vec<f64> = cell_values(rows, name, v, h, &[reference], "noise_h")
                .into_values()
                .flatten()
                .collect();
            let a = cell_values(rows, name, v, h, &[reference], "disp_h")
                .remove(reference)
                .unwrap_or_default();
            if noise.is_empty() || a.is_empty() {
                continue;
            }
            let nm = noise.iter().sum::<f64>() / noise.len() as f64;
            let am = a.iter().sum::<f64>() / a.len() as f64;
            if am < NOISE_SNR * nm {
                out.push(json!({"speed": v, "h": h, "ref_um": pyround(am, 3), "noise_um": pyround(nm, 3)}));
            }
        }
    }
    out
}

/// `worse_harmonics`: harmonics the arm makes clearly worse than the reference.
pub fn worse_harmonics(
    rows: &[Value],
    name: &str,
    speeds: &[f64],
    hs: &[u32],
    reference: &str,
    arm_name: &str,
) -> Vec<Value> {
    let mut out = Vec::new();
    for &v in speeds {
        for &h in hs {
            let vals = cell_values(rows, name, v, h, &[reference, arm_name], "disp_h");
            let (a, b) = (
                vals.get(reference).cloned().unwrap_or_default(),
                vals.get(arm_name).cloned().unwrap_or_default(),
            );
            if a.len() < 2 || b.len() < 2 {
                continue;
            }
            let ma = a.iter().sum::<f64>() / a.len() as f64;
            let mb = b.iter().sum::<f64>() / b.len() as f64;
            let va = a.iter().map(|x| (x - ma).powi(2)).sum::<f64>() / (a.len() - 1) as f64;
            let vb = b.iter().map(|x| (x - mb).powi(2)).sum::<f64>() / (b.len() - 1) as f64;
            let se = (va / a.len() as f64 + vb / b.len() as f64).sqrt();
            if mb > WORSE_RATIO * ma && mb - ma > WORSE_MIN_UM.max(2.0 * se) {
                out.push(json!({"speed": v, "h": h, "ref_um": pyround(ma, 3), "arm_um": pyround(mb, 3)}));
            }
        }
    }
    out
}

/// `sweep_curves`: each harmonic's mean displacement per speed and arm.
pub fn sweep_curves(rows: &[Value], name: &str, speeds: &[f64], hs: &[u32], arms: &[&str]) -> Value {
    let mut out = Map::new();
    for &a in arms {
        let mut per = Map::new();
        for &h in hs {
            let values: Vec<Value> = speeds
                .iter()
                .map(|&v| {
                    let xs = cell_values(rows, name, v, h, &[a], "disp_h")
                        .remove(a)
                        .unwrap_or_default();
                    if xs.is_empty() {
                        Value::Null
                    } else {
                        json!(pyround(xs.iter().sum::<f64>() / xs.len() as f64, 4))
                    }
                })
                .collect();
            per.insert(h.to_string(), Value::Array(values));
        }
        out.insert(a.to_string(), Value::Object(per));
    }
    json!({"speeds": speeds, "harmonics": hs, "arms": out})
}

/// `link_report` for one MCU's motors: the step data the correction adds, KB/s per speed.
pub fn link_rates(rows: &[Value], name: &str, plan: &[(f64, f64)]) -> BTreeMap<u64, f64> {
    let mut rates = BTreeMap::new();
    for &(v, delta) in plan {
        let (mut with, mut without) = (Vec::new(), Vec::new());
        for r in rows.iter().filter(|r| motor(r) == name && num(r, "speed") == v) {
            if let Some(tx) = field(r, "tx_bytes").as_f64() {
                if arm(r) == REFERENCE {
                    without.push(tx);
                } else {
                    with.push(tx);
                }
            }
        }
        if !with.is_empty() && !without.is_empty() && delta > 0.0 {
            let extra = median(&with) - median(&without);
            rates.insert(v.to_bits(), extra.max(0.0) / (delta / v) / 1000.0);
        }
    }
    rates
}

/// The console lines of one motor's comparison.
pub fn motor_lines(label: &str, speeds: &[f64], harmonic: &Value, band: &Value) -> Vec<String> {
    let f = |v: &Value, k: &str| v.get(k).and_then(Value::as_f64);
    let th = &harmonic["total"];
    let tb = &band["total"];
    let mut lines = Vec::new();
    match (f(th, "change"), harmonic.get("worst")) {
        (Some(change), Some(w)) => {
            let b = &harmonic["best"];
            lines.push(format!(
                "{label}: motor vibration {} (average over {}-{} mm/s {:.2} -> {:.2} um; per speed {} .. {}, weakest {} \
                 mm/s; typical speed {}), all vibration >=20 Hz {}",
                pct(Some(change)),
                fmt_g(speeds[0]),
                fmt_g(speeds[speeds.len() - 1]),
                f(th, "off_um").unwrap_or(0.0),
                f(th, "on_um").unwrap_or(0.0),
                pct(f(w, "change")),
                pct(f(b, "change")),
                fmt_g(f(w, "speed").unwrap_or(0.0)),
                pct(f(harmonic, "overall")),
                pct(f(tb, "change"))
            ));
        }
        _ => lines.push(format!("{label}: no valid pairs")),
    }
    for c in harmonic["cells"].as_array().into_iter().flatten() {
        let speed = f(c, "speed").unwrap_or(0.0);
        match f(c, "change") {
            None => lines.push(format!("  {speed:5.0} mm/s: no valid pairs")),
            Some(change) => lines.push(format!(
                "  {speed:5.0} mm/s: {:.2} -> {:.2} um ({} [{}, {}])",
                f(c, "off_um").unwrap_or(0.0),
                f(c, "on_um").unwrap_or(0.0),
                pct(Some(change)),
                pct(c["ci"][0].as_f64()),
                pct(c["ci"][1].as_f64())
            )),
        }
    }
    lines
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_plan_pairs_every_run() {
        let runs = plan(&[3, 2], 3, 7);
        assert_eq!(runs.len(), (3 + 2) * 3 * 2 * 2);
        // within a speed of a repeat, each arm's two directions are back to back
        for chunk in runs.chunks(2) {
            assert_eq!(
                (chunk[0].arm, chunk[0].speed, chunk[0].rep),
                (chunk[1].arm, chunk[1].speed, chunk[1].rep)
            );
            assert_eq!(chunk[0].dir, -chunk[1].dir);
        }
        assert_eq!(plan(&[3, 2], 3, 7), runs);
        assert_ne!(plan(&[3, 2], 3, 8), runs);
    }
}
