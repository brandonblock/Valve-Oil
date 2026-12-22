// This file is part of Valve Oil and a port of parts of klipper-phase-correction
// (https://github.com/tetsu97/klipper-phase-correction, f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7),
// Copyright (C) tetsu97, which follows parts of Prusa Research's Buddy firmware.
// It may be distributed under the terms of the GNU GPLv3 license.

//! A session: `start` and `next`, the private `state.json`, the actions, and `progress.json`.

use std::collections::BTreeMap;
use std::fs::File;
use std::path::{Path, PathBuf};

use serde_json::{json, Map, Value};
use vo_common::paths;

use super::calibrate::{self, Lock, MotorPlan, Record, Request, Step};
use super::lockin::{displacement_um, phasor_um, Axes, Cruise};
use super::models::Tables;
use super::num::{fmt_g, pyround, C};
use super::plan::{SETTLE_POST, SETTLE_PRE, SETTLE_TRAVEL};
use super::profiles::{self, tables_json};
use super::report;
use super::setup::{Mode, Setup};
use super::verify::{self, PlannedRun};
use super::write_atomic;
use crate::shaketune::capture::Capture;

pub const CAPTURE_FORMAT: &str = "vo-phase-correction-capture";
pub const STATE_FORMAT: &str = "vo-phase-correction-state";
pub const PROGRESS_FORMAT: &str = "vo-phase-correction-progress";
const MAX_SETUP: u64 = 4 << 20;
const MAX_STATE: u64 = 64 << 20;

/// The session's private state: what was asked and measured so far.
#[derive(Debug, Default)]
pub struct State {
    /// the last run handed out
    pub run: u64,
    /// "done" or "fail" once the session has ended
    pub ended: Option<String>,
    /// calibration: every run's lock-in, in order
    pub records: Vec<Record>,
    /// calibration: every run as the report lists it
    pub log: Vec<Value>,
    /// verification: every run's row, and per (motor, speed, arm) the spectrum's bin sums and counts
    pub rows: Vec<Value>,
    pub spectra: BTreeMap<String, (Vec<f64>, Vec<u64>)>,
    pub seed: u64,
    pub axes: BTreeMap<String, Vec<Axes>>,
    pub warnings: Vec<String>,
    pub gap_warned: Vec<String>,
    /// how many of the calibration's console lines, and of the warnings, have been handed out
    pub emitted: usize,
    pub warned: usize,
    pub rates: Vec<f64>,
}

fn bits(x: f64) -> Value {
    json!(x.to_bits())
}

fn from_bits(v: &Value) -> Option<f64> {
    v.as_u64().map(f64::from_bits)
}

impl State {
    /// The state as its file holds it. The log and the rows move into it rather than being copied, as saving is the
    /// last thing a run does with them.
    fn take_json(&mut self, mode: Mode) -> Value {
        let records: Vec<Value> = self
            .records
            .iter()
            .map(|r| {
                let z: Map<String, Value> = r
                    .lock
                    .z
                    .iter()
                    .map(|(h, c)| (h.to_string(), json!([c.re.to_bits(), c.im.to_bits()])))
                    .collect();
                json!({"m": r.motor, "s": r.speed, "d": r.dir, "z": z, "n": bits(r.lock.noise)})
            })
            .collect();
        let spectra: Map<String, Value> = self
            .spectra
            .iter()
            .map(|(k, (s, c))| (k.clone(), json!({"sums": s, "counts": c})))
            .collect();
        let axes: Map<String, Value> = self
            .axes
            .iter()
            .map(|(k, v)| (k.clone(), Value::Array(v.iter().map(|a| a.to_json()).collect())))
            .collect();
        let mut state = json!({"format": STATE_FORMAT, "version": 1, "mode": mode.name(), "run": self.run,
            "ended": self.ended, "seed": self.seed, "records": null, "log": null, "rows": null, "spectra": null,
            "axes": null, "warnings": self.warnings, "gap_warned": self.gap_warned, "emitted": self.emitted,
            "warned": self.warned, "rates": self.rates});
        state["records"] = Value::Array(records);
        state["log"] = Value::Array(std::mem::take(&mut self.log));
        state["rows"] = Value::Array(std::mem::take(&mut self.rows));
        state["spectra"] = Value::Object(spectra);
        state["axes"] = Value::Object(axes);
        state
    }

