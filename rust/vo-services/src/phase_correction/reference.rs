// This file is part of Valve Oil and a port of parts of klipper-phase-correction
// (https://github.com/tetsu97/klipper-phase-correction, f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7),
// Copyright (C) tetsu97, which follows parts of Prusa Research's Buddy firmware.
// It may be distributed under the terms of the GNU GPLv3 license.

//! Parity with upstream: `testdata/` holds what `scripts/phase_correction_reference.py` computed with upstream's own
//! Python. These tests make the same inputs and require the same results (`README.md`, "Checking against upstream").

use std::collections::BTreeMap;
use std::f64::consts::PI;

use serde_json::{json, Value};

use super::calibrate::{self, Lock, MotorPlan, Record, Step, WeakRetry};
use super::lockin::{self, displacement_um, Cruise};
use super::metrics::{self, CalPoint};
use super::models;
use super::num::{cdiv, rect, SplitMix, C};
use super::plan::{self, Geometry};
use super::profiles;
use super::verify;

fn load(name: &str) -> Value {
    let path = format!("{}/src/phase_correction/testdata/{name}", env!("CARGO_MANIFEST_DIR"));
    serde_json::from_str(&std::fs::read_to_string(&path).expect("testdata")).expect("json")
}

fn f(v: &Value) -> f64 {
    v.as_f64().unwrap_or_else(|| panic!("not a number: {v}"))
}

fn c(v: &Value) -> C {
    C::new(f(&v[0]), f(&v[1]))
}

/// |a − b| within `rel` of |b|, or of `floor` for values near 0.
fn close(a: f64, b: f64, rel: f64, floor: f64, what: &str) {
    assert!(
        (a - b).abs() <= rel * b.abs().max(floor),
        "{what}: {a} against upstream's {b}"
    );
}

fn close_c(a: C, b: C, rel: f64, floor: f64, what: &str) {
    assert!(
        (a - b).norm() <= rel * b.norm().max(floor),
        "{what}: {a} against upstream's {b}"
    );
}

/// The reference's Noise: splitmix64, unit variance.
struct Noise(SplitMix);

impl Noise {
    fn new(seed: u64) -> Noise {
        Noise(SplitMix(seed))
    }
    fn next(&mut self) -> f64 {
        self.0.noise()
    }
}

/// `capture_samples` of the reference script.
fn capture_samples(case: &Value) -> Vec<[f64; 4]> {
    let mut noise = Noise::new(case["seed"].as_u64().unwrap());
    let fs = f(&case["fs"]);
    let n = (f(&case["seconds"]) * fs) as usize;
    let (ux, uy) = (f(&case["u"][0]), f(&case["u"][1]));
    let norm = ux.hypot(uy);
    let (ex, ey) = (ux / norm, uy / norm);
    let t0 = f(&case["cruise"][0]);
    let rate = angle_rate(case);
    let skip = match case["gap"].as_array() {
        Some(g) => (g[0].as_u64().unwrap() as usize)..(g[0].as_u64().unwrap() + g[1].as_u64().unwrap()) as usize,
        None => 0..0,
    };
    let t_start = f(&case["t_start"]);
    let mut out = Vec::new();
    for i in 0..n {
        let t = t_start + i as f64 / fs;
        let theta = f(&case["angle0"]) + rate * (t - t0);
        let mut along = 0.0;
        for (order, ap) in case["along"].as_object().unwrap() {
            along += f(&ap[0]) * (order.parse::<f64>().unwrap() * theta + f(&ap[1])).cos();
        }
        along += f(&case["frame_amp"]) * (2.0 * PI * f(&case["frame_hz"]) * (t - t_start)).sin();
        along += f(&case["drift"][0]) + f(&case["drift"][1]) * (t - t_start);
        let amp = f(&case["noise"]);
        let across = 0.3 * along + amp * noise.next();
        along += amp * noise.next();
        let z = 9810.0 + 0.1 * along + amp * noise.next();
        if skip.contains(&i) {
            continue;
        }
        out.push([t, along * ex - across * ey, along * ey + across * ex, z]);
    }
    out
}

