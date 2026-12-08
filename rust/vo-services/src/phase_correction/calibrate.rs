// This file is part of Valve Oil and a port of parts of klipper-phase-correction
// (https://github.com/tetsu97/klipper-phase-correction, f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7),
// Copyright (C) tetsu97, which follows parts of Prusa Research's Buddy firmware.
// It may be distributed under the terms of the GNU GPLv3 license.

//! `calibrate.py`: influence-coefficient identification per motor, speed and direction, all harmonics at once.
//!
//! A point runs a base run and three probes at m·e^(±j2πk/3) (opposite sequences for neighbouring harmonics), fits
//! a = d_b + G·p by least squares, gates the fit on its SNR, measures the fitted correction and refines it while
//! that helps. Rejected harmonics that matter are measured once more around the accepted ones, and a weak H1 once
//! more with a larger probe on a longer cruise.
//!
//! Upstream runs this as Python generators inside Klipper, one per direction, alternated so every stroke starts where
//! the last one ended. Here each invocation replays the session from the lock-in results recorded so far: a direction's
//! logic runs until it asks for a run that has no result yet, and that run is the next action.

use std::collections::BTreeMap;

use serde_json::Value;

use super::lockin::{displacement_um, fit_line};
use super::models::{self, CheckPoint, Tables};
use super::num::{cdiv, fmt_g, median, C};
use super::plan::Geometry;

/// rad probe amplitude
pub const PROBE_MAG: f64 = 0.010;
pub const SNR_PROBE: f64 = 4.0;
pub const FIT_RMS_MAX: f64 = 0.5;
pub const SNR_DIST: f64 = 3.0;
pub const RETRY_WHY: [&str; 2] = ["inconsistent probes", "no improvement"];
pub const RETRY_MIN_UM: f64 = 0.5;
pub const REFINE_MIN_UM: f64 = 0.05;
pub const REFINE_MIN_FRAC: f64 = 0.03;
pub const REFINE_MAX: usize = 3;
pub const WEAK_HARMONICS: [u32; 1] = [1];
pub const WEAK_PROBE_MAG: f64 = 0.025;
pub const WEAK_CRUISE_S: f64 = 3.0;

/// `CAP`: the largest correction a point may keep, per harmonic (rad).
pub fn cap(h: u32) -> f64 {
    match h {
        1 | 2 => 0.06,
        3 => 0.03,
        4 => 0.045,
        5 | 6 => 0.02,
        8 => 0.015,
        _ => 0.02,
    }
}

/// `probe_sign`: +1 / −1 probe rotation, alternating over the sorted harmonics.
pub fn probe_sign(harmonics: &[u32], h: u32) -> i32 {
    let mut sorted = harmonics.to_vec();
    sorted.sort_unstable();
    if sorted.iter().position(|&x| x == h).unwrap_or(0) % 2 == 0 {
        1
    } else {
        -1
    }
}

/// A run a point asks for: the constant correction per harmonic, the harmonics to read, and the stroke length
/// (the speed's when none).
#[derive(Debug, Clone, PartialEq)]
pub struct Request {
    pub cs: BTreeMap<u32, C>,
    pub active: Vec<u32>,
    pub kind: &'static str,
    pub length: Option<f64>,
}

/// A run's lock-in: each read harmonic and the noise.
#[derive(Debug, Clone, PartialEq)]
pub struct Lock {
    pub z: BTreeMap<u32, C>,
    pub noise: f64,
}

/// The run a direction's logic waits for.
#[derive(Debug)]
pub struct Pending(pub Request);

/// The recorded results of one direction of one point, handed out in order.
struct Feed<'a> {
    results: &'a [Lock],
    used: usize,
    messages: Vec<String>,
}