    fn from_json(mut v: Value) -> Option<State> {
        let mut taken = |key: &str| match v.get_mut(key).map(Value::take) {
            Some(Value::Array(a)) => Some(a),
            _ => None,
        };
        let (log, rows) = (taken("log"), taken("rows"));
        if v.get("format")?.as_str()? != STATE_FORMAT || v.get("version")?.as_u64()? != 1 {
            return None;
        }
        let mut records = Vec::new();
        for r in v.get("records")?.as_array()? {
            let mut z = BTreeMap::new();
            for (h, c) in r.get("z")?.as_object()? {
                let c = c.as_array()?;
                z.insert(h.parse().ok()?, C::new(from_bits(c.first()?)?, from_bits(c.get(1)?)?));
            }
            records.push(Record {
                motor: r.get("m")?.as_u64()? as usize,
                speed: r.get("s")?.as_u64()? as usize,
                dir: r.get("d")?.as_i64()? as i32,
                lock: Lock {
                    z,
                    noise: from_bits(r.get("n")?)?,
                },
            });
        }
        let strings = |key: &str| -> Option<Vec<String>> {
            Some(
                v.get(key)?
                    .as_array()?
                    .iter()
                    .filter_map(|s| s.as_str().map(str::to_string))
                    .collect(),
            )
        };
        let mut spectra = BTreeMap::new();
        for (k, s) in v.get("spectra")?.as_object()? {
            let sums = s
                .get("sums")?
                .as_array()?
                .iter()
                .map(|x| x.as_f64().unwrap_or(0.0))
                .collect();
            let counts = s
                .get("counts")?
                .as_array()?
                .iter()
                .map(|x| x.as_u64().unwrap_or(0))
                .collect();
            spectra.insert(k.clone(), (sums, counts));
        }
        let mut axes = BTreeMap::new();
        for (k, points) in v.get("axes")?.as_object()? {
            axes.insert(
                k.clone(),
                points.as_array()?.iter().filter_map(Axes::from_json).collect(),
            );
        }
        Some(State {
            run: v.get("run")?.as_u64()?,
            ended: v.get("ended")?.as_str().map(str::to_string),
            records,
            log: log?,
            rows: rows?,
            spectra,
            seed: v.get("seed")?.as_u64()?,
            axes,
            warnings: strings("warnings")?,
            gap_warned: strings("gap_warned")?,
            emitted: v.get("emitted")?.as_u64()? as usize,
            warned: v.get("warned")?.as_u64()? as usize,
            rates: v.get("rates")?.as_array()?.iter().filter_map(Value::as_f64).collect(),
        })
    }
}

/// The run the session waits for: a calibration point's request, or a verification arm.
struct Expected {
    motor: usize,
    speed: usize,
    dir: i32,
    request: Option<Request>,
    arm: Option<&'static str>,
}

/// The session folder's files.
pub struct Session {
    pub dir: PathBuf,
    pub setup: Setup,
    pub state: State,
    pub motors: Vec<MotorPlan>,
}

fn read_json(path: &Path, limit: u64, what: &str) -> Result<Value, String> {
    let meta = std::fs::metadata(path).map_err(|e| format!("Can't read {what} {}: {e}", path.display()))?;
    if meta.len() > limit {
        return Err(format!("{what} {} is too large.", path.display()));
    }
    let bytes = std::fs::read(path).map_err(|e| format!("Can't read {what} {}: {e}", path.display()))?;
    serde_json::from_slice(&bytes).map_err(|_| format!("{what} {} isn't JSON.", path.display()))
}