fn angle_rate(case: &Value) -> f64 {
    let sign = (case["dir_sign"].as_i64().unwrap() * case["dir"].as_i64().unwrap()) as f64;
    sign * 2.0 * PI * f(&case["speed"]) / f(&case["period"])
}

#[test]
fn lockin_matches_upstream() {
    let reference = load("lockin.json");
    let edges = lockin::spec_edges();
    for (a, b) in edges.iter().zip(reference["edges"].as_array().unwrap()) {
        close(*a, f(b), 1e-12, 0.0, "spectrum edge");
    }
    let mut points = Vec::new();
    for expected in reference["cases"].as_array().unwrap() {
        let case = &expected["case"];
        let name = case["name"].as_str().unwrap();
        let u = [f(&case["u"][0]), f(&case["u"][1]), f(&case["u"][2])];
        let (v, period) = (f(&case["speed"]), f(&case["period"]));
        let window = (f(&case["cruise"][0]), f(&case["cruise"][1]));
        let cruise = Cruise::new(
            capture_samples(case),
            u,
            window,
            f(&case["angle0"]),
            angle_rate(case),
            "lis2dw",
        )
        .expect("a cruise");
        close(cruise.fs, f(&expected["fs"]), 1e-12, 0.0, name);
        assert_eq!(cruise.first as u64, expected["first"].as_u64().unwrap(), "{name}");
        assert_eq!(cruise.count as u64, expected["count"].as_u64().unwrap(), "{name}");
        let (z, noise) = cruise.lockin(&[1, 2, 4], v / period);
        for (h, zh) in &z {
            close_c(
                *zh,
                c(&expected["lockin"][h.to_string()]),
                1e-9,
                0.0,
                &format!("{name} H{h}"),
            );
            let disp = displacement_um(*zh, *h as f64, v, period);
            close(disp, f(&expected["displacement_um"][h.to_string()]), 1e-9, 0.0, name);
        }
        close(noise, f(&expected["noise"]), 1e-9, 0.0, &format!("{name} noise"));
        let axes = cruise.axes(u, &[1, 2, 4], v, period);
        for (key, got) in [
            ("along", axes.along),
            ("across", axes.across),
            ("z", axes.z),
            ("along_noise", axes.along_noise),
            ("across_noise", axes.across_noise),
            ("z_noise", axes.z_noise),
        ] {
            close(got, f(&expected["axes"][key]), 1e-9, 0.0, &format!("{name} axes {key}"));
        }
        points.push(axes);
        let hs: Vec<u32> = [1, 2, 4]
            .into_iter()
            .filter(|h| *h as f64 * v / period <= cruise.fmax())
            .collect();
        let z3 = cruise.lockin3(&hs);
        assert_eq!(z3.len(), expected["z3"].as_object().unwrap().len(), "{name}");
        for (h, axes3) in z3 {
            for (i, value) in axes3.iter().enumerate() {
                let reference = c(&expected["z3"][h.to_string()][i]);
                close_c(*value, reference, 1e-9, 1e-3, &format!("{name} z3 H{h} axis {i}"));
            }
        }
        let spectrum = cruise.spectrum();
        let s = &expected["spectrum"];
        assert_eq!(spectrum.f.len() as u64, s["lines"].as_u64().unwrap(), "{name}");
        close(spectrum.f[0], f(&s["first_hz"]), 1e-12, 0.0, name);
        close(*spectrum.f.last().unwrap(), f(&s["last_hz"]), 1e-12, 0.0, name);
        let max = spectrum.disp.iter().copied().fold(0.0, f64::max);
        close(max, f(&s["disp_max"]), 1e-9, 0.0, &format!("{name} spectrum max"));
        close(
            spectrum.disp.iter().sum(),
            f(&s["disp_sum"]),
            1e-9,
            0.0,
            &format!("{name} spectrum sum"),
        );
        let band = lockin::band_disp_um(&spectrum, lockin::BAND_HZ.0, lockin::BAND_HZ.1);
        close(band, f(&s["band_um"]), 1e-9, 0.0, &format!("{name} band"));
        let binned = lockin::binned(&spectrum, &edges);
        let largest = binned.iter().flatten().copied().fold(0.0, f64::max);
        for (i, (got, want)) in binned.iter().zip(s["binned"].as_array().unwrap()).enumerate() {
            match (got, want.as_f64()) {
                (Some(g), Some(w)) => close(*g, w, 1e-9, largest * 1e-3, &format!("{name} bin {i}")),
                (None, None) => {}
                _ => panic!("{name} bin {i}: {got:?} against upstream's {want}"),
            }
        }
        let (gap, med) = cruise.gap();
        close(gap, f(&expected["gap"][0]), 1e-12, 0.0, name);
        close(med, f(&expected["gap"][1]), 1e-12, 0.0, name);
    }
    let verdict = lockin::axes_verdict(&points);
    assert_eq!(verdict, reference["axes_verdict"]);
}

