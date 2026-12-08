//! The port against upstream Shake&Tune's own results (`testdata/`, written by `scripts/shaketune_reference.py`).
//! Each reference file describes its synthetic recordings; the samples are made here with the script's arithmetic.

use std::f64::consts::PI;
use std::io::Cursor;

use serde_json::{json, Value};

use super::capture::{self, Capture, Samples};

const CASES: [(&str, &str); 6] = [
    ("input_shaper", include_str!("testdata/input_shaper.json")),
    ("input_shaper_slow", include_str!("testdata/input_shaper_slow.json")),
    ("belts", include_str!("testdata/belts.json")),
    ("static_freq", include_str!("testdata/static_freq.json")),
    ("vibrations", include_str!("testdata/vibrations.json")),
    ("axes_map", include_str!("testdata/axes_map.json")),
];

struct Noise(u64);

impl Noise {
    fn next(&mut self) -> f64 {
        let mut x = self.0;
        x ^= x >> 12;
        x ^= x << 25;
        x ^= x >> 27;
        self.0 = x;
        let out = x.wrapping_mul(0x2545F4914F6CDD1D);
        2.0 * ((out >> 11) as f64 / 9007199254740992.0) - 1.0
    }
}

fn f(v: &Value) -> f64 {
    v.as_f64().unwrap()
}

/// `samples()` in scripts/shaketune_reference.py.
pub fn synth(spec: &Value) -> Samples {
    let fs = f(&spec["fs"]);
    let n = spec["n"].as_u64().unwrap() as usize;
    let t0 = f(&spec["t0"]);
    let seed = spec["seed"].as_u64().unwrap();
    let mut noise = Noise(if seed == 0 { 1 } else { seed });
    let amp_noise = f(&spec["noise"]);
    let gravity: Vec<f64> = spec["gravity"].as_array().unwrap().iter().map(f).collect();
    let direction: Vec<f64> = spec["dir"].as_array().unwrap().iter().map(f).collect();
    let tones: Vec<(f64, f64)> = spec["tones"]
        .as_array()
        .map(|t| t.iter().map(|p| (f(&p[0]), f(&p[1]))).collect())
        .unwrap_or_default();
    let pulses: Vec<(f64, f64, f64)> = spec["pulses"]
        .as_array()
        .map(|t| t.iter().map(|p| (f(&p[0]), f(&p[1]), f(&p[2]))).collect())
        .unwrap_or_default();
    let sweep = &spec["sweep"];
    let duration = n as f64 / fs;
    let mut s_out = Samples::default();
    for i in 0..n {
        let tau = i as f64 / fs;
        let mut s = 0.0;
        for &(freq, a) in &tones {
            s += a * (2.0 * PI * freq * tau).sin();
        }
        if sweep.is_object() {
            let f0 = f(&sweep["f_start"]);
            let f1 = f(&sweep["f_end"]);
            let freq = f0 + (f1 - f0) * tau / duration;
            let phase = 2.0 * PI * (f0 * tau + 0.5 * (f1 - f0) / duration * tau * tau);
            let mut gain = 1.0;
            for mode in sweep["modes"].as_array().unwrap() {
                let (fr, zeta, g) = (f(&mode[0]), f(&mode[1]), f(&mode[2]));
                let r = freq / fr;
                let q = 1.0 - r * r;
                let d = 2.0 * zeta * r;
                gain += g / (q * q + d * d).sqrt();
            }
            s += f(&sweep["accel_per_hz"]) * freq * gain * phase.sin();
        }
        for &(start, end, accel) in &pulses {
            if start <= tau && tau < end {
                s += accel;
            }
        }
        s_out.t.push(t0 + tau);
        let mut row = [0.; 3];
        for k in 0..3 {
            row[k] = gravity[k] + direction[k] * s + amp_noise * noise.next();
        }
        s_out.x.push(row[0]);
        s_out.y.push(row[1]);
        s_out.z.push(row[2]);
    }
    s_out
}

/// A measurement's spec, as `measurement()` in the script makes it: 40 mm/s² of noise, gravity on Z, motion along X,
/// with `fields` set over those.
pub fn measurement(name: &str, fs: f64, seconds: f64, seed: u64, fields: Value) -> Value {
    let mut spec = json!({"name": name, "fs": fs, "n": (fs * seconds).round() as u64, "t0": 100.0 + seed as f64,
        "seed": seed, "noise": 40.0, "gravity": [0.0, 0.0, 9810.0], "dir": [1.0, 0.0, 0.0], "tones": [],
        "sweep": null, "pulses": []});
    for (k, v) in fields.as_object().unwrap() {
        spec[k] = v.clone();
    }
    spec
}