/// An action's failure that ends the session.
pub struct Failure(pub String);

/// Something went wrong outside the measurement (exit 1).
pub struct Fatal(pub String);

pub enum Outcome {
    Action(Value),
    Fatal(String),
}

impl Session {
    fn load_setup(dir: &Path) -> Result<Setup, Failure> {
        let value = read_json(&dir.join("setup.json"), MAX_SETUP, "The setup").map_err(Failure)?;
        Setup::parse(&value).map_err(Failure)
    }

    fn plan_motors(setup: &Setup) -> Result<Vec<MotorPlan>, Failure> {
        let plans = setup.plans().map_err(Failure)?;
        Ok(setup
            .motors
            .iter()
            .zip(plans)
            .map(|(m, (plan, skipped))| MotorPlan {
                geometry: setup.geometry(m),
                plan,
                skipped,
                fingerprint: m.fingerprint.clone(),
            })
            .collect())
    }

    fn results_path(&self, name: &str) -> PathBuf {
        paths::host(&format!("{}/{name}", self.setup.results_dir.trim_end_matches('/')))
    }

    fn printer_path(&self, name: &str) -> String {
        format!("{}/{name}", self.setup.results_dir.trim_end_matches('/'))
    }

    fn save_state(&mut self) -> Result<(), Fatal> {
        let text = serde_json::to_string(&self.state.take_json(self.setup.mode)).map_err(|e| Fatal(e.to_string()))?;
        write_atomic(&self.dir.join("state.json"), &text).map_err(Fatal)
    }
}

/// `start <session-dir>`
pub fn start(dir: &Path) -> Outcome {
    let setup = match Session::load_setup(dir) {
        Ok(s) => s,
        Err(Failure(message)) => return fail_without_session(dir, &message),
    };
    let seed = setup.seed.unwrap_or_else(random_seed);
    let motors = match Session::plan_motors(&setup) {
        Ok(m) => m,
        Err(Failure(message)) => return fail_without_session(dir, &message),
    };
    let mut session = Session {
        dir: dir.to_path_buf(),
        setup,
        state: State {
            seed,
            ..State::default()
        },
        motors,
    };
    if session.setup.mode == Mode::Verify {
        for m in &session.setup.motors {
            match session.setup.profile_tables(&m.name) {
                Ok(t) if profiles::has_tables(&t) => {}
                Ok(_) => return session.fail(&format!("{} has no calibration to verify.", m.name)),
                Err(e) => return session.fail(&format!("The loaded profile can't be verified: {e}")),
            }
        }
    }
    if let Err(e) = std::fs::create_dir_all(paths::host(&session.setup.results_dir)) {
        return Outcome::Fatal(format!("Can't create {}: {e}", session.setup.results_dir));
    }
    session.advance()
}

/// `next <session-dir> <capture>`
pub fn next(dir: &Path, capture: &Path) -> Outcome {
    let state_value = match read_json(&dir.join("state.json"), MAX_STATE, "The session's state") {
        Ok(v) => v,
        Err(e) => return Outcome::Fatal(e),
    };
    let Some(state) = State::from_json(state_value) else {
        return Outcome::Fatal("The session's state isn't readable.".into());
    };
    if state.ended.is_some() {
        return Outcome::Action(json!({"action": "fail", "message": "The session has ended.", "messages": []}));
    }
    let setup = match Session::load_setup(dir) {
        Ok(s) => s,
        Err(Failure(message)) => return fail_without_session(dir, &message),
    };
    let motors = match Session::plan_motors(&setup) {
        Ok(m) => m,
        Err(Failure(message)) => return fail_without_session(dir, &message),
    };
    let mut session = Session {
        dir: dir.to_path_buf(),
        setup,
        state,
        motors,
    };
    let analysed = session.analyse(capture);
    let _ = std::fs::remove_file(capture);
    match analysed {
        Ok(()) => session.advance(),
        Err(Failure(message)) => session.fail(&message),
    }
}