// ----------------------------------------------------------------- plant

/// `Plant` of the reference script, for one motor spec.
struct Plant<'a> {
    spec: &'a Value,
    setup: &'a Value,
    offset: f64,
    run: u64,
}

impl Plant<'_> {
    fn error(&self, h: u32, v: f64, sgn: i32) -> C {
        let ph = f(&self.spec["phase"]);
        let s = sgn as f64;
        match h {
            1 => rect(0.007 * (1.0 + 0.3 * (v / 40.0).sin()), -2.6 + 0.1 * s + 0.002 * v + ph),
            2 => rect(0.027, 2.95 - 0.001 * v + 0.05 * s + ph),
            _ => rect(0.0055 + 0.00038 * v, 1.5 + 0.02 * v + ph),
        }
    }

    fn response(&self, h: u32, v: f64) -> C {
        let period = f(&self.spec["period"]);
        let fh = h as f64 * v / period;
        let w = 2.0 * PI * fh;
        let r = fh / f(&self.setup["frame_hz"]);
        let frame = cdiv(
            C::new(1.0, 0.0),
            C::new(1.0 - r * r, 2.0 * f(&self.setup["frame_zeta"]) * r),
        );
        let un = f(&self.spec["u"][0]).hypot(f(&self.spec["u"][1]));
        frame.scale(w * w * period / (2.0 * PI) * un)
    }

    fn measure(&mut self, cs: &BTreeMap<u32, C>, active: &[u32], v: f64, sgn: i32, length: f64, accel: f64) -> Lock {
        self.run += 1;
        let period = f(&self.spec["period"]);
        let seconds = (length - v * v / accel) / v;
        let mut noise = Noise::new(self.spec["seed"].as_u64().unwrap() * 1000003 + self.run);
        let c2 = cs.get(&2).copied().unwrap_or_default();
        let r2 = (self.error(2, v, sgn) + c2).unscale(0.03);
        let nz = (6.0 + 400.0 / (v / period)) / seconds.sqrt();
        let mut z = BTreeMap::new();
        for &h in active {
            let g = self.response(h, v);
            let mut zh = g * (self.error(h, v, sgn) + cs.get(&h).copied().unwrap_or_default());
            if h != 2 && (45.0..=70.0).contains(&v) {
                zh += g.scale(0.02) * r2 * r2 * rect(1.0, 0.7 * h as f64);
            }
            zh *= rect(1.0, -(h as f64) * self.offset);
            let (n1, n2) = (noise.next(), noise.next());
            zh += C::new(n1, n2).scale(nz).unscale(2f64.sqrt());
            z.insert(h, zh);
        }
        Lock { z, noise: nz }
    }
}

