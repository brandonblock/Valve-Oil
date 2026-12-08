// This file is part of Valve Oil and a port of parts of klipper-phase-correction
// (https://github.com/tetsu97/klipper-phase-correction, f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7),
// Copyright (C) tetsu97, which follows parts of Prusa Research's Buddy firmware.
// It may be distributed under the terms of the GNU GPLv3 license.

//! `setup.json`, which Klipper writes into the session folder (fields in `README.md`).

use serde_json::Value;

use super::models::Tables;
use super::plan::{self, Geometry, MAX_SPEEDS};
use super::profiles;

pub const FORMAT: &str = "vo-phase-correction-setup";
pub const VERSION: u64 = 1;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Calibrate,
    Verify,
}

impl Mode {
    pub fn name(self) -> &'static str {
        match self {
            Mode::Calibrate => "calibrate",
            Mode::Verify => "verify",
        }
    }
}

#[derive(Debug, Clone)]
pub struct Motor {
    pub name: String,
    pub period: f64,
    pub u: [f64; 3],
    pub mcu: Option<String>,
    pub fingerprint: Value,
}

#[derive(Debug, Clone)]
pub struct Setup {
    pub mode: Mode,
    pub session: String,
    pub results_dir: String,
    pub harmonics: Vec<u32>,
    pub motors: Vec<Motor>,
    pub speeds: Option<Vec<f64>>,
    pub max_speed: f64,
    pub accel: f64,
    pub max_velocity: f64,
    pub max_accel: f64,
    pub accel_chip: String,
    pub accel_rate: f64,
    pub center: [f64; 2],
    pub lo: [f64; 2],
    pub hi: [f64; 2],
    pub repeats: usize,
    pub seed: Option<u64>,
    pub profile: Value,
    pub link: Value,
    pub meta: Value,
}

fn number(v: &Value, key: &str) -> Result<f64, String> {
    v.get(key)
        .and_then(Value::as_f64)
        .filter(|x| x.is_finite())
        .ok_or_else(|| format!("The setup's {key} isn't a number."))
}

fn positive(v: &Value, key: &str) -> Result<f64, String> {
    let x = number(v, key)?;
    if x > 0.0 {
        Ok(x)
    } else {
        Err(format!("The setup's {key} isn't above 0."))
    }
}

fn pair(v: &Value, key: &str) -> Result<[f64; 2], String> {
    let a = v.get(key).and_then(Value::as_array).filter(|a| a.len() >= 2);
    let a = a.ok_or_else(|| format!("The setup's {key} isn't an [x, y] pair."))?;
    let x = a[0].as_f64().filter(|x| x.is_finite());
    let y = a[1].as_f64().filter(|x| x.is_finite());
    match (x, y) {
        (Some(x), Some(y)) => Ok([x, y]),
        _ => Err(format!("The setup's {key} isn't an [x, y] pair.")),
    }
}