fn random_seed() -> u64 {
    let mut seed = [0u8; 8];
    if File::open("/dev/urandom")
        .and_then(|mut f| std::io::Read::read_exact(&mut f, &mut seed))
        .is_ok()
    {
        return u64::from_le_bytes(seed);
    }
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos() as u64)
        .unwrap_or(0);
    now ^ (std::process::id() as u64) << 32
}

/// A failure before the session's state exists: an ended state, so `next` refuses too.
fn fail_without_session(dir: &Path, message: &str) -> Outcome {
    let mut state = State {
        ended: Some("fail".into()),
        ..State::default()
    };
    let text = serde_json::to_string(&state.take_json(Mode::Calibrate)).unwrap_or_default();
    if let Err(e) = write_atomic(&dir.join("state.json"), &text) {
        return Outcome::Fatal(e);
    }
    Outcome::Action(json!({"action": "fail", "message": message, "messages": []}))
}

/// The constant tables of a calibration run: `[[0.0, |c|, arg c]]` per harmonic with a correction, both directions.
fn constant_tables(cs: &BTreeMap<u32, C>, harmonics: &[u32]) -> Tables {
    let mut t = Tables::new();
    for &h in harmonics {
        let c = cs.get(&h).copied().unwrap_or_default();
        let pts = if c != C::default() {
            vec![[0.0, c.norm(), super::num::phase(c)]]
        } else {
            Vec::new()
        };
        t.insert((h, 0), pts.clone());
        t.insert((h, 1), pts);
    }
    t
}

fn pair(c: C) -> Value {
    json!([c.re, c.im])
}

impl Session {
    fn fail(&mut self, message: &str) -> Outcome {
        self.state.ended = Some("fail".into());
        if let Err(Fatal(e)) = self.save_state() {
            return Outcome::Fatal(e);
        }
        let messages = self.state.warnings.clone();
        Outcome::Action(json!({"action": "fail", "message": message, "messages": messages}))
    }

    /// The run the session waits for: (motor, speed index, direction, kind, arm, request).
    fn expected(&self) -> Result<Expected, Failure> {
        match self.setup.mode {
            Mode::Calibrate => {
                let replay =
                    calibrate::replay(&self.motors, &self.setup.harmonics, &self.state.records).map_err(Failure)?;
                match replay.step {
                    Step::Run {
                        motor,
                        speed,
                        dir,
                        request,
                    } => Ok(Expected {
                        motor,
                        speed,
                        dir,
                        request: Some(request),
                        arm: None,
                    }),
                    Step::Done(_) => Err(Failure("The session expects no capture.".into())),
                }
            }
            Mode::Verify => {
                let planned = self.verify_plan();
                let index = self.state.rows.len();
                let run = planned
                    .get(index)
                    .ok_or_else(|| Failure("The session expects no capture.".into()))?;
                Ok(Expected {
                    motor: run.motor,
                    speed: run.speed,
                    dir: run.dir,
                    request: None,
                    arm: Some(run.arm),
                })
            }
        }
    }

    fn verify_plan(&self) -> Vec<PlannedRun> {
        let counts: Vec<usize> = self.motors.iter().map(|m| m.plan.len()).collect();
        verify::plan(&counts, self.setup.repeats, self.state.seed)
    }