fn plant_motors(reference: &Value) -> Vec<MotorPlan> {
    let setup = &reference["setup"];
    reference["motors_spec"]
        .as_array()
        .unwrap()
        .iter()
        .map(|spec| {
            let u = [f(&spec["u"][0]), f(&spec["u"][1]), f(&spec["u"][2])];
            let un = (u[0] * u[0] + u[1] * u[1] + u[2] * u[2]).sqrt();
            let margin = f(&setup["margin"]);
            let geometry = Geometry {
                name: spec["name"].as_str().unwrap().into(),
                period: f(&spec["period"]),
                u,
                un,
                accel: f(&setup["accel"]).min(f(&setup["max_accel"]) / un),
                vlim: f(&setup["max_velocity"]),
                fs: f(&setup["fs"]),
                max_speed: f(&setup["max_speed"]),
                max_velocity: f(&setup["max_velocity"]),
                center: [f(&setup["center"][0]), f(&setup["center"][1])],
                lo: [
                    f(&setup["axis_minimum"][0]) + margin,
                    f(&setup["axis_minimum"][1]) + margin,
                ],
                hi: [
                    f(&setup["axis_maximum"][0]) - margin,
                    f(&setup["axis_maximum"][1]) - margin,
                ],
            };
            let (plan, skipped) = plan::speeds_for(&geometry, None, &plan::CAL_FE).unwrap();
            MotorPlan {
                geometry,
                plan,
                skipped,
                fingerprint: spec["fingerprint"].clone(),
            }
        })
        .collect()
}