impl Feed<'_> {
    fn run(&mut self, request: Request) -> Result<Lock, Pending> {
        match self.results.get(self.used) {
            Some(lock) => {
                self.used += 1;
                Ok(lock.clone())
            }
            None => Err(Pending(request)),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum WeakRetry {
    Done,
    Failed,
}

/// One harmonic's result at a point.
#[derive(Debug, Clone, PartialEq)]
pub struct HarmonicResult {
    pub d: C,
    pub g: C,
    pub fit_rms: f64,
    pub noise: f64,
    pub c: C,
    pub ok: bool,
    pub why: Option<String>,
    pub refined: bool,
    pub base: C,
    pub resid: C,
    pub retried: bool,
    pub weak_retry: Option<WeakRetry>,
}

type Results = BTreeMap<u32, HarmonicResult>;

struct Point<'a> {
    m: &'a Geometry,
    hs: &'a [u32],
    v: f64,
    sgn: i32,
}

impl Point<'_> {
    fn disp(&self, z: C, h: u32) -> f64 {
        displacement_um(z, h as f64, self.v, self.m.period)
    }

    fn label(&self) -> String {
        format!(
            "{} {:.0} mm/s {}",
            self.m.name,
            self.v,
            if self.sgn > 0 { "+" } else { "-" }
        )
    }

    /// `point_steps`
    fn steps(
        &self,
        feed: &mut Feed,
        base: &BTreeMap<u32, C>,
        d0: Option<&BTreeMap<u32, C>>,
        targets: Option<&[u32]>,
        probe: f64,
        length: Option<f64>,
    ) -> Result<Results, Pending> {
        let active: Vec<u32> = self
            .hs
            .iter()
            .copied()
            .filter(|&h| self.m.measurable(h, self.v))
            .collect();
        let fit: Vec<u32> = active
            .iter()
            .copied()
            .filter(|h| targets.is_none_or(|t| t.contains(h)))
            .collect();
        let held: BTreeMap<u32, C> = active
            .iter()
            .filter(|h| !fit.contains(h))
            .filter_map(|h| base.get(h).map(|c| (*h, *c)))
            .collect();
        let probes: BTreeMap<u32, [C; 4]> = fit
            .iter()
            .map(|&h| {
                let s = probe_sign(self.hs, h) as f64;
                let p = |k: f64| {
                    let angle = (2.0 * s) * std::f64::consts::PI * k / 3.0;
                    C::new(probe * angle.cos(), probe * angle.sin())
                };
                (h, [C::new(0.0, 0.0), p(0.0), p(1.0), p(2.0)])
            })
            .collect();
        let mut zs: BTreeMap<u32, Vec<C>> = fit.iter().map(|&h| (h, Vec::new())).collect();
        let mut noise = Vec::new();
        // k indexes every fitted harmonic's probe sequence at once
        #[allow(clippy::needless_range_loop)]
        for k in 0..4 {
            let mut cs = held.clone();
            for &h in &fit {
                cs.insert(h, base.get(&h).copied().unwrap_or_default() + probes[&h][k]);
            }
            let lock = feed.run(Request {
                cs,
                active: fit.clone(),
                kind: "probe",
                length,
            })?;
            noise.push(lock.noise);
            for &h in &fit {
                zs.get_mut(&h)
                    .expect("fit")
                    .push(lock.z.get(&h).copied().unwrap_or_default());
            }
        }
        let nz = median(&noise);
        let mut res = Results::new();
        let mut c1 = held.clone();
        for &h in &fit {
            let (db, g, rr) = fit_line(&probes[&h], &zs[&h]);
            let b = base.get(&h).copied().unwrap_or_default();
            let d = d0.and_then(|d0| d0.get(&h).copied()).unwrap_or(db);
            let c = if g.norm() > 0.0 { b - cdiv(db, g) } else { C::default() };
            let why = if g.norm() * probe <= SNR_PROBE * nz {
                Some("weak probe response")
            } else if d.norm() <= SNR_DIST * nz {
                Some("below noise")
            } else if rr > FIT_RMS_MAX * g.norm() * probe {
                Some("inconsistent probes")
            } else if c.norm() > cap(h) {
                Some("correction too large")
            } else {
                None
            };
            res.insert(
                h,
                HarmonicResult {
                    d,
                    g,
                    fit_rms: rr,
                    noise: nz,
                    c,
                    ok: why.is_none(),
                    why: why.map(str::to_string),
                    refined: false,
                    base: b,
                    resid: C::default(),
                    retried: false,
                    weak_retry: None,
                },
            );
            c1.insert(h, if why.is_none() { c } else { C::default() });
        }
        self.check_refine(feed, &fit, res, c1, length)
    }

    /// `check_refine`
    fn check_refine(
        &self,
        feed: &mut Feed,
        fit: &[u32],
        mut res: Results,
        c1: BTreeMap<u32, C>,
        length: Option<f64>,
    ) -> Result<Results, Pending> {
        let z1 = feed
            .run(Request {
                cs: c1.clone(),
                active: fit.to_vec(),
                kind: "check",
                length,
            })?
            .z;
        let rss = |z: &BTreeMap<u32, C>, res: &Results| -> f64 {
            fit.iter()
                .filter(|h| res[h].ok)
                .map(|&h| self.disp(z.get(&h).copied().unwrap_or_default(), h).powi(2))
                .sum()
        };
        let (mut best_c, mut best_z) = (c1.clone(), z1);
        for _ in 0..REFINE_MAX {
            let mut next = best_c.clone();
            let mut refine = Vec::new();
            for &h in fit {
                let r = &res[&h];
                if !r.ok {
                    continue;
                }
                let lim = REFINE_MIN_UM.max(REFINE_MIN_FRAC * self.disp(r.d, h));
                let zh = best_z.get(&h).copied().unwrap_or_default();
                if self.disp(zh, h) > lim {
                    let cand = best_c.get(&h).copied().unwrap_or_default() - cdiv(zh, r.g);
                    if cand.norm() <= cap(h) {
                        next.insert(h, cand);
                        refine.push(h);
                    }
                }
            }
            if refine.is_empty() {
                break;
            }
            let z = feed
                .run(Request {
                    cs: next.clone(),
                    active: fit.to_vec(),
                    kind: "refine",
                    length,
                })?
                .z;
            if rss(&z, &res) >= rss(&best_z, &res) {
                break;
            }
            best_c = next;
            best_z = z;
        }
        for &h in fit {
            let r = res.get_mut(&h).expect("fit");
            r.resid = best_z.get(&h).copied().unwrap_or_default();
            if r.ok && best_c.get(&h) != c1.get(&h) {
                r.c = best_c[&h];
                r.refined = true;
            }
        }
        for &h in fit {
            let r = res.get_mut(&h).expect("fit");
            if r.ok && r.resid.norm() >= r.d.norm() {
                r.ok = false;
                r.why = Some("no improvement".into());
            }
        }
        Ok(res)
    }

    /// `point_retry`
    fn retry(&self, feed: &mut Feed) -> Result<Results, Pending> {
        let res = self.steps(feed, &BTreeMap::new(), None, None, PROBE_MAG, None)?;
        let mut res = self.weak_retry(feed, res)?;
        let retry: Vec<u32> = res
            .iter()
            .filter(|(&h, r)| {
                !r.ok && r.why.as_deref().is_some_and(|w| RETRY_WHY.contains(&w)) && self.disp(r.d, h) >= RETRY_MIN_UM
            })
            .map(|(&h, _)| h)
            .collect();
        if retry.is_empty() {
            return Ok(res);
        }
        let base: BTreeMap<u32, C> = res.iter().filter(|(_, r)| r.ok).map(|(&h, r)| (h, r.c)).collect();
        feed.messages.push(format!(
            "{}: re-measuring {}{}",
            self.label(),
            names(&retry),
            if base.is_empty() {
                String::new()
            } else {
                format!(" around {}", names(&base.keys().copied().collect::<Vec<_>>()))
            }
        ));
        let d0: BTreeMap<u32, C> = res.iter().map(|(&h, r)| (h, r.d)).collect();
        let res2 = self.steps(feed, &base, Some(&d0), Some(&retry), PROBE_MAG, None)?;
        for h in retry {
            match res2.get(&h) {
                Some(r2) if r2.ok => {
                    let mut r2 = r2.clone();
                    r2.retried = true;
                    res.insert(h, r2);
                }
                _ => {
                    let r = res.get_mut(&h).expect("retried");
                    r.why = Some(format!("{} twice", r.why.as_deref().unwrap_or("")));
                }
            }
        }
        Ok(res)
    }

    /// `weak_retry`
    fn weak_retry(&self, feed: &mut Feed, mut res: Results) -> Result<Results, Pending> {
        let weak: Vec<u32> = res
            .iter()
            .filter(|(&h, r)| {
                WEAK_HARMONICS.contains(&h)
                    && !r.ok
                    && r.why.as_deref().unwrap_or("").starts_with("weak probe response")
                    && self.disp(r.d, h) >= RETRY_MIN_UM
            })
            .map(|(&h, _)| h)
            .collect();
        if weak.is_empty() {
            return Ok(res);
        }
        let length = self.m.plan(self.v, WEAK_CRUISE_S).ok();
        let base: BTreeMap<u32, C> = res.iter().filter(|(_, r)| r.ok).map(|(&h, r)| (h, r.c)).collect();
        feed.messages.push(format!(
            "{}: {} weak, re-measuring with a {:.0} mrad probe on a longer cruise",
            self.label(),
            names(&weak),
            WEAK_PROBE_MAG * 1e3
        ));
        let res2 = self.steps(feed, &base, None, Some(&weak), WEAK_PROBE_MAG, length)?;
        for h in weak {
            match res2.get(&h) {
                Some(r2) if r2.ok => {
                    let mut r2 = r2.clone();
                    r2.weak_retry = Some(WeakRetry::Done);
                    res.insert(h, r2);
                }
                _ => res.get_mut(&h).expect("weak").weak_retry = Some(WeakRetry::Failed),
            }
        }
        Ok(res)
    }
}