    /// Reads a capture, checks it is the run asked for, and records its lock-in.
    fn analyse(&mut self, path: &Path) -> Result<(), Failure> {
        let Expected {
            motor: mi,
            speed: si,
            dir,
            request,
            arm,
        } = self.expected()?;
        let motor = &self.motors[mi];
        let m = motor.geometry.clone();
        let v = motor.plan[si].0;
        let file = File::open(path).map_err(|e| Failure(format!("Can't read the capture {}: {e}", path.display())))?;
        let mut capture =
            Capture::open_as(Box::new(file), CAPTURE_FORMAT, "a phase correction capture").map_err(Failure)?;
        let p = capture.params.clone();
        let f = |k: &str| p.get(k).and_then(Value::as_f64);
        if p.get("run").and_then(Value::as_u64) != Some(self.state.run)
            || p.get("motor").and_then(Value::as_str) != Some(m.name.as_str())
            || f("speed").is_none_or(|s| (s - v).abs() > 1e-9 * v.max(1.0))
            || p.get("dir").and_then(Value::as_i64) != Some(dir as i64)
        {
            return Err(Failure(format!(
                "The capture isn't run {} ({} at {} mm/s, direction {dir}).",
                self.state.run,
                m.name,
                fmt_g(v)
            )));
        }
        let window = p
            .get("cruise")
            .and_then(Value::as_array)
            .and_then(|a| Some((a.first()?.as_f64()?, a.get(1)?.as_f64()?)))
            .filter(|w| w.0.is_finite() && w.1.is_finite() && w.1 > w.0)
            .ok_or_else(|| Failure("The capture's cruise isn't [start, end].".into()))?;
        let angle0 = f("angle0")
            .filter(|x| x.is_finite())
            .ok_or_else(|| Failure("The capture has no angle0.".into()))?;
        let rate = f("angle_rate")
            .filter(|x| x.is_finite())
            .ok_or_else(|| Failure("The capture has no angle_rate.".into()))?;
        let expected_rate = 2.0 * std::f64::consts::PI * v / m.period;
        if (rate.abs() - expected_rate).abs() > 1e-6 * expected_rate {
            return Err(Failure(format!(
                "The capture's angle_rate {rate} doesn't match {} mm/s on a {} mm period.",
                fmt_g(v),
                fmt_g(m.period)
            )));
        }
        let names = capture.names();
        let samples = match names.first() {
            Some(name) => capture.load(name).map_err(Failure)?,
            None => Default::default(),
        };
        let rows: Vec<[f64; 4]> = (0..samples.len())
            .map(|i| [samples.t[i], samples.x[i], samples.y[i], samples.z[i]])
            .collect();
        let cruise = Cruise::new(rows, m.u, window, angle0, rate, &self.setup.accel_chip).map_err(Failure)?;
        self.state.rates.push(cruise.fs);
        let (gap, med) = cruise.gap();
        if med > 0.0 && gap > (10.0 * med).max(0.005) && !self.state.gap_warned.contains(&m.name) {
            self.state.gap_warned.push(m.name.clone());
            self.state.warnings.push(format!(
                "{}: accelerometer [{}] dropped data during a stroke (first at {} mm/s: {:.1} ms gap, samples every \
                 {:.2} ms) - check its wiring / bus load",
                m.name,
                self.setup.accel_chip,
                fmt_g(v),
                1000.0 * gap,
                1000.0 * med
            ));
        }
        let fe = v / m.period;
        let tx = p.get("tx_bytes").cloned().unwrap_or(Value::Null);
        match (request, arm) {
            (Some(request), _) => {
                let (z, noise) = cruise.lockin(&request.active, fe);
                let bare = request.cs.values().all(|c| *c == C::default());
                if bare {
                    let point = cruise.axes(m.u, &self.setup.harmonics, v, m.period);
                    self.state.axes.entry(m.name.clone()).or_default().push(point);
                }
                let z: BTreeMap<u32, C> = z.into_iter().collect();
                let r = cruise.range();
                let measurable: Vec<u32> = self
                    .setup
                    .harmonics
                    .iter()
                    .copied()
                    .filter(|&h| h as f64 * fe <= cruise.fmax())
                    .collect();
                let z3: Map<String, Value> = cruise
                    .lockin3(&measurable)
                    .into_iter()
                    .map(|(h, axes)| (h.to_string(), Value::Array(axes.iter().map(|c| pair(*c)).collect())))
                    .collect();
                self.state
                    .log
                    .push(json!({"run": self.state.run, "motor": m.name, "speed": v, "dir": dir,
                    "kind": request.kind,
                    "cs": request.cs.iter().map(|(h, c)| (h.to_string(), pair(*c))).collect::<Map<_, _>>(),
                    "z": z.iter().map(|(h, c)| (h.to_string(), pair(*c))).collect::<Map<_, _>>(), "z3": z3,
                    "noise": noise, "samples": cruise.count, "fs": cruise.fs,
                    "t_cruise": [cruise.t[r.start], cruise.t[r.end - 1]], "tx_bytes": tx}));
                self.state.records.push(Record {
                    motor: mi,
                    speed: si,
                    dir,
                    lock: Lock { z, noise },
                });
            }
            (None, Some(arm)) => {
                let hs = self.setup.harmonics.clone();
                let (z, noise) = cruise.lockin(&hs, fe);
                if arm == verify::REFERENCE {
                    let point = cruise.axes(m.u, &hs, v, m.period);
                    self.state.axes.entry(m.name.clone()).or_default().push(point);
                }
                let measurable = |h: u32| h as f64 * fe <= cruise.fmax();
                let (mut dh, mut nh, mut zh, mut ph) = (Map::new(), Map::new(), Map::new(), Map::new());
                let mut oob = Vec::new();
                for &(h, zv) in &z {
                    let key = h.to_string();
                    if measurable(h) {
                        dh.insert(key.clone(), json!(displacement_um(zv, h as f64, v, m.period)));
                        nh.insert(
                            key.clone(),
                            json!(pyround(displacement_um(C::new(noise, 0.0), h as f64, v, m.period), 4)),
                        );
                        zh.insert(key.clone(), json!([pyround(zv.re, 6), pyround(zv.im, 6)]));
                        ph.insert(key, pair(phasor_um(zv, h as f64, v, m.period)));
                    } else {
                        dh.insert(key, json!(0.0));
                        oob.push(h);
                    }
                }
                let harm = dh.values().filter_map(Value::as_f64).map(|x| x * x).sum::<f64>().sqrt();
                let spectrum = cruise.spectrum();
                let band = super::lockin::band_disp_um(&spectrum, super::lockin::BAND_HZ.0, super::lockin::BAND_HZ.1);
                let run = &self.verify_plan()[self.state.rows.len()];
                self.state.rows.push(
                    json!({"motor": m.name, "rep": run.rep, "speed": v, "dir": dir, "arm": arm,
                    "disp_h": dh, "noise_h": nh, "z_h": zh, "phasor_um": ph, "disp_harm": harm, "disp_band": band,
                    "band_hz": [super::lockin::BAND_HZ.0,
                                pyround(super::lockin::BAND_HZ.1.min(cruise.fmax()), 1)],
                    "out_of_band": oob, "tx_bytes": tx,
                    "cs_actual": p.get("cs_actual").cloned().unwrap_or(Value::Null),
                    "stealth": p.get("stealth").cloned().unwrap_or(Value::Null)}),
                );
                let key = format!("{mi}/{si}/{arm}");
                let edges = super::lockin::spec_edges();
                let entry = self
                    .state
                    .spectra
                    .entry(key)
                    .or_insert_with(|| (vec![0.0; edges.len() - 1], vec![0; edges.len() - 1]));
                for (i, x) in super::lockin::binned(&spectrum, &edges).into_iter().enumerate() {
                    if let Some(x) = x {
                        entry.0[i] += x;
                        entry.1[i] += 1;
                    }
                }
            }
            _ => unreachable!("a run is either calibration or verification"),
        }
        Ok(())
    }