fn plant_matches(file: &str) {
    let reference = load(file);
    let motors = plant_motors(&reference);
    let harmonics = [1u32, 2, 4];
    let mut plants: Vec<Plant> = reference["motors_spec"]
        .as_array()
        .unwrap()
        .iter()
        .map(|spec| Plant {
            spec,
            setup: &reference["setup"],
            offset: f(&reference["offset"]),
            run: 0,
        })
        .collect();
    let mut records: Vec<Record> = Vec::new();
    let mut runs = Vec::new();
    let mut global_run = 0;
    let replay = loop {
        let replay = calibrate::replay(&motors, &harmonics, &records).unwrap();
        match replay.step {
            Step::Run {
                motor,
                speed,
                dir,
                request,
            } => {
                let m = &motors[motor];
                let (v, delta) = m.plan[speed];
                let length = request.length.unwrap_or(delta);
                runs.push((
                    m.geometry.name.clone(),
                    v,
                    dir,
                    length,
                    request.kind,
                    request.cs.clone(),
                    request.active.clone(),
                ));
                // one noise sequence over the whole calibration, as the reference's single plant
                global_run += 1;
                for p in plants.iter_mut() {
                    p.run = global_run - 1;
                }
                let lock = plants[motor].measure(&request.cs, &request.active, v, dir, length, m.geometry.accel);
                records.push(Record {
                    motor,
                    speed,
                    dir,
                    lock,
                });
            }
            Step::Done(_) => break replay,
        }
    };
    // the plan
    for (m, expected) in motors.iter().zip(reference["motors_spec"].as_array().unwrap()) {
        let e = &reference["motors"][expected["name"].as_str().unwrap()];
        let plan: Vec<(f64, f64)> = e["plan"]
            .as_array()
            .unwrap()
            .iter()
            .map(|p| (f(&p[0]), f(&p[1])))
            .collect();
        assert_eq!(m.plan.len(), plan.len());
        for (a, b) in m.plan.iter().zip(&plan) {
            assert_eq!(a.0, b.0);
            close(a.1, b.1, 1e-12, 0.0, "stroke length");
        }
        let skipped: Vec<String> = m
            .skipped
            .iter()
            .map(|(v, why)| format!("{}: skipping {v:.0} mm/s - {why}", m.geometry.name))
            .collect();
        let expected_skipped: Vec<String> = e["skipped"]
            .as_array()
            .unwrap()
            .iter()
            .map(|s| s.as_str().unwrap().to_string())
            .collect();
        assert_eq!(skipped, expected_skipped);
        close(m.geometry.accel, f(&e["accel"]), 1e-12, 0.0, "accel");
    }
    // the same runs in the same order
    let expected_runs = reference["runs"].as_array().unwrap();
    assert_eq!(runs.len(), expected_runs.len(), "{file}: number of runs");
    for (i, (got, want)) in runs.iter().zip(expected_runs).enumerate() {
        let what = format!("{file} run {}", i + 1);
        assert_eq!(got.0, want["motor"].as_str().unwrap(), "{what}");
        assert_eq!(got.1, f(&want["speed"]), "{what}");
        assert_eq!(got.2 as i64, want["dir"].as_i64().unwrap(), "{what}");
        close(got.3, f(&want["length"]), 1e-12, 0.0, &what);
        assert_eq!(got.4, want["kind"].as_str().unwrap(), "{what}");
        let active: Vec<u32> = want["active"]
            .as_array()
            .unwrap()
            .iter()
            .map(|h| h.as_u64().unwrap() as u32)
            .collect();
        assert_eq!(got.6, active, "{what}");
        let cs = want["cs"].as_object().unwrap();
        assert_eq!(got.5.len(), cs.len(), "{what}");
        for (h, value) in cs {
            let ours = got.5[&h.parse::<u32>().unwrap()];
            assert!((ours - c(value)).norm() <= 1e-9, "{what} H{h}: {ours} against {value}");
        }
    }
    // console lines
    let lines: Vec<&String> = replay
        .messages
        .iter()
        .filter(|m| m.contains("] ") && m.ends_with(" um"))
        .collect();
    let expected: Vec<&str> = reference["point_lines"]
        .as_array()
        .unwrap()
        .iter()
        .map(|s| s.as_str().unwrap())
        .collect();
    assert_eq!(lines, expected);
    let mut other: Vec<&String> = replay
        .messages
        .iter()
        .filter(|m| !(m.contains("] ") && m.ends_with(" um")))
        .collect();
    other.sort();
    let expected: Vec<&str> = reference["other_messages"]
        .as_array()
        .unwrap()
        .iter()
        .map(|s| s.as_str().unwrap())
        .collect();
    assert_eq!(other, expected);
    // points, tables and summaries
    let Step::Done(results) = replay.step else {
        unreachable!()
    };
    for (m, result) in motors.iter().zip(&results) {
        let name = &m.geometry.name;
        let e = &reference["motors"][name];
        let points = e["points"].as_array().unwrap();
        assert_eq!(result.rows.len(), points.len(), "{name}");
        for (row, p) in result.rows.iter().zip(points) {
            let what = format!("{file} {name} {} {} H{}", row.speed, row.dir, row.h);
            assert_eq!(
                (row.speed, row.dir as i64, row.h as u64),
                (f(&p["speed"]), p["dir"].as_i64().unwrap(), p["h"].as_u64().unwrap()),
                "{what}"
            );
            let r = &row.result;
            assert_eq!(r.ok, p["ok"].as_bool().unwrap(), "{what}");
            assert_eq!(r.why.as_deref(), p["why"].as_str(), "{what}");
            assert_eq!(r.retried, p["retried"].as_bool().unwrap(), "{what}");
            assert_eq!(r.refined, p["refined"].as_bool().unwrap(), "{what}");
            let weak = match r.weak_retry {
                Some(WeakRetry::Done) => json!(true),
                Some(WeakRetry::Failed) => json!("failed"),
                None => Value::Null,
            };
            assert_eq!(&weak, p.get("weak_retry").unwrap_or(&Value::Null), "{what}");
            for (key, ours) in [("d", r.d), ("G", r.g), ("resid", r.resid), ("base", r.base)] {
                close_c(ours, c(&p[key]), 1e-9, 1e-6, &format!("{what} {key}"));
            }
            assert!((r.c - c(&p["c"])).norm() <= 1e-9, "{what} c");
            close(r.noise, f(&p["noise"]), 1e-9, 0.0, &what);
            close(r.fit_rms, f(&p["fit_rms"]), 1e-9, 1e-6, &what);
            close(row.disp_um, f(&p["disp_um"]), 1e-9, 0.0, &what);
            close(row.resid_um, f(&p["resid_um"]), 1e-9, 1e-9, &what);
        }
        let tables = profiles::tables_json(&result.tables, &harmonics);
        for (d, per) in tables.as_object().unwrap() {
            for (h, pts) in per.as_object().unwrap() {
                let want = e["tables"][d][h].as_array().unwrap();
                let got = pts.as_array().unwrap();
                assert_eq!(got.len(), want.len(), "{file} {name} {d} H{h}");
                for (a, b) in got.iter().zip(want) {
                    for i in 0..3 {
                        assert!(
                            (f(&a[i]) - f(&b[i])).abs() <= 1e-6,
                            "{file} {name} {d} H{h}: {a} against {b}"
                        );
                    }
                }
            }
        }
        for (d, per) in e["notes"].as_object().unwrap() {
            for (h, note) in per.as_object().unwrap() {
                let dir = if d == "pos" { 1 } else { 0 };
                assert_eq!(result.notes[&(h.parse().unwrap(), dir)], note.as_str().unwrap());
            }
        }
        assert_eq!(
            json!(profiles::tables_id(&result.tables, &harmonics)),
            e["tables_id"],
            "{file} {name} tables_id"
        );
        assert_eq!(
            models::interval_checks(&result.check_points(), m.geometry.period),
            e["interval_checks"]
        );
        let cal: Vec<CalPoint> = result
            .rows
            .iter()
            .map(|r| CalPoint {
                speed: r.speed,
                dir: r.dir,
                disp_um: r.disp_um,
                resid_um: r.resid_um,
                ok: r.result.ok,
                refined: r.result.refined,
            })
            .collect();
        assert_values_close(
            &metrics::cells_json(&metrics::calibration_curve(&cal)),
            &e["curve"],
            "curve",
        );
        assert_values_close(&metrics::calibration_summary(&cal), &e["summary"], "summary");
    }
}