/// A capture of `tool` with `params` and synthetic measurements, and extra records (cruise or rest windows).
pub fn synthetic(tool: &str, params: Value, measurements: &[Value], records: &[Value]) -> Capture {
    let measurements: Vec<(String, Samples)> = measurements
        .iter()
        .map(|m| (m["name"].as_str().unwrap().to_string(), synth(m)))
        .collect();
    let bytes = capture::write_with(tool, &params, &measurements, records, true);
    Capture::open(Box::new(Cursor::new(bytes))).unwrap()
}

pub fn capture_for(case: &Value) -> Capture {
    let spec = &case["synth"];
    let measurements: Vec<(String, Samples)> = spec["measurements"]
        .as_array()
        .unwrap()
        .iter()
        .map(|m| (m["name"].as_str().unwrap().to_string(), synth(m)))
        .collect();
    let bytes = capture::write(spec["tool"].as_str().unwrap(), &spec["params"], &measurements, true);
    Capture::open(Box::new(Cursor::new(bytes))).unwrap()
}

fn probes(n: usize) -> Vec<usize> {
    let mut p: Vec<usize> = (0..8).map(|k| (n * k / 7).min(n - 1)).collect();
    p.dedup();
    p
}

fn floats(v: &Value) -> Vec<f64> {
    v.as_array()
        .unwrap()
        .iter()
        .map(|x| x.as_f64().unwrap_or(f64::NAN))
        .collect()
}

/// `stats2d` in the script.
fn stats2d(v: &Value) -> Value {
    let m: Vec<Vec<f64>> = v.as_array().unwrap().iter().map(floats).collect();
    let (rows, cols) = (m.len(), m[0].len());
    let sum: f64 = m.iter().flatten().sum();
    let max = m.iter().flatten().copied().fold(f64::NEG_INFINITY, f64::max);
    let mut probe = Vec::new();
    for r in probes(rows) {
        for c in probes(cols) {
            probe.push(m[r][c]);
        }
    }
    json!({"shape": [rows, cols], "sum": sum, "max": max, "probe": probe})
}

fn series(v: &Value) -> Value {
    let time = floats(&v[0]);
    let values: Vec<Vec<f64>> = v[1].as_array().unwrap().iter().map(floats).collect();
    let n = time.len();
    json!({"n": n, "time": probes(n).iter().map(|&i| time[i]).collect::<Vec<_>>(),
        "sum": values.iter().map(|s| s.iter().sum::<f64>()).collect::<Vec<_>>(),
        "max_abs": values.iter().map(|s| s.iter().fold(0f64, |m, x| m.max(x.abs()))).collect::<Vec<_>>(),
        "probe": values.iter().map(|s| probes(n).iter().map(|&i| s[i]).collect::<Vec<_>>()).collect::<Vec<_>>()})
}

/// The port's data as the reference file holds upstream's.
fn view(tool: &str, data: &Value) -> Value {
    let mut d = data.clone();
    match tool {
        "input_shaper" | "static_freq" => d["pdata"] = stats2d(&d["pdata"]),
        "vibrations" => d["spectrogram_data"] = stats2d(&d["spectrogram_data"]),
        "axes_map" => {
            for field in ["acceleration_data", "velocity_data"] {
                let s: Vec<Value> = d[field].as_array().unwrap().iter().map(series).collect();
                d[field] = json!(s);
            }
        }
        _ => {}
    }
    d
}

/// Compares `ours` with upstream's `theirs`, numbers within `tolerance` relative to the largest magnitude among
/// their siblings, everything else exactly. Fields only the port has are ignored.
fn compare(path: &str, ours: &Value, theirs: &Value, scale: f64, errors: &mut Vec<String>, worst: &mut f64) {
    match (ours, theirs) {
        (_, Value::Object(t)) => {
            for (k, tv) in t {
                compare(
                    &format!("{path}.{k}"),
                    ours.get(k).unwrap_or(&Value::Null),
                    tv,
                    0.,
                    errors,
                    worst,
                );
            }
        }
        (Value::Array(o), Value::Array(t)) => {
            if o.len() != t.len() {
                errors.push(format!("{path}: {} items, upstream has {}", o.len(), t.len()));
                return;
            }
            let scale = t.iter().filter_map(Value::as_f64).fold(0f64, |m, v| m.max(v.abs()));
            for (i, (a, b)) in o.iter().zip(t).enumerate() {
                compare(&format!("{path}[{i}]"), a, b, scale, errors, worst);
            }
        }
        (Value::Number(_), Value::Number(_)) if theirs.is_f64() || ours.is_f64() => {
            let (a, b) = (ours.as_f64().unwrap(), theirs.as_f64().unwrap());
            let base = scale.max(b.abs()).max(1e-300);
            let error = (a - b).abs() / base;
            *worst = worst.max(error);
            if error > 1e-6 {
                errors.push(format!("{path}: {a} against upstream's {b}"));
            }
        }
        (Value::Null, Value::Number(n)) if n.as_f64().is_some_and(f64::is_nan) => {}
        _ => {
            if ours != theirs {
                errors.push(format!("{path}: {ours} against upstream's {theirs}"));
            }
        }
    }
}

