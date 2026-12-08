// This file is part of Valve Oil and a port of parts of klipper-phase-correction
// (https://github.com/tetsu97/klipper-phase-correction, f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7),
// Copyright (C) tetsu97, which follows parts of Prusa Research's Buddy firmware.
// It may be distributed under the terms of the GNU GPLv3 license.

//! `profiles.py`: the profile's tables, their limits and identity, and writing the profile.

use std::path::Path;

use serde_json::{json, Map, Value};
use vo_common::pyjson;

use super::models::{Point, Tables, NSPD};
use super::num::{round_even, significant};
use super::write_atomic;

pub const PROFILE_VERSION: u64 = 2;
/// rad: 25 µm at a 0.8 mm electrical period
pub const MAX_TOTAL_MAG: f64 = 0.195;
/// sum h·mag < 1 keeps the shifted angle monotonic
pub const MONOTONIC_LIMIT: f64 = 0.9;
/// rad per mm/s, summed over the harmonics
pub const MAX_SPEED_SLOPE: f64 = 0.1;
pub const DIRS: [(u8, &str); 2] = [(1, "pos"), (0, "neg")];

/// `validate_points`: speeds ascending, magnitudes at least 0, everything finite, phases continuous.
pub fn validate_points(value: &Value, place: &str) -> Result<Vec<Point>, String> {
    let list = value
        .as_array()
        .ok_or_else(|| format!("{place}: table is not a list"))?;
    if list.len() > NSPD {
        return Err(format!("{place}: {} speed points (max {NSPD})", list.len()));
    }
    let mut out: Vec<Point> = Vec::new();
    for p in list {
        let items = p.as_array().filter(|a| a.len() == 3);
        let items = items.ok_or_else(|| format!("{place}: point {p} is not [speed, mag, phase]"))?;
        let mut q = [0.0; 3];
        for (i, x) in items.iter().enumerate() {
            q[i] = x
                .as_f64()
                .filter(|x| x.is_finite() && !x.is_nan())
                .ok_or_else(|| format!("{place}: non-numeric or non-finite point {p}"))?;
        }
        if q[0] < 0.0 || q[1] < 0.0 {
            return Err(format!("{place}: negative speed or magnitude in {p}"));
        }
        if let Some(prev) = out.last() {
            if q[0] <= prev[0] {
                return Err(format!("{place}: speeds must ascend"));
            }
        }
        if q[2].abs() > 1000.0 {
            return Err(format!("{place}: phase out of range"));
        }
        out.push(q);
    }
    Ok(continuous(out))
}

/// `continuous`: each phase the short way round from the one before.
pub fn continuous(points: Vec<Point>) -> Vec<Point> {
    let mut prev: Option<f64> = None;
    points
        .into_iter()
        .map(|[v, m, mut p]| {
            if let Some(q) = prev {
                p += 2.0 * std::f64::consts::PI * round_even((q - p) / (2.0 * std::f64::consts::PI));
            }
            prev = Some(p);
            [v, m, p]
        })
        .collect()
}

/// `speed_slope`: the largest change of one harmonic's correction per mm/s between neighbouring speeds.
pub fn speed_slope(points: &[Point]) -> f64 {
    points
        .windows(2)
        .filter(|w| w[1][0] > w[0][0])
        .map(|w| ((w[1][1] - w[0][1]).abs() + w[0][1].max(w[1][1]) * (w[1][2] - w[0][2]).abs()) / (w[1][0] - w[0][0]))
        .fold(0.0, f64::max)
}

/// `check_limits`: the bounds of one motor's tables.
pub fn check_limits(tables: &Tables, harmonics: &[u32], place: &str) -> Result<(), String> {
    for d in [0u8, 1] {
        let table = |h: u32| tables.get(&(h, d)).map(Vec::as_slice).unwrap_or(&[]);
        let peak = |h: u32| table(h).iter().map(|p| p[1]).fold(0.0, f64::max);
        let total: f64 = harmonics.iter().map(|&h| peak(h)).sum();
        let mono: f64 = harmonics.iter().map(|&h| h as f64 * peak(h)).sum();
        if total > MAX_TOTAL_MAG || mono > MONOTONIC_LIMIT {
            return Err(format!(
                "{place}: correction too large (sum mag {total:.3} rad > {MAX_TOTAL_MAG:.3} or sum h*mag {mono:.3} > \
                 {MONOTONIC_LIMIT:.2})"
            ));
        }
        let slope: f64 = harmonics.iter().map(|&h| speed_slope(table(h))).sum();
        if slope > MAX_SPEED_SLOPE {
            return Err(format!(
                "{place}: correction changes too fast with speed ({slope:.3} rad per mm/s > {MAX_SPEED_SLOPE:.2}) - \
                 speeds too close together or a broken table"
            ));
        }
    }
    Ok(())
}

pub fn has_tables(tables: &Tables) -> bool {
    tables.values().any(|t| !t.is_empty())
}

/// The profile layout of tables: `{"pos": {"1": [[v, mag, pha], ...]}, "neg": {...}}`.
pub fn tables_json(tables: &Tables, harmonics: &[u32]) -> Value {
    let mut out = Map::new();
    for (d, name) in DIRS {
        let mut per = Map::new();
        for &h in harmonics {
            let pts = tables.get(&(h, d)).cloned().unwrap_or_default();
            per.insert(h.to_string(), json!(pts));
        }
        out.insert(name.into(), Value::Object(per));
    }
    Value::Object(out)
}