fn names(hs: &[u32]) -> String {
    hs.iter().map(|h| format!("H{h}")).collect::<Vec<_>>().join(", ")
}

/// A motor as the calibration plans it.
#[derive(Debug, Clone)]
pub struct MotorPlan {
    pub geometry: Geometry,
    pub plan: Vec<(f64, f64)>,
    pub skipped: Vec<(f64, String)>,
    pub fingerprint: Value,
}

/// A recorded run of the calibration.
#[derive(Debug, Clone, PartialEq)]
pub struct Record {
    pub motor: usize,
    pub speed: usize,
    pub dir: i32,
    pub lock: Lock,
}

/// One point of the report: a speed, direction and harmonic.
#[derive(Debug, Clone, PartialEq)]
pub struct Row {
    pub speed: f64,
    pub dir: i32,
    pub h: u32,
    pub result: HarmonicResult,
    pub disp_um: f64,
    pub resid_um: f64,
}

/// A calibrated motor.
#[derive(Debug, Clone)]
pub struct MotorResult {
    pub rows: Vec<Row>,
    pub tables: Tables,
    pub notes: BTreeMap<(u32, u8), String>,
}

impl MotorResult {
    pub fn check_points(&self) -> Vec<CheckPoint> {
        self.rows
            .iter()
            .filter(|r| r.result.ok)
            .map(|r| CheckPoint {
                h: r.h,
                dir: r.dir,
                speed: r.speed,
                c: r.result.c,
                g: r.result.g,
                noise: r.result.noise,
                disp_um: r.disp_um,
            })
            .collect()
    }
}