fn check(name: &str, text: &str) -> f64 {
    let case: Value = serde_json::from_str(text).unwrap();
    let tool = case["synth"]["tool"].as_str().unwrap();
    let mut capture = capture_for(&case);
    let found = super::run(&mut capture).unwrap_or_else(|e| panic!("{name}: {e}"));
    let mut errors = Vec::new();
    let mut worst = 0.;
    compare(
        "data",
        &view(tool, &found.data),
        &case["data"],
        0.,
        &mut errors,
        &mut worst,
    );
    let summary: Vec<String> = case["summary"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_str().unwrap().into())
        .collect();
    if found.summary != summary {
        errors.push(format!(
            "summary:\n{}\nupstream's:\n{}",
            found.summary.join("\n"),
            summary.join("\n")
        ));
    }
    assert!(
        errors.is_empty(),
        "{name} differs from upstream:\n{}",
        errors.join("\n")
    );
    worst
}

#[test]
fn input_shaper_matches_upstream() {
    check(CASES[0].0, CASES[0].1);
}

#[test]
fn input_shaper_of_a_slow_sweep_matches_upstream() {
    check(CASES[1].0, CASES[1].1);
}

#[test]
fn belts_match_upstream() {
    check(CASES[2].0, CASES[2].1);
}

#[test]
fn static_frequency_matches_upstream() {
    check(CASES[3].0, CASES[3].1);
}

#[test]
fn vibrations_match_upstream() {
    check(CASES[4].0, CASES[4].1);
}

#[test]
fn axes_map_matches_upstream() {
    check(CASES[5].0, CASES[5].1);
}

#[test]
fn results_are_small_and_rounded() {
    for (name, text) in CASES {
        let case: Value = serde_json::from_str(text).unwrap();
        let mut capture = capture_for(&case);
        let found = super::run(&mut capture).unwrap();
        let document = super::result::document(&capture, "20261206-213000", found);
        assert_eq!(document["tool"], case["synth"]["tool"], "{name}");
        assert_eq!(document["format"], "vo-shaketune-result");
        let size = serde_json::to_string(&document).unwrap().len();
        assert!(size < 2_000_000, "{name}: {size} bytes");
    }
}

#[test]
fn a_flat_belt_spectrum_is_a_mechanical_issue() {
    let case: Value = serde_json::from_str(CASES[2].1).unwrap();
    let mut flat = case.clone();
    // No motion, no noise: both belts' spectra are flat zero
    for m in flat["synth"]["measurements"].as_array_mut().unwrap() {
        m["sweep"] = Value::Null;
        m["noise"] = json!(0.0);
    }
    let mut capture = capture_for(&flat);
    let found = super::run(&mut capture).unwrap();
    assert_eq!(found.data["similarity_factor"], json!(0.0));
    assert_eq!(found.data["mhi"], json!("Mechanical issue detected"));
    assert_eq!(found.summary[0], "Belts estimated similarity: 0.0%");
}

#[test]
fn print_worst_deviation() {
    for (name, text) in CASES {
        let worst = check(name, text);
        eprintln!("{name}: largest relative deviation from upstream {worst:.2e}");
    }
}

#[test]
fn the_comparison_catches_a_difference() {
    let case: Value = serde_json::from_str(CASES[0].1).unwrap();
    let mut changed = case["data"].clone();
    changed["zeta"] = json!(case["data"]["zeta"].as_f64().unwrap() * (1. + 1e-5));
    changed["calibration_data"]["psd_sum"][10] = json!(0.0);
    let mut errors = Vec::new();
    let mut worst = 0.;
    compare("data", &case["data"], &changed, 0., &mut errors, &mut worst);
    assert_eq!(errors.len(), 2, "{errors:?}");
}