/// Two JSON values equal, numbers within 1e-9 relative.
fn assert_values_close(a: &Value, b: &Value, what: &str) {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) => close(f(a), f(b), 1e-9, 1e-12, &format!("{what}: {x} {y}")),
        (Value::Array(x), Value::Array(y)) => {
            assert_eq!(x.len(), y.len(), "{what}");
            for (i, (p, q)) in x.iter().zip(y).enumerate() {
                assert_values_close(p, q, &format!("{what}[{i}]"));
            }
        }
        (Value::Object(x), Value::Object(y)) => {
            let mut kx: Vec<&String> = x.keys().collect();
            let mut ky: Vec<&String> = y.keys().collect();
            kx.sort();
            ky.sort();
            assert_eq!(kx, ky, "{what}");
            for (k, p) in x {
                assert_values_close(p, &y[k], &format!("{what}.{k}"));
            }
        }
        _ => assert_eq!(a, b, "{what}"),
    }
}

#[test]
fn the_plant_calibrates_as_upstream() {
    plant_matches("plant.json");
}

#[test]
fn a_half_microstep_angle_offset_still_converges() {
    plant_matches("plant_offset.json");
    // and to tables close to those without it: the probes absorb the constant phase into G
    let (a, b) = (load("plant.json"), load("plant_offset.json"));
    for name in ["stepper_x", "stepper_y"] {
        let (sa, sb) = (&a["motors"][name]["summary"], &b["motors"][name]["summary"]);
        assert!(f(&sb["change"]) < -0.9, "{name}: {}", sb["change"]);
        assert!((f(&sa["change"]) - f(&sb["change"])).abs() < 0.01);
        for d in ["pos", "neg"] {
            for h in ["1", "2", "4"] {
                let (ta, tb) = (&a["motors"][name]["tables"][d][h], &b["motors"][name]["tables"][d][h]);
                for (p, q) in ta.as_array().unwrap().iter().zip(tb.as_array().unwrap()) {
                    if f(&p[1]) > 0.003 && f(&q[1]) > 0.003 {
                        let dc = rect(f(&p[1]), f(&p[2])) - rect(f(&q[1]), f(&q[2]));
                        assert!(dc.norm() < 0.15 * f(&p[1]), "{name} {d} H{h}: {p} {q}");
                    }
                }
            }
        }
    }
}