impl Setup {
    pub fn parse(v: &Value) -> Result<Setup, String> {
        if v.get("format").and_then(Value::as_str) != Some(FORMAT) {
            return Err("The file isn't a phase correction setup.".into());
        }
        if v.get("version").and_then(Value::as_u64) != Some(VERSION) {
            return Err("The setup's version isn't one this program reads.".into());
        }
        let mode = match v.get("mode").and_then(Value::as_str) {
            Some("calibrate") => Mode::Calibrate,
            Some("verify") => Mode::Verify,
            _ => return Err("The setup's mode isn't calibrate or verify.".into()),
        };
        let text = |key: &str| -> Result<String, String> {
            v.get(key)
                .and_then(Value::as_str)
                .filter(|s| !s.is_empty())
                .map(str::to_string)
                .ok_or_else(|| format!("The setup has no {key}."))
        };
        let session = text("session")?;
        if !session
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
        {
            return Err("The setup's session isn't a plain stamp.".into());
        }
        let results_dir = text("results_dir")?;
        if !results_dir.starts_with('/') {
            return Err("The setup's results_dir isn't an absolute path.".into());
        }
        let harmonics: Vec<u32> = v
            .get("harmonics")
            .and_then(Value::as_array)
            .map(|a| a.iter().filter_map(Value::as_u64).map(|h| h as u32).collect())
            .unwrap_or_default();
        let count = v.get("harmonics").and_then(Value::as_array).map_or(0, Vec::len);
        if harmonics.is_empty()
            || harmonics.len() != count
            || harmonics.iter().any(|&h| !(1..=8).contains(&h))
            || harmonics.windows(2).any(|w| w[0] >= w[1])
        {
            return Err("The setup's harmonics aren't ascending whole numbers from 1 to 8.".into());
        }
        let mut motors = Vec::new();
        for m in v.get("motors").and_then(Value::as_array).into_iter().flatten() {
            let name = m
                .get("name")
                .and_then(Value::as_str)
                .filter(|s| !s.is_empty())
                .ok_or("A motor of the setup has no name.")?
                .to_string();
            let period = positive(m, "period_mm").map_err(|e| format!("{name}: {e}"))?;
            let u = m.get("u").and_then(Value::as_array).filter(|a| a.len() == 3);
            let u: Vec<f64> = u
                .map(|a| a.iter().filter_map(Value::as_f64).filter(|x| x.is_finite()).collect())
                .unwrap_or_default();
            if u.len() != 3 || (u[0] == 0.0 && u[1] == 0.0) {
                return Err(format!("{name}: the setup's u isn't a direction in the XY plane."));
            }
            if u[2].abs() > 1e-6 {
                return Err(format!(
                    "{name}: moves Z; only motors moving in the XY plane can be calibrated."
                ));
            }
            if motors.iter().any(|x: &Motor| x.name == name) {
                return Err(format!("{name} is in the setup twice."));
            }
            motors.push(Motor {
                name,
                period,
                u: [u[0], u[1], u[2]],
                mcu: m.get("mcu").and_then(Value::as_str).map(str::to_string),
                fingerprint: m.get("fingerprint").cloned().unwrap_or(Value::Null),
            });
        }
        if motors.is_empty() {
            return Err("The setup names no motor.".into());
        }
        let speeds = match v.get("speeds") {
            None | Some(Value::Null) => None,
            Some(Value::Array(a)) => {
                let mut s: Vec<f64> = Vec::new();
                for x in a {
                    let x = x.as_f64().filter(|x| x.is_finite() && *x > 0.0);
                    s.push(x.ok_or("The setup's speeds must be positive numbers.")?);
                }
                s.sort_by(f64::total_cmp);
                s.dedup();
                if s.is_empty() {
                    return Err("The setup gives no speeds.".into());
                }
                if s.len() > MAX_SPEEDS {
                    return Err(format!("The setup gives more than {MAX_SPEEDS} speeds."));
                }
                Some(s)
            }
            Some(_) => return Err("The setup's speeds aren't a list.".into()),
        };
        let axis_min = pair(v, "axis_minimum")?;
        let axis_max = pair(v, "axis_maximum")?;
        let margin = number(v, "margin")?.max(0.0);
        let mut lo = [axis_min[0] + margin, axis_min[1] + margin];
        let mut hi = [axis_max[0] - margin, axis_max[1] - margin];
        match v.get("area") {
            None | Some(Value::Null) => {}
            Some(area) => {
                let (amin, amax) = (pair(area, "min")?, pair(area, "max")?);
                for i in 0..2 {
                    lo[i] = lo[i].max(amin[i]);
                    hi[i] = hi[i].min(amax[i]);
                }
            }
        }
        let center = pair(v, "center")?;
        for (i, axis) in ["X", "Y"].iter().enumerate() {
            if !(lo[i] <= center[i] && center[i] <= hi[i]) {
                return Err(format!(
                    "The calibration centre {axis}={:.1} is outside {:.1}..{:.1} (the calibration area).",
                    center[i], lo[i], hi[i]
                ));
            }
        }
        let repeats = match v.get("repeats") {
            None | Some(Value::Null) => 3,
            Some(r) => r
                .as_u64()
                .filter(|r| (2..=10).contains(r))
                .ok_or("The setup's repeats aren't 2 to 10.")? as usize,
        };
        let seed = match v.get("seed") {
            None | Some(Value::Null) => None,
            Some(s) => Some(s.as_u64().ok_or("The setup's seed isn't a whole number.")?),
        };
        let profile = v.get("profile").cloned().unwrap_or(Value::Null);
        if !profile.is_null() && !profile.is_object() {
            return Err("The setup's profile isn't an object.".into());
        }
        Ok(Setup {
            mode,
            session,
            results_dir,
            harmonics,
            motors,
            speeds,
            max_speed: positive(v, "max_speed")?,
            accel: positive(v, "accel")?,
            max_velocity: positive(v, "max_velocity")?,
            max_accel: positive(v, "max_accel")?,
            accel_chip: v
                .get("accel_chip")
                .and_then(Value::as_str)
                .unwrap_or("accelerometer")
                .to_string(),
            accel_rate: positive(v, "accel_rate")?,
            center,
            lo,
            hi,
            repeats,
            seed,
            profile,
            link: v.get("link").cloned().unwrap_or(Value::Null),
            meta: v.get("meta").cloned().unwrap_or(Value::Null),
        })
    }

    /// A motor's planning geometry. The stroke acceleration is capped at what the toolhead allows in its direction.
    pub fn geometry(&self, m: &Motor) -> Geometry {
        let un = (m.u[0] * m.u[0] + m.u[1] * m.u[1] + m.u[2] * m.u[2]).sqrt();
        Geometry {
            name: m.name.clone(),
            period: m.period,
            u: m.u,
            un,
            accel: self.accel.min(self.max_accel / un),
            vlim: self.max_velocity,
            fs: self.accel_rate,
            max_speed: self.max_speed,
            max_velocity: self.max_velocity,
            center: self.center,
            lo: self.lo,
            hi: self.hi,
        }
    }

    /// The speeds of every motor: usable (speed, stroke length) and skipped (speed, reason).
    #[allow(clippy::type_complexity)]
    pub fn plans(&self) -> Result<Vec<(Vec<(f64, f64)>, Vec<(f64, String)>)>, String> {
        let fe = match self.mode {
            Mode::Calibrate => plan::CAL_FE.to_vec(),
            Mode::Verify => plan::ver_fe(),
        };
        self.motors
            .iter()
            .map(|m| plan::speeds_for(&self.geometry(m), self.speeds.as_deref(), &fe))
            .collect()
    }

    /// A motor's entry in the loaded profile.
    pub fn profile_entry(&self, name: &str) -> Option<&Value> {
        self.profile.get("steppers")?.get(name).filter(|e| e.is_object())
    }

    /// A motor's tables in the loaded profile, validated.
    pub fn profile_tables(&self, name: &str) -> Result<Tables, String> {
        match self.profile_entry(name) {
            None => Ok(Tables::new()),
            Some(entry) => profiles::parse_tables(entry.get("tables").unwrap_or(&Value::Null), &self.harmonics, name),
        }
    }
}