/// A motor's tables from the profile layout, validated and limit-checked.
pub fn parse_tables(value: &Value, harmonics: &[u32], place: &str) -> Result<Tables, String> {
    let mut tables = Tables::new();
    let object = match value {
        Value::Null => return Ok(tables),
        Value::Object(o) => o,
        _ => return Err(format!("{place}: 'tables' is not an object")),
    };
    for key in object.keys() {
        if key != "pos" && key != "neg" {
            return Err(format!("{place}: unknown table key {key} (expected pos, neg)"));
        }
    }
    for (d, name) in DIRS {
        let per = match object.get(name) {
            None | Some(Value::Null) => continue,
            Some(Value::Object(per)) => per,
            Some(_) => return Err(format!("{place} {name}: not an object")),
        };
        for (key, pts) in per {
            let h: u32 = key.parse().map_err(|_| format!("{place} {name}: bad harmonic {key}"))?;
            let points = validate_points(pts, &format!("{place} {name} H{key}"))?;
            if harmonics.contains(&h) {
                tables.insert((h, d), points);
            }
        }
    }
    check_limits(&tables, harmonics, place)?;
    Ok(tables)
}

/// `tables_id`: a short identity of one motor's tables, the same before and after a save.
pub fn tables_id(tables: &Tables, harmonics: &[u32]) -> Option<String> {
    if !has_tables(tables) {
        return None;
    }
    let mut hs = harmonics.to_vec();
    hs.sort_unstable();
    let mut parts = Vec::new();
    for d in [0u8, 1] {
        for &h in &hs {
            let pts: Vec<String> = tables
                .get(&(h, d))
                .map(Vec::as_slice)
                .unwrap_or(&[])
                .iter()
                .map(|p| {
                    let xs: Vec<String> = p.iter().map(|&x| pyjson::float_repr(significant(x, 9))).collect();
                    format!("[{}]", xs.join(","))
                })
                .collect();
            parts.push(format!("[{d},{h},[{}]]", pts.join(",")));
        }
    }
    let canon = format!("[{}]", parts.join(","));
    Some(sha1_smol::Sha1::from(canon.as_bytes()).digest().to_string()[..10].to_string())
}

/// A profile entry for a motor, as upstream's `profiles.build` writes it.
pub fn entry(fingerprint: &Value, calibrated: &str, tables: &Tables, harmonics: &[u32], source: &str) -> Value {
    json!({"fingerprint": fingerprint, "calibrated": calibrated, "adopted": null,
        "tables": tables_json(tables, harmonics), "model": "table", "source": source})
}

/// The tables of every motor of a profile, with every number as a float, for comparing two profiles.
fn tables_of(profile: &Value) -> Option<Value> {
    fn floats(v: &Value) -> Value {
        match v {
            Value::Number(n) => json!(n.as_f64()),
            Value::Array(a) => Value::Array(a.iter().map(floats).collect()),
            Value::Object(o) => Value::Object(o.iter().map(|(k, v)| (k.clone(), floats(v))).collect()),
            other => other.clone(),
        }
    }
    let steppers = profile.get("steppers")?.as_object()?;
    let mut out: Vec<(String, Value)> = steppers
        .iter()
        .filter(|(_, e)| e.is_object())
        .map(|(n, e)| (n.clone(), floats(e.get("tables").unwrap_or(&Value::Null))))
        .collect();
    out.sort_by(|a, b| a.0.cmp(&b.0));
    Some(json!(out))
}

/// `backup_previous` and `write_atomic`: keeps the profile at `path` as `profile.prev.json` unless its tables are the
/// same, then writes the new one.
pub fn save(path: &Path, profile: &Value) -> Result<(), String> {
    let old = std::fs::read(path)
        .ok()
        .and_then(|b| serde_json::from_slice::<Value>(&b).ok());
    if let Some(old) = old {
        if tables_of(&old) != tables_of(profile) {
            write_atomic(
                &path.with_file_name("profile.prev.json"),
                &pyjson::dumps_indented(&old, 1, false),
            )?;
        }
    }
    write_atomic(path, &pyjson::dumps_indented(profile, 1, false))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tables(points: &[(u32, u8, Vec<Point>)]) -> Tables {
        points.iter().map(|(h, d, p)| ((*h, *d), p.clone())).collect()
    }

    #[test]
    fn limits_follow_upstream() {
        let ok = tables(&[
            (1, 1, vec![[20.0, 0.01, 0.0], [100.0, 0.02, 0.5]]),
            (2, 1, vec![[0.0, 0.05, 1.0]]),
        ]);
        assert!(check_limits(&ok, &[1, 2, 4], "stepper_x").is_ok());
        let big = tables(&[(1, 0, vec![[0.0, 0.1, 0.0]]), (2, 0, vec![[0.0, 0.1, 0.0]])]);
        let error = check_limits(&big, &[1, 2, 4], "stepper_x").unwrap_err();
        assert!(error.contains("correction too large"), "{error}");
        let steep = tables(&[(1, 1, vec![[20.0, 0.0, 0.0], [20.1, 0.05, 0.0]])]);
        assert!(check_limits(&steep, &[1, 2, 4], "s").unwrap_err().contains("too fast"));
    }

    #[test]
    fn points_are_validated_and_made_continuous() {
        let pts = validate_points(&json!([[10, 0.01, 3.0], [20, 0.01, -3.0]]), "x").unwrap();
        assert!((pts[1][2] - (2.0 * std::f64::consts::PI - 3.0)).abs() < 1e-12);
        assert!(validate_points(&json!([[20, 0.01, 0], [10, 0.01, 0]]), "x").is_err());
        assert!(validate_points(&json!([[20, -0.01, 0]]), "x").is_err());
        assert!(validate_points(&json!([[20, 0.01]]), "x").is_err());
    }
}