    /// The next action after what has been recorded.
    fn advance(&mut self) -> Outcome {
        let result = match self.setup.mode {
            Mode::Calibrate => self.advance_calibration(),
            Mode::Verify => self.advance_verification(),
        };
        match result {
            Ok(action) => match self.save_state() {
                Ok(()) => Outcome::Action(action),
                Err(Fatal(e)) => Outcome::Fatal(e),
            },
            Err(Failure(message)) => self.fail(&message),
        }
    }

    /// The warnings and console lines not handed out yet.
    fn new_messages(&mut self, lines: &[String]) -> Vec<String> {
        let mut fresh = self.state.warnings.get(self.state.warned..).unwrap_or(&[]).to_vec();
        self.state.warned = self.state.warnings.len();
        fresh.extend(lines.get(self.state.emitted..).unwrap_or(&[]).iter().cloned());
        self.state.emitted = lines.len();
        fresh
    }

    #[allow(clippy::too_many_arguments)]
    fn run_action(
        &mut self,
        mi: usize,
        si: usize,
        dir: i32,
        kind: &str,
        arm: Option<&str>,
        length: Option<f64>,
        tables: Value,
        done: usize,
        total: usize,
        messages: Vec<String>,
    ) -> Value {
        let motor = &self.motors[mi];
        let m = &motor.geometry;
        let (v, delta) = motor.plan[si];
        let length = length.unwrap_or(delta);
        let (start, end) = m.stroke(dir, length);
        let cruise = m.cruise_window(v, length);
        let mut messages = messages;
        if self.state.run == 0 {
            let mut intro = self.intro();
            intro.extend(messages);
            messages = intro;
        }
        self.state.run += 1;
        json!({"action": "run", "run": self.state.run, "motor": m.name, "speed": v, "dir": dir, "kind": kind,
            "arm": arm, "start": start, "end": end, "toolhead_speed": v * m.un, "accel": m.accel * m.un,
            "cruise": [cruise.0, cruise.1], "settle": [SETTLE_TRAVEL, SETTLE_PRE, SETTLE_POST], "tables": tables,
            "progress": {"done": done, "total": total}, "messages": messages})
    }