/// Where a calibration stands.
#[derive(Debug)]
pub enum Step {
    /// The next run: motor, speed index, direction, and what the point asks for.
    Run {
        motor: usize,
        speed: usize,
        dir: i32,
        request: Request,
    },
    Done(Vec<MotorResult>),
}

/// What a replay found: the next step, the finished points, and the console lines of the finished speeds.
#[derive(Debug)]
pub struct Replay {
    pub step: Step,
    pub done: usize,
    pub total: usize,
    pub messages: Vec<String>,
    /// per motor, the finished rows (for the progress file)
    pub rows: Vec<Vec<Row>>,
}

/// Replays a calibration from its recorded runs.
pub fn replay(motors: &[MotorPlan], harmonics: &[u32], records: &[Record]) -> Result<Replay, String> {
    let total: usize = motors.iter().map(|m| 2 * m.plan.len()).sum();
    let mut out = Replay {
        step: Step::Done(Vec::new()),
        done: 0,
        total,
        messages: Vec::new(),
        rows: vec![Vec::new(); motors.len()],
    };
    let mut results = Vec::new();
    for (mi, motor) in motors.iter().enumerate() {
        let m = &motor.geometry;
        let mut measured = models::Measured::new();
        let n_points = 2 * motor.plan.len();
        let mut i = 0;
        for (si, &(v, _)) in motor.plan.iter().enumerate() {
            let mut finished = Vec::new();
            let mut pending = Vec::new();
            let mut messages = Vec::new();
            for sgn in [1, -1] {
                let locks: Vec<Lock> = records
                    .iter()
                    .filter(|r| r.motor == mi && r.speed == si && r.dir == sgn)
                    .map(|r| r.lock.clone())
                    .collect();
                let point = Point {
                    m,
                    hs: harmonics,
                    v,
                    sgn,
                };
                let mut feed = Feed {
                    results: &locks,
                    used: 0,
                    messages: Vec::new(),
                };
                let result = point.retry(&mut feed);
                messages.extend(feed.messages);
                match result {
                    Ok(res) if feed.used == locks.len() => finished.push((sgn, res)),
                    Ok(_) => return Err("The session's recorded runs don't match its plan.".into()),
                    Err(Pending(request)) => pending.push((sgn, locks.len(), request)),
                }
            }
            if !pending.is_empty() {
                // `drive` alternates + and − while both want runs, + first
                let pick = if pending.len() == 2 && pending[0].1 > pending[1].1 {
                    1
                } else {
                    0
                };
                let (dir, _, request) = pending.swap_remove(pick);
                out.step = Step::Run {
                    motor: mi,
                    speed: si,
                    dir,
                    request,
                };
                return Ok(out);
            }
            out.messages.extend(messages);
            for (sgn, res) in finished {
                i += 1;
                let d: u8 = if sgn > 0 { 1 } else { 0 };
                let mut parts = Vec::new();
                for &h in harmonics {
                    let Some(r) = res.get(&h) else { continue };
                    let before = displacement_um(r.d, h as f64, v, m.period);
                    let after = displacement_um(r.resid, h as f64, v, m.period);
                    let tag = if r.ok {
                        [
                            ("(retry)", r.retried),
                            ("(long probe)", r.weak_retry == Some(WeakRetry::Done)),
                            ("(ref)", r.refined),
                        ]
                        .iter()
                        .filter(|t| t.1)
                        .map(|t| t.0)
                        .collect::<String>()
                    } else {
                        format!("(skip: {})", r.why.as_deref().unwrap_or(""))
                    };
                    parts.push(format!("H{h} {before:.2}->{after:.2}{tag}"));
                    let row = Row {
                        speed: v,
                        dir: sgn,
                        h,
                        result: r.clone(),
                        disp_um: before,
                        resid_um: after,
                    };
                    out.rows[mi].push(row);
                    if r.ok {
                        measured
                            .entry((h, d))
                            .or_default()
                            .push((v, r.c, models::point_weight(r.g, r.noise)));
                    }
                }
                out.done += 1;
                out.messages.push(format!(
                    "{} [{i}/{n_points}] {:.0} mm/s {}: {} um",
                    m.name,
                    v,
                    if sgn > 0 { "+" } else { "-" },
                    parts.join(", ")
                ));
            }
        }
        let speeds: Vec<f64> = motor.plan.iter().map(|p| p.0).collect();
        let vtop = speeds.iter().copied().fold(f64::NEG_INFINITY, f64::max);
        let (tables, notes) = models::build(
            harmonics,
            &measured,
            &speeds,
            vtop,
            models::low_hold(&motor.fingerprint),
        );
        results.push(MotorResult {
            rows: out.rows[mi].clone(),
            tables,
            notes,
        });
    }
    out.step = Step::Done(results);
    Ok(out)
}

/// The console line of a calibrated motor (as `phase_correction_convert.py` writes it).
pub fn summary_line(label: &str, summary: &Value, kept: bool) -> String {
    if kept {
        return format!("{label}: no usable point - previous calibration kept");
    }
    let f = |v: &Value, k: &str| v.get(k).and_then(Value::as_f64).unwrap_or(0.0);
    if summary.is_null() {
        return format!("{label}: no usable point");
    }
    let worst = &summary["worst"];
    format!(
        "{label}: {}/{} points corrected ({} refined), in-run estimate {:+.0}% ({}-{} mm/s, {:.2} -> {:.2} um, skipped \
         points unchanged), weakest {} mm/s {:+.0}%",
        f(summary, "ok") as i64,
        f(summary, "n") as i64,
        f(summary, "refined") as i64,
        100.0 * f(summary, "change"),
        fmt_g(f(summary, "lo")),
        fmt_g(f(summary, "hi")),
        f(summary, "off_um"),
        f(summary, "on_um"),
        fmt_g(f(worst, "speed")),
        100.0 * f(worst, "change")
    )
}