#[test]
fn verification_statistics_match_upstream() {
    let reference = load("verify_stats.json");
    let rows: Vec<Value> = reference["rows"].as_array().unwrap().clone();
    let speeds: Vec<f64> = reference["speeds"].as_array().unwrap().iter().map(f).collect();
    let hs = [1u32, 2, 4];
    let dist = verify::disturbed(&rows, "stepper_x", &hs);
    let dist_json: Vec<Value> = dist.iter().map(|d| json!([d.0, d.1, d.2, d.3, d.4])).collect();
    assert_eq!(Value::Array(dist_json), reference["disturbed"]);
    let (keys, kept) = verify::drop_keys(&dist, 4);
    let mut drop: Vec<Value> = keys.iter().map(|(r, v, s)| json!([r, f64::from_bits(*v), s])).collect();
    drop.sort_by_key(|v| v.to_string());
    assert_eq!(Value::Array(drop), reference["drop"]);
    assert_eq!(json!(kept), reference["kept"]);
    let srows: Vec<Value> = rows
        .iter()
        .filter(|r| {
            !keys.contains(&(
                r["rep"].as_i64().unwrap(),
                f(&r["speed"]).to_bits(),
                r["dir"].as_i64().unwrap(),
            ))
        })
        .cloned()
        .collect();
    for metric in ["disp_harm", "disp_band"] {
        let ours = verify::compare(&srows, "stepper_x", &speeds, metric, "off", "on");
        assert_values_close(&ours, &reference["compare"][metric], metric);
    }
    assert_values_close(
        &json!(verify::unreadable(&srows, "stepper_x", &speeds, &hs, "off")),
        &reference["unreadable"],
        "unreadable",
    );
    assert_values_close(
        &json!(verify::worse_harmonics(&srows, "stepper_x", &speeds, &hs, "off", "on")),
        &reference["worse"],
        "worse",
    );
    assert_values_close(
        &verify::sweep_curves(&rows, "stepper_x", &speeds, &hs, &["off", "on"]),
        &reference["sweep"],
        "sweep",
    );
    let m = &reference["metrics"];
    let t: Vec<Option<f64>> = [1, 2, 5, 20, 21, 40].iter().map(|d| metrics::t95(*d)).collect();
    assert_values_close(&json!(t), &m["t95"], "t95");
    let lr = [0.2f64.ln(), 0.25f64.ln(), 0.18f64.ln()];
    for (i, input) in [&lr[..], &lr[..1], &[]].iter().enumerate() {
        let (change, ci) = metrics::log_ratio_ci(input);
        assert_values_close(&json!([change, [ci[0], ci[1]]]), &m["log_ratio_ci"][i], "log_ratio_ci");
    }
    let avg = metrics::log_avg(&[10.0, 20.0, 40.0, 80.0], &[Some(1.0), None, Some(3.0), Some(2.0)]);
    assert_values_close(&json!(avg), &m["log_avg"], "log_avg");
}

#[test]
fn shift_vectors_hold_upstreams_tables() {
    // The vectors' profile is valid as Valve Oil's profile reads it, so the C and UI tests can load it.
    let vectors = load("shift_vectors.json");
    for (name, entry) in vectors["profile"]["steppers"].as_object().unwrap() {
        let tables = profiles::parse_tables(&entry["tables"], &[1, 2, 4], name).unwrap();
        assert!(profiles::has_tables(&tables));
    }
    assert!(vectors["vectors"]
        .as_array()
        .unwrap()
        .iter()
        .any(|v| f(&v["shift_mm"]).abs() > 1e-4));
}