    /// The session's opening lines: what it measures, the skipped speeds, and how long it takes.
    fn intro(&self) -> Vec<String> {
        let mut lines = Vec::new();
        for motor in &self.motors {
            for (v, why) in &motor.skipped {
                lines.push(format!("{}: skipping {v:.0} mm/s - {why}", motor.geometry.name));
            }
        }
        let speeds: Vec<String> = self
            .motors
            .iter()
            .map(|m| {
                let list: Vec<String> = m.plan.iter().map(|p| fmt_g(p.0)).collect();
                format!("{} {} mm/s", m.geometry.name, list.join(","))
            })
            .collect();
        let minutes = match self.setup.mode {
            Mode::Calibrate => {
                self.motors.iter().map(|m| m.plan.len()).sum::<usize>() as f64 * super::plan::CAL_SEC_PER_SPEED / 60.0
            }
            Mode::Verify => self.verify_plan().len() as f64 * super::plan::VER_SEC_PER_RUN / 60.0,
        };
        let hs: Vec<String> = self.setup.harmonics.iter().map(|h| h.to_string()).collect();
        lines.push(format!(
            "phase correction {}: {}, harmonics {}, centre {:.1},{:.1}, about {minutes:.0} min",
            if self.setup.mode == Mode::Calibrate {
                "calibration"
            } else {
                "verification (off against on)"
            },
            speeds.join(", "),
            hs.join(", "),
            self.setup.center[0],
            self.setup.center[1]
        ));
        lines
    }

    fn advance_calibration(&mut self) -> Result<Value, Failure> {
        let replay = calibrate::replay(&self.motors, &self.setup.harmonics, &self.state.records).map_err(Failure)?;
        let messages = self.new_messages(&replay.messages);
        let points: Vec<Value> = replay
            .rows
            .iter()
            .enumerate()
            .flat_map(|(mi, rows)| {
                let name = self.motors[mi].geometry.name.clone();
                rows.iter().map(move |r| {
                    json!({"motor": name, "speed": r.speed, "dir": r.dir, "harmonic": r.h,
                        "before_um": r.disp_um, "after_um": r.resid_um, "ok": r.result.ok})
                })
            })
            .collect();
        match replay.step {
            Step::Run {
                motor,
                speed,
                dir,
                request,
            } => {
                let tables = constant_tables(&request.cs, &self.setup.harmonics);
                let name = self.motors[motor].geometry.name.clone();
                profiles::check_limits(&tables, &self.setup.harmonics, &name).map_err(Failure)?;
                let tables = json!({name: tables_json(&tables, &self.setup.harmonics)});
                let action = self.run_action(
                    motor,
                    speed,
                    dir,
                    request.kind,
                    None,
                    request.length,
                    tables,
                    replay.done,
                    replay.total,
                    messages,
                );
                self.write_progress(&action, replay.done, replay.total, points, Vec::new())?;
                Ok(action)
            }
            Step::Done(results) => {
                let finished = report::finish_calibration(self, &results)?;
                self.state.ended = Some("done".into());
                let mut messages = messages;
                messages.extend(finished.summary.iter().cloned());
                let action = json!({"action": "done", "profile": finished.profile, "report": finished.report,
                    "accepted": finished.accepted, "kept": finished.kept, "summary": finished.summary,
                    "messages": messages, "progress": {"done": replay.done, "total": replay.total}});
                self.write_progress(&action, replay.done, replay.total, points, Vec::new())?;
                Ok(action)
            }
        }
    }

    fn advance_verification(&mut self) -> Result<Value, Failure> {
        let planned = self.verify_plan();
        let done = self.state.rows.len();
        let runs: Vec<Value> = self
            .state
            .rows
            .iter()
            .map(|r| {
                json!({"motor": r["motor"], "speed": r["speed"], "dir": r["dir"], "arm": r["arm"],
                    "repeat": r["rep"], "harmonic_um": r["disp_harm"], "band_um": r["disp_band"]})
            })
            .collect();
        let messages = self.new_messages(&[]);
        if let Some(run) = planned.get(done).cloned() {
            let tables = if run.arm == verify::REFERENCE {
                Value::Null
            } else {
                let name = self.setup.motors[run.motor].name.clone();
                let tables = self.setup.profile_tables(&name).map_err(Failure)?;
                json!({name: tables_json(&tables, &self.setup.harmonics)})
            };
            let action = self.run_action(
                run.motor,
                run.speed,
                run.dir,
                "verify",
                Some(run.arm),
                None,
                tables,
                done,
                planned.len(),
                messages,
            );
            self.write_progress(&action, done, planned.len(), Vec::new(), runs)?;
            return Ok(action);
        }
        let finished = report::finish_verification(self, &planned)?;
        self.state.ended = Some("done".into());
        let mut messages = messages;
        messages.extend(finished.summary.iter().cloned());
        let action = json!({"action": "done", "profile": null, "report": finished.report, "accepted": [], "kept": [],
            "summary": finished.summary, "messages": messages, "progress": {"done": done, "total": planned.len()}});
        self.write_progress(&action, done, planned.len(), Vec::new(), runs)?;
        Ok(action)
    }

    fn write_progress(
        &self,
        action: &Value,
        done: usize,
        total: usize,
        points: Vec<Value>,
        runs: Vec<Value>,
    ) -> Result<(), Failure> {
        let current = if action["action"] == "run" {
            json!({"motor": action["motor"], "speed": action["speed"], "dir": action["dir"], "kind": action["kind"],
                "arm": action["arm"]})
        } else {
            Value::Null
        };
        let mut progress = json!({"format": PROGRESS_FORMAT, "version": 1, "session": self.setup.session,
            "mode": self.setup.mode.name(), "done": done, "total": total, "current": current,
            "points": null, "runs": null});
        // Moved in, as json! copies what it is given
        progress["points"] = report::rounded(Value::Array(points));
        progress["runs"] = report::rounded(Value::Array(runs));
        let text = serde_json::to_string(&progress).map_err(|e| Failure(e.to_string()))?;
        write_atomic(&self.results_path("progress.json"), &text).map_err(Failure)
    }

    pub fn results_file(&self, name: &str) -> (PathBuf, String) {
        (self.results_path(name), self.printer_path(name))
    }
}
